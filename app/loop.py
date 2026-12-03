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

import logging
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any, Literal

from .cancel import Cancelled, CancelToken
from .providers.base import LLMProvider, TextDelta, ToolCallDelta, TurnDone
from .session import Session
from .tools.executor import ToolExecutor
from .tools.registry import ToolRegistry

logger = logging.getLogger(__name__)

EventType = Literal[
    "step",  # 新的一轮开始
    "text",  # 增量文本
    "tool_call",  # 模型请求调用工具
    "tool_result",  # 工具执行完毕
    "done",  # 本次用户输入处理结束
    "error",  # 不可恢复错误
]

MAX_STEPS_FALLBACK = "这个问题需要太多步骤，我先停在这里。你可以再具体说一下想要什么。"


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
    ) -> None:
        self.provider = provider
        self.registry = registry
        self.max_steps = max_steps
        self.history_limit = history_limit
        self.executor = ToolExecutor(registry, timeout=tool_timeout, max_chars=tool_max_chars)

    # ================================================================== 主循环

    async def run(
        self,
        session: Session,
        user_input: str,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[LoopEvent]:
        cancel = cancel or CancelToken()
        session.append_user(user_input)

        spoken: list[str] = []  # 已经说出口的文字（跨多轮累积）
        tool_used = False

        for step in range(1, self.max_steps + 1):
            if cancel.cancelled:
                yield self._done("cancelled", step - 1, spoken, tool_used)
                return

            yield LoopEvent("step", {"step": step, "max_steps": self.max_steps})

            text_parts: list[str] = []
            calls: list[dict[str, Any]] = []
            try:
                async for kind, payload in self._turn(session, step, cancel):
                    if kind == "text":
                        text_parts.append(payload)
                        yield LoopEvent("text", {"text": payload})
                    else:
                        calls = payload
            except Cancelled:
                # 被打断：把已经说出口的半句留在历史里，下一轮还接得上
                partial = "".join(text_parts)
                if partial:
                    session.append({"role": "assistant", "content": partial})
                    spoken.append(partial)
                yield self._done("cancelled", step, spoken, tool_used)
                return
            except Exception as exc:  # noqa: BLE001 —— 网络/鉴权/协议错误都在这里
                logger.exception("LLM 请求失败")
                yield LoopEvent("error", {"message": str(exc), "step": step})
                return

            text = "".join(text_parts)

            # ---------- 分支一：没有工具调用，这就是最终回答 ----------
            if not calls:
                if text:
                    session.append({"role": "assistant", "content": text})
                    spoken.append(text)
                yield self._done("completed", step, spoken, tool_used)
                return

            # ---------- 分支二：有工具调用，执行后继续下一轮 ----------
            tool_used = True
            assistant_msg = self._assistant_with_calls(text, calls)
            session.append(assistant_msg)
            if text:
                spoken.append(text)  # 「我先查一下」这类前导语也算最终输出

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

                result = await self.executor.run(
                    fn["name"], fn["arguments"], call["id"], cancel=cancel
                )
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
                    yield self._done("cancelled", step, spoken, tool_used)
                    return

        # ---------- 步数用尽：强制收尾 ----------
        logger.warning("达到 max_steps=%s 仍未收敛", self.max_steps)
        session.append({"role": "assistant", "content": MAX_STEPS_FALLBACK})
        spoken.append(MAX_STEPS_FALLBACK)
        yield self._done("max_steps", self.max_steps, spoken, tool_used)

    # ================================================================== 内部

    async def _turn(
        self,
        session: Session,
        step: int,
        cancel: CancelToken,
    ) -> AsyncIterator[tuple[str, Any]]:
        """跑一轮流式生成。

        yield ("text", 增量文本)  每次拿到文本就吐出去（流式的意义就在这）
        yield ("calls", 工具列表) 最后收口，只吐一次
        """
        slots: dict[int, dict[str, Any]] = {}

        async for chunk in self.provider.stream(
            session.build_messages(self.history_limit),
            tools=self.registry.schemas() or None,
            cancel=cancel,
        ):
            if isinstance(chunk, TextDelta):
                if chunk.text:
                    yield ("text", chunk.text)
            elif isinstance(chunk, ToolCallDelta):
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
                break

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
    def _done(reason: str, steps: int, spoken: list[str], tool_used: bool) -> LoopEvent:
        return LoopEvent(
            "done",
            {
                "reason": reason,
                "steps": steps,
                "tool_used": tool_used,
                "text": "".join(spoken),
            },
        )
