"""结构化 trace —— 一次 run 落一行 JSON。

为什么不塞进 loop.py：
loop 的职责是**产出事件**，trace 的职责是**观察这些事件**。用装饰器包一层，
想记就包、不想记就不包，接入口（CLI / SSE / 以后的 WS）各取所需。
这样 loop.py 不必为了"能被观测"而长胖。

能回答的三个问题：慢在哪一步（steps）、工具花了多少（tools）、花了多少 token（usage）。
"""

from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from .loop import LoopEvent


class TraceSink(Protocol):
    """trace 落点。换文件、换 Kafka、换 Langfuse 都只加一个实现。"""

    def write(self, record: dict[str, Any]) -> None: ...


class JsonlSink:
    """一行一个 JSON，方便 grep / jq / 直接喂给分析脚本。"""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, record: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")


class MemorySink:
    """测试与 REPL 用：不落盘，只留在内存里。"""

    def __init__(self) -> None:
        self.records: list[dict[str, Any]] = []

    def write(self, record: dict[str, Any]) -> None:
        self.records.append(record)


class TraceRecorder:
    """收集一次 run 的事件，结束时汇总成一条记录并写出去。"""

    def __init__(self, session_id: str, sink: TraceSink) -> None:
        self.run_id = uuid.uuid4().hex[:12]
        self.session_id = session_id
        self.sink = sink

        self._started = time.perf_counter()
        self._started_at = datetime.now(UTC).isoformat()
        self._ttft_ms: int | None = None
        self._step_started: float | None = None
        self._steps: list[int] = []
        self._tools: list[dict[str, Any]] = []
        self._usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self._reason: str | None = None
        self._error: str | None = None
        self._emitted = False

    # ---------------------------------------------------------------- 观察

    def observe(self, event: LoopEvent) -> None:
        now = time.perf_counter()

        if event.type == "step":
            self._close_step(now)
            self._step_started = now
        elif event.type == "text":
            # 首字延迟：语音场景比总耗时更值得盯
            if self._ttft_ms is None:
                self._ttft_ms = int((now - self._started) * 1000)
        elif event.type == "tool_result":
            self._tools.append(
                {
                    "name": event.data.get("name"),
                    "ok": event.data.get("ok"),
                    "elapsed_ms": event.data.get("elapsed_ms", 0),
                }
            )
        elif event.type == "error":
            self._error = event.data.get("message")
        elif event.type == "done":
            self._close_step(now)
            self._reason = event.data.get("reason")
            usage = event.data.get("usage") or {}
            prompt = int(usage.get("prompt_tokens", 0))
            completion = int(usage.get("completion_tokens", 0))
            self._usage = {
                "prompt_tokens": prompt,
                "completion_tokens": completion,
                "total_tokens": prompt + completion,
            }
            if event.data.get("error"):
                self._error = event.data["error"]

    # ---------------------------------------------------------------- 收尾

    def finish(self) -> dict[str, Any]:
        """写一条记录，幂等。没观察到 done 就被收尾 → 记为 client_gone。"""
        if self._emitted:
            return {}

        now = time.perf_counter()
        self._close_step(now)
        if self._reason is None:
            self._reason = "client_gone"

        record: dict[str, Any] = {
            "run_id": self.run_id,
            "session_id": self.session_id,
            "started_at": self._started_at,
            "duration_ms": int((now - self._started) * 1000),
            "ttft_ms": self._ttft_ms,
            "steps": self._steps,
            "tools": self._tools,
            "usage": self._usage,
            "reason": self._reason,
            "error": self._error,
        }
        self.sink.write(record)
        self._emitted = True
        return record

    def _close_step(self, now: float) -> None:
        if self._step_started is None:
            return
        self._steps.append(int((now - self._step_started) * 1000))
        self._step_started = None


async def traced_events(
    source: AsyncIterator[LoopEvent],
    recorder: TraceRecorder,
) -> AsyncIterator[LoopEvent]:
    """把事件流原样转发，顺手记一份。

    finally 保证「消费方中途断开」也能落一条 —— 那种情况 loop 根本发不出 done，
    只有这里知道这次 run 没走完。
    """
    try:
        async for event in source:
            recorder.observe(event)
            yield event
    finally:
        recorder.finish()
