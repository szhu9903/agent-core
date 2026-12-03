"""循环行为的回归测试。用本文件里的桩 provider，不联网、不花钱。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from app.cancel import CancelToken
from app.loop import AgentLoop
from app.providers.base import Chunk, TextDelta, ToolCallDelta, TurnDone
from app.session import Session
from app.tools.registry import ToolRegistry, build_spec


class TextOnly:
    """只回一句话，不调工具。"""

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        yield TextDelta("你好，我是助手。")
        yield TurnDone(finish_reason="stop")


class WeatherFirst:
    """本轮还没有工具结果 → 先要 get_weather；拿到结果 → 照着结果作答。

    参数故意拆成两片下发，复现真实 provider 的增量行为。
    """

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        if not any(m.get("role") == "tool" for m in messages):
            yield TextDelta("我查一下。")
            yield ToolCallDelta(index=0, id="call_1", name="get_weather")
            yield ToolCallDelta(index=0, arguments='{"city"')
            yield ToolCallDelta(index=0, arguments=': "北京"}')
            yield TurnDone(finish_reason="tool_calls")
            return
        yield TextDelta("北京晴 26℃。")
        yield TurnDone(finish_reason="stop")


class AlwaysTool:
    """永远要工具，用来验证 max_steps 能刹住。"""

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        yield ToolCallDelta(
            index=0, id=f"c{len(messages)}", name="get_weather", arguments='{"city":"北京"}'
        )
        yield TurnDone(finish_reason="tool_calls")


class UnknownTool:
    """先编一个不存在的工具，被回灌错误后收尾。"""

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        if not any(m.get("role") == "tool" for m in messages):
            yield ToolCallDelta(index=0, id="x1", name="not_exist", arguments="{}")
            yield TurnDone(finish_reason="tool_calls")
            return
        yield TextDelta("抱歉，查不到。")
        yield TurnDone(finish_reason="stop")


def _loop(provider: Any = None, max_steps: int = 5) -> AgentLoop:
    registry = ToolRegistry()

    def get_weather(city: str) -> str:
        """查天气。

        :param city: 城市
        """
        return f"{city} 晴 26℃"

    registry.register(build_spec(get_weather))
    return AgentLoop(provider or WeatherFirst(), registry, max_steps=max_steps)


async def _collect(loop: AgentLoop, session: Session, text: str) -> list:
    return [e async for e in loop.run(session, text)]


async def test_plain_reply_without_tools():
    session = Session()
    events = await _collect(_loop(TextOnly()), session, "你好")

    types = [e.type for e in events]
    assert "tool_call" not in types
    assert types[-1] == "done"
    assert events[-1].data["reason"] == "completed"
    # 历史：user → assistant
    assert [m["role"] for m in session.messages] == ["user", "assistant"]


async def test_tool_call_roundtrip():
    session = Session()
    events = await _collect(_loop(), session, "北京天气怎么样")

    types = [e.type for e in events]
    assert types.count("tool_call") == 1
    assert types.count("tool_result") == 1
    assert events[-1].data["reason"] == "completed"
    assert events[-1].data["tool_used"] is True

    # 协议要求：user → assistant(tool_calls) → tool → assistant
    roles = [m["role"] for m in session.messages]
    assert roles == ["user", "assistant", "tool", "assistant"]

    assistant_call = session.messages[1]
    assert assistant_call["tool_calls"][0]["function"]["name"] == "get_weather"
    # arguments 是分片下发的，必须拼成合法 JSON
    assert assistant_call["tool_calls"][0]["function"]["arguments"] == '{"city": "北京"}'
    assert session.messages[2]["tool_call_id"] == assistant_call["tool_calls"][0]["id"]
    assert "北京" in events[-1].data["text"]


async def test_max_steps_stops_runaway():
    """模型一直要工具 → 必须在 max_steps 处停下并给一句人话。"""
    loop = _loop(AlwaysTool(), max_steps=3)
    session = Session()

    events = await _collect(loop, session, "查天气")
    assert events[-1].data["reason"] == "max_steps"
    assert events[-1].data["steps"] == 3
    assert "太多步骤" in events[-1].data["text"]


async def test_cancel_stops_mid_stream():
    session = Session()
    loop = _loop()
    cancel = CancelToken()
    cancel.cancel("test")

    events = [e async for e in loop.run(session, "你好", cancel=cancel)]
    assert events[-1].data["reason"] == "cancelled"
    assert events[-1].data["steps"] == 0


async def test_unknown_tool_is_fed_back_not_raised():
    """模型编了一个不存在的工具名 → 错误回灌，而不是整轮崩掉。"""
    loop = _loop(UnknownTool(), max_steps=3)
    session = Session()
    events = await _collect(loop, session, "试试")

    result = next(e for e in events if e.type == "tool_result")
    assert result.data["ok"] is False
    assert "不存在" in result.data["content"]
    assert events[-1].data["reason"] == "completed"
