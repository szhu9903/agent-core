"""工具执行器：所有异常都归一成「可以回灌给模型的一句话」。

为什么必须归一：
模型调用工具失败时，你不能静默（用户等到超时）、也不能抛出去（整轮没了）。
正确做法是把错误当成**工具结果**塞回 messages，让模型自己决定重试还是道歉。
这是 agent 工程里最容易被忽略、但线上最常触发的一段。

对应旧项目的 _handle_function_result 里的 ERROR / NOTFOUND 分支，
只是这里用返回值表达，不再混在编排逻辑里。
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
from .registry import ToolRegistry

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ToolResult:
    call_id: str
    name: str
    ok: bool
    content: str
    error: str | None = None
    elapsed_ms: int = 0


class ToolExecutor:
    def __init__(
        self,
        registry: ToolRegistry,
        timeout: float = 20.0,
        max_chars: int = 4000,
    ) -> None:
        self.registry = registry
        self.timeout = timeout
        self.max_chars = max_chars

    async def run(
        self,
        name: str,
        arguments_json: str,
        call_id: str,
        cancel: CancelToken | None = None,
    ) -> ToolResult:
        started = time.perf_counter()

        def done(ok: bool, content: str, error: str | None = None) -> ToolResult:
            return ToolResult(
                call_id=call_id,
                name=name,
                ok=ok,
                content=content,
                error=error,
                elapsed_ms=int((time.perf_counter() - started) * 1000),
            )

        spec = self.registry.get(name)
        if spec is None:
            available = "、".join(self.registry.names()) or "（无）"
            return done(
                False,
                f"错误：不存在名为 {name} 的工具。可用工具：{available}",
                "unknown_tool",
            )

        if spec.func is None:
            # 定义在库里，但执行器解析不到（http / mcp 还没实现，或 target 写错）
            return done(
                False,
                f"错误：工具 {name} 的执行器尚未实现，请检查它的 executor 配置。",
                "executor_not_implemented",
            )

        args = self._parse_args(arguments_json)
        if isinstance(args, str):  # 解析失败，第一层返回错误说明
            return done(False, args, "bad_arguments")

        try:
            if cancel is not None:
                cancel.raise_if_cancelled()
            raw = await asyncio.wait_for(self._invoke(spec.func, args), timeout=self.timeout)
        except Cancelled:
            raise
        except TimeoutError:
            logger.warning("工具超时 name=%s timeout=%ss", name, self.timeout)
            return done(False, f"错误：工具 {name} 执行超时（>{self.timeout}s）。", "timeout")
        except TypeError as exc:
            logger.warning("工具参数不匹配 name=%s err=%s", name, exc)
            return done(False, f"错误：调用 {name} 的参数不正确：{exc}", "bad_arguments")
        except Exception as exc:  # noqa: BLE001 —— 这里就是要兜住一切
            logger.exception("工具执行失败 name=%s", name)
            return done(False, f"错误：工具 {name} 执行失败：{exc}", "exception")

        content = self._stringify(raw)
        if len(content) > self.max_chars:
            original = len(content)
            content = content[: self.max_chars] + f"…（已截断，原长 {original} 字符）"
        return done(True, content)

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
