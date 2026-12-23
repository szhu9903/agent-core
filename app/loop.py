"""Agent 循环 —— 整个项目唯一的编排逻辑。

一句话：**模型要调工具就执行、把结果塞回去、再问一次，直到它不再要工具。**

和旧项目（Connection.chat 递归调自己）的区别只有三点，但每一点都关键：

| 旧实现                        | 这里                     | 为什么                     |
|-------------------------------|--------------------------|----------------------------|
| 递归调用自己，无深度上限        | for 循环 + max_steps     | 防死循环、防烧钱、栈不会炸   |
| 同步函数跑在线程池里            | 原生 async               | 不阻塞事件循环，取消才生效   |
| 打断靠外部 client_abort 标志    | cancel 参数贯穿到底       | 取消是内核能力，不是补丁     |

对外只暴露一个 async 生成器 `run()`，它 yield 的是**事件**（不是最终文本），
所以 CLI、SSE、WebSocket 都能复用同一个循环，只是消费方式不同。
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from .cancel import Cancelled, CancelToken
from .confirm import ConfirmationRequest, Confirmer
from .providers.base import LLMProvider, TextDelta, ToolCallDelta, TurnDone
from .session import Session
from .tools.gateway import ConfirmationRequired, ToolGateway
from .tools.registry import ToolRegistry, ToolSpec
from .tools.retrieval import ToolRetriever

logger = logging.getLogger(__name__)

EventType = Literal[
    "step",  # 新的一轮开始
    "text",  # 增量文本
    "tool_call",  # 模型请求调用工具
    "confirm_required",  # 高风险工具等待用户允许/拒绝
    "tool_result",  # 工具执行完毕
    "done",  # 本次用户输入处理结束
    "error",  # 不可恢复错误
]

MAX_STEPS_FALLBACK = "这个问题需要太多步骤，我先停在这里。你可以再具体说一下想要什么。"
CANCELLED_TOOL_RESULT = "已被用户中断，没有执行。"


@dataclass(slots=True)
class LoopEvent:
    type: EventType
    data: dict[str, Any] = field(default_factory=dict)


class AgentLoop:
    def __init__(
        self,
        provider: LLMProvider,
        registry: ToolRegistry,
        max_steps: int = 5,
        tool_timeout: float = 20.0,
        tool_max_chars: int = 4000,
        history_limit: int = 12,
        retriever: ToolRetriever | None = None,
        gateway: ToolGateway | None = None,
        confirmer: Confirmer | None = None,
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.max_steps = max_steps
        self.history_limit = history_limit
        self.retriever = retriever
        self.confirmer = confirmer
        self.gateway = gateway or ToolGateway(
            registry, timeout=tool_timeout, max_chars=tool_max_chars
        )

    # ================================================================== 主循环

    async def run(
        self,
        session: Session,
        user_input: str,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[LoopEvent]:
        cancel = cancel or CancelToken()
        run_tag = uuid.uuid4().hex[:8]
        session.append_user(user_input)
        # 每轮用户输入只召回一次：候选工具固定，后续步骤（工具结果回灌）沿用同一份
        selected = await self._select_specs(user_input)
        tool_schemas = [spec.to_schema() for spec in selected] or None
        # 有召回器时，本轮允许调用的范围 = 召回的候选；没召回器时不额外限制
        allowed_names = (
            {spec.name for spec in selected} if self.retriever is not None else None
        )

        spoken: list[str] = []  # 已经说出口的文字（跨多轮累积）
        tool_used = False

        for step in range(1, self.max_steps + 1):
            if cancel.cancelled:
                yield self._done("cancelled", step - 1, spoken, tool_used)
                return

            yield LoopEvent("step", {"step": step, "max_steps": self.max_steps})

            text_parts: list[str] = []
            calls: list[dict[str, Any]] = []
            usage: dict[str, int] = {}
            try:
                async for kind, payload in self._turn(session, step, cancel, tool_schemas):
                    if kind == "text":
                        text_parts.append(payload)
                        yield LoopEvent("text", {"text": payload})
                    elif kind == "usage":
                        usage = payload
                    else:
                        calls = payload
            except Cancelled:
                # 被打断：把已经说出口的半句留在历史里，下一轮还接得上
                self._keep_partial(session, text_parts, spoken)
                yield self._done("cancelled", step, spoken, tool_used, usage=usage)
                return
            except Exception as exc:  # noqa: BLE001 —— 网络/鉴权/协议错误都在这里
                logger.exception("LLM 请求失败")
                # 已经说出口的半句同样要留，别让用户看到的话凭空消失
                self._keep_partial(session, text_parts, spoken)
                yield LoopEvent("error", {"message": str(exc), "step": step})
                yield self._done(
                    "llm_error", step, spoken, tool_used, usage=usage, error=str(exc)
                )
                return

            text = "".join(text_parts)

            # ---------- 分支一：没有工具调用，这就是最终回答 ----------
            if not calls:
                if text:
                    session.append({"role": "assistant", "content": text})
                    spoken.append(text)
                yield self._done("completed", step, spoken, tool_used, usage=usage)
                return

            # ---------- 分支二：有工具调用，执行后继续下一轮 ----------
            tool_used = True
            assistant_msg = self._assistant_with_calls(text, calls)
            session.append(assistant_msg)
            if text:
                spoken.append(text)  # 「我先查一下」这类前导语也算最终输出

            aborted = False
            try:
                for call in assistant_msg["tool_calls"]:
                    fn = call["function"]
                    yield LoopEvent(
                        "tool_call",
                        {
                            "id": call["id"],
                            "name": fn["name"],
                            "arguments": fn["arguments"],
                        },
                    )

                    idem_key = f"{session.id}:{run_tag}:{call['id']}"
                    result = await self.gateway.run(
                        fn["name"],
                        fn["arguments"],
                        call["id"],
                        session_id=session.id,
                        allowed_names=allowed_names,
                        cancel=cancel,
                        idempotency_key=idem_key,
                    )
                    if isinstance(result, ConfirmationRequired):
                        yield LoopEvent(
                            "confirm_required",
                            {
                                "id": call["id"],
                                "name": fn["name"],
                                "arguments": fn["arguments"],
                                "risk_level": result.risk_level,
                            },
                        )
                        approved = await self._ask_confirm(session, result)
                        if cancel.cancelled:
                            raise Cancelled()
                        result = await self.gateway.run(
                            fn["name"],
                            fn["arguments"],
                            call["id"],
                            session_id=session.id,
                            allowed_names=allowed_names,
                            cancel=cancel,
                            approved=approved,
                            idempotency_key=idem_key,
                        )
                    if isinstance(result, ConfirmationRequired):
                        # 理论上二次调用已给 approved，不会是 ConfirmationRequired
                        raise RuntimeError("工具网关未返回执行结果")
                    # 无论成功失败都回灌模型 —— 失败也是一种信息，别静默
                    session.append(
                        {
                            "role": "tool",
                            "tool_call_id": call["id"],
                            "content": result.content,
                        }
                    )
                    yield LoopEvent(
                        "tool_result",
                        {
                            "id": call["id"],
                            "name": fn["name"],
                            "ok": result.ok,
                            "content": result.content,
                            "elapsed_ms": result.elapsed_ms,
                        },
                    )

                    if cancel.cancelled:
                        aborted = True
                        break
            except Cancelled:
                # 工具还没开跑就发现已取消（网关入口会把 Cancelled 原样抛出）。
                # 这种情况同样要收尾，否则 assistant(tool_calls) 就悬在历史里了。
                aborted = True
            except asyncio.CancelledError:
                # 客户端断开 / 服务取消：先把未完成的 tool_call 补上占位再退出，
                # 否则会话里留下悬挂的 assistant(tool_calls)，下一轮模型请求会 400。
                self._fill_cancelled(session, assistant_msg)
                raise

            if aborted:
                self._fill_cancelled(session, assistant_msg)
                yield self._done("cancelled", step, spoken, tool_used, usage=usage)
                return

        # ---------- 步数用尽：强制收尾 ----------
        logger.warning("达到 max_steps=%s 仍未收敛", self.max_steps)
        session.append({"role": "assistant", "content": MAX_STEPS_FALLBACK})
        spoken.append(MAX_STEPS_FALLBACK)
        yield self._done("max_steps", self.max_steps, spoken, tool_used)

    # ================================================================== 内部

    async def _select_specs(self, user_input: str) -> list[ToolSpec]:
        """决定本轮发给模型的工具：有召回器就召回，没有就全量下发。"""
        if self.retriever is None:
            return self.registry.specs()
        return await self.retriever.retrieve(user_input)

    async def _ask_confirm(self, session: Session, required: ConfirmationRequired) -> bool:
        """等用户在会话里决定允许/拒绝。没有确认通道或出错时一律按拒绝处理。"""
        if self.confirmer is None:
            logger.warning("高风险工具缺少确认通道，已按拒绝处理 name=%s", required.tool_name)
            return False
        request = ConfirmationRequest(
            session_id=session.id,
            call_id=required.call_id,
            tool_name=required.tool_name,
            arguments=required.arguments,
            risk_level=required.risk_level,
        )
        try:
            return await self.confirmer.confirm(request)
        except Exception:  # noqa: BLE001
            logger.exception("确认通道出错 name=%s", required.tool_name)
            return False

    async def _turn(
        self,
        session: Session,
        step: int,
        cancel: CancelToken,
        tool_schemas: list[dict[str, Any]] | None,
    ) -> AsyncIterator[tuple[str, Any]]:
        """跑一轮流式生成。

        yield ("text", 增量文本)  每次拿到文本就吐出去（流式的意义就在这）
        yield ("calls", 工具列表) 最后收口，只吐一次
        yield ("usage", token 数) 有就带，没有就是空 dict

        这里**不提前 break**：OpenAI 协议里 usage 是 finish_reason 之后单独一个
        chunk 发过来的，一 break 就丢了。代价只是多读一个 chunk。
        """
        slots: dict[int, dict[str, Any]] = {}
        usage: dict[str, int] = {}
        finished = False

        async for chunk in self.provider.stream(
            session.build_messages(self.history_limit),
            tools=tool_schemas,
            cancel=cancel,
        ):
            if isinstance(chunk, TextDelta):
                if chunk.text and not finished:
                    yield ("text", chunk.text)
            elif isinstance(chunk, ToolCallDelta):
                if finished:  # finish 之后的内容一律不认，防不合规网关多吐
                    continue
                slot = slots.setdefault(chunk.index, {"id": None, "name": None, "arguments": ""})
                # id / name 只在首片出现 → 非空才覆盖
                # arguments 每片都是片段 → 必须累加
                if chunk.id:
                    slot["id"] = chunk.id
                if chunk.name:
                    slot["name"] = chunk.name
                if chunk.arguments:
                    slot["arguments"] += chunk.arguments
            elif isinstance(chunk, TurnDone):
                if chunk.finish_reason:
                    finished = True
                if chunk.prompt_tokens or chunk.completion_tokens:
                    usage = {
                        "prompt_tokens": chunk.prompt_tokens,
                        "completion_tokens": chunk.completion_tokens,
                    }

        calls = [
            {
                "id": s["id"] or f"call_{step}_{idx}",
                "name": s["name"] or "",
                "arguments": s["arguments"] or "{}",
            }
            for idx, s in sorted(slots.items())
            if s["name"]
        ]
        yield ("calls", calls)
        yield ("usage", usage)

    @staticmethod
    def _assistant_with_calls(text: str, calls: list[dict[str, Any]]) -> dict[str, Any]:
        """工具调用轮次的 assistant 消息。

        text 与 tool_calls 必须在**同一条**消息里：模型先说了「我查一下」再调工具，
        拆成两条会破坏 OpenAI 协议约束；思考类模型（豆包等）还要求
        reasoning_content 原样回传 —— 这一版没做，需要时在 provider 层补。
        """
        return {
            "role": "assistant",
            "content": text or None,
            "tool_calls": [
                {
                    "id": c["id"],
                    "type": "function",
                    "function": {
                        "name": c["name"],
                        "arguments": c["arguments"] or "{}",
                    },
                }
                for c in calls
            ],
        }

    @staticmethod
    def _fill_cancelled(session: Session, assistant_msg: dict[str, Any]) -> None:
        """给没拿到结果的 tool_call 补一条占位结果，保住「tool_calls ↔ tool 消息」成对。"""
        answered = {m.get("tool_call_id") for m in session.messages if m.get("role") == "tool"}
        for call in assistant_msg["tool_calls"]:
            if call["id"] not in answered:
                session.append(
                    {
                        "role": "tool",
                        "tool_call_id": call["id"],
                        "content": CANCELLED_TOOL_RESULT,
                    }
                )

    @staticmethod
    def _keep_partial(session: Session, text_parts: list[str], spoken: list[str]) -> None:
        """把被打断/失败前已经说出口的半句留住 —— 用户听到过的话不能凭空消失。"""
        partial = "".join(text_parts)
        if partial:
            session.append({"role": "assistant", "content": partial})
            spoken.append(partial)

    @staticmethod
    def _done(
        reason: str,
        steps: int,
        spoken: list[str],
        tool_used: bool,
        usage: dict[str, int] | None = None,
        error: str | None = None,
    ) -> LoopEvent:
        """所有出口都走这里 —— 结局只有枚举里的几种，不允许"静悄悄结束"。

        reason:
          completed   正常答完
          cancelled   用户打断
          max_steps   步数用尽
          llm_error   模型侧失败（网络 / 鉴权 / 协议）
          client_gone 消费方提前断开（由 trace 补记，loop 发不出这个事件）
        """
        return LoopEvent(
            "done",
            {
                "reason": reason,
                "steps": steps,
                "tool_used": tool_used,
                "text": "".join(spoken),
                "usage": usage or {},
                "error": error,
            },
        )
