"""工具网关：所有工具执行的唯一入口。

loop 只调 `ToolGateway.run()`，不直接碰函数对象。网关按顺序做：

    工具存在 → 是否在本轮可见范围 → 执行器可用 → 参数解析 → Schema 校验
    → 幂等检查 → 高风险确认 → 执行（超时 / 取消 / 异常归一 / 截断）
    → 写 tool_calls 审计 → 统一返回

任何一步不通过都归一成 `ToolResult` 回灌给模型，不抛出去搞死整轮对话。
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import time
from dataclasses import dataclass
from typing import Any

from ..cancel import Cancelled, CancelToken
from ..db.repository import ToolRepository
from .registry import ToolRegistry, ToolSpec
from .validation import validate_arguments

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ToolResult:
    call_id: str
    name: str
    ok: bool
    content: str
    error: str | None = None
    elapsed_ms: int = 0


@dataclass(slots=True)
class ConfirmationRequired:
    """网关判断该调用需要同会话确认，交给 loop 发事件并等用户决定。"""

    call_id: str
    tool_name: str
    arguments: str
    risk_level: str


class ToolGateway:
    def __init__(
        self,
        registry: ToolRegistry,
        repo: ToolRepository | None = None,
        timeout: float = 20.0,
        max_chars: int = 4000,
    ) -> None:
        self.registry = registry
        self.repo = repo
        self.timeout = timeout
        self.max_chars = max_chars

    async def run(
        self,
        name: str,
        arguments_json: str,
        call_id: str,
        *,
        session_id: str = "",
        allowed_names: set[str] | None = None,
        cancel: CancelToken | None = None,
        approved: bool | None = None,
        idempotency_key: str | None = None,
    ) -> ToolResult | ConfirmationRequired:
        started = time.perf_counter()

        def elapsed() -> int:
            return int((time.perf_counter() - started) * 1000)

        def done(ok: bool, content: str, error: str | None = None) -> ToolResult:
            return ToolResult(
                call_id=call_id,
                name=name,
                ok=ok,
                content=content,
                error=error,
                elapsed_ms=elapsed(),
            )

        raw_args = {"raw": (arguments_json or "")[:2000]} if arguments_json else {}

        def audit(
            status: str,
            *,
            spec: ToolSpec | None = None,
            arguments: dict[str, Any] | None = None,
            result: str | None = None,
            error: str | None = None,
            elapsed_ms: int | None = None,
        ) -> None:
            if self.repo is None:
                return
            try:
                self.repo.create_tool_call(
                    session_id=session_id,
                    call_id=call_id,
                    tool_name=name,
                    tool_version=spec.version if spec else None,
                    risk_level=spec.risk_level if spec else "low",
                    arguments=arguments if arguments is not None else raw_args,
                    status=status,
                    result=result,
                    error=error,
                    elapsed_ms=elapsed() if elapsed_ms is None else elapsed_ms,
                    idempotency_key=idempotency_key,
                )
            except Exception:  # noqa: BLE001 —— 审计写入失败不能把对话搞崩
                logger.exception("工具调用审计写入失败 name=%s call=%s", name, call_id)

        spec = self.registry.get(name)
        if spec is None:
            available = "、".join(self.registry.names()) or "（无）"
            content = f"错误：不存在名为 {name} 的工具。可用工具：{available}"
            audit("rejected", result=content, error="unknown_tool")
            return done(False, content, "unknown_tool")

        if allowed_names is not None and name not in allowed_names:
            content = f"错误：工具 {name} 不在本轮可用范围内，已拒绝执行。"
            audit("rejected", spec=spec, result=content, error="out_of_scope")
            return done(False, content, "out_of_scope")

        if spec.func is None:
            content = f"错误：工具 {name} 的执行器尚未实现，请检查它的 executor 配置。"
            audit("rejected", spec=spec, result=content, error="executor_not_implemented")
            return done(False, content, "executor_not_implemented")

        args = self._parse_args(arguments_json)
        if isinstance(args, str):
            audit("rejected", spec=spec, result=args, error="bad_arguments")
            return done(False, args, "bad_arguments")

        try:
            validated, err = validate_arguments(spec.parameters, args)
        except Exception as exc:  # noqa: BLE001 —— schema 本身有问题也归一成参数错误
            validated, err = None, f"参数 Schema 无法校验（{exc}）"
        if err is not None or validated is None:
            content = f"错误：调用 {name} 的参数不正确：{err or '未知错误'}"
            audit(
                "rejected",
                spec=spec,
                arguments=args,
                result=content,
                error="bad_arguments",
            )
            return done(False, content, "bad_arguments")
        args = validated

        if idempotency_key and self.repo is not None:
            try:
                previous = self.repo.find_successful_call(idempotency_key)
            except Exception:  # noqa: BLE001
                logger.exception("幂等查询失败 key=%s", idempotency_key)
                previous = None
            if previous is not None and previous.get("tool_name") == name:
                content = str(previous.get("result") or "")
                audit(
                    "cached",
                    spec=spec,
                    arguments=args,
                    result=content,
                    elapsed_ms=0,
                )
                return ToolResult(
                    call_id=call_id,
                    name=name,
                    ok=True,
                    content=content,
                    error=None,
                    elapsed_ms=0,
                )

        if spec.risk_level == "high" and approved is None:
            return ConfirmationRequired(
                call_id=call_id,
                tool_name=name,
                arguments=arguments_json or "{}",
                risk_level=spec.risk_level,
            )

        if approved is False:
            content = f"用户拒绝了调用 {name}，未执行。"
            audit("denied", spec=spec, arguments=args, result=content, error="denied")
            return done(False, content, "denied")

        record_id: int | None = None
        if self.repo is not None:
            try:
                record_id = self.repo.create_tool_call(
                    session_id=session_id,
                    call_id=call_id,
                    tool_name=name,
                    tool_version=spec.version,
                    risk_level=spec.risk_level,
                    arguments=args,
                    status="running",
                    idempotency_key=idempotency_key,
                )
            except Exception:  # noqa: BLE001
                logger.exception("工具调用审计写入失败 name=%s call=%s", name, call_id)

        def finish(
            status: str,
            content: str,
            error: str | None,
            elapsed_ms: int,
        ) -> None:
            if record_id is None or self.repo is None:
                return
            try:
                self.repo.finish_tool_call(
                    record_id,
                    status=status,
                    result=content,
                    error=error,
                    elapsed_ms=elapsed_ms,
                )
            except Exception:  # noqa: BLE001
                logger.exception("工具调用审计收尾失败 id=%s", record_id)

        try:
            if cancel is not None:
                cancel.raise_if_cancelled()
            raw = await asyncio.wait_for(self._invoke(spec.func, args), timeout=self.timeout)
        except Cancelled:
            finish("cancelled", "", "cancelled", elapsed())
            raise
        except TimeoutError:
            logger.warning("工具超时 name=%s timeout=%ss", name, self.timeout)
            content = f"错误：工具 {name} 执行超时（>{self.timeout}s）。"
            finish("timeout", content, "timeout", elapsed())
            return done(False, content, "timeout")
        except TypeError as exc:
            logger.warning("工具参数不匹配 name=%s err=%s", name, exc)
            content = f"错误：调用 {name} 的参数不正确：{exc}"
            finish("failed", content, "bad_arguments", elapsed())
            return done(False, content, "bad_arguments")
        except Exception as exc:  # noqa: BLE001 —— 这里就是要兜住一切
            logger.exception("工具执行失败 name=%s", name)
            content = f"错误：工具 {name} 执行失败：{exc}"
            finish("failed", content, "exception", elapsed())
            return done(False, content, "exception")

        content = self._stringify(raw)
        if len(content) > self.max_chars:
            original = len(content)
            content = content[: self.max_chars] + f"…（已截断，原长 {original} 字符）"
        used_ms = elapsed()
        finish("success", content, None, used_ms)
        return ToolResult(
            call_id=call_id,
            name=name,
            ok=True,
            content=content,
            error=None,
            elapsed_ms=used_ms,
        )

    # ---------------------------------------------------------------- helpers

    def _parse_args(self, arguments_json: str) -> dict[str, Any] | str:
        text = (arguments_json or "").strip()
        if not text:
            return {}
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            return f"错误：工具参数不是合法 JSON（{exc}）。收到的原文：{text[:200]}"
        if not isinstance(parsed, dict):
            return f"错误：工具参数必须是 JSON 对象，实际是 {type(parsed).__name__}。"
        return parsed

    async def _invoke(self, func: Any, args: dict[str, Any]) -> Any:
        if inspect.iscoroutinefunction(func):
            return await func(**args)
        # 同步阻塞函数丢线程池，别把事件循环卡住（旧项目最痛的坑）
        return await asyncio.to_thread(func, **args)

    @staticmethod
    def _stringify(value: Any) -> str:
        if isinstance(value, str):
            return value
        try:
            return json.dumps(value, ensure_ascii=False)
        except (TypeError, ValueError):
            return str(value)
