"""循环行为的回归测试。全部用 FakeProvider，不联网。"""

from __future__ import annotations

from agent_core.cancel import CancelToken
from agent_core.loop import AgentLoop
from agent_core.providers.fake import FakeProvider
from agent_core.session import Session
from agent_core.tools.registry import ToolRegistry, build_spec


def _loop(max_steps: int = 5) -> AgentLoop:
    registry = ToolRegistry()

    def get_weather(city: str) -> str:
        """查天气。

        :param city: 城市
        """
        return f"{city} 晴 26℃"

    registry.register(build_spec(get_weather))
    return AgentLoop(FakeProvider(chunk_delay=0), registry, max_steps=max_steps)


async def _collect(loop: AgentLoop, session: Session, text: str) -> list:
    return [e async for e in loop.run(session, text)]


async def test_plain_reply_without_tools():
    session = Session()
    events = await _collect(_loop(), session, "你好")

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

    class LoopProvider:
        async def stream(self, messages, tools=None, cancel=None):
            from agent_core.providers.base import ToolCallDelta, TurnDone

            has_tool = any(m.get("role") == "tool" for m in messages)
            yield ToolCallDelta(
                index=0, id=f"c{len(messages)}", name="get_weather", arguments='{"city":"北京"}'
            )
            yield TurnDone(finish_reason="tool_calls")
            _ = has_tool

    registry = ToolRegistry()
    registry.register(build_spec(lambda city: "晴"))
    loop = AgentLoop(LoopProvider(), registry, max_steps=3)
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

    class BadToolProvider:
        async def stream(self, messages, tools=None, cancel=None):
            from agent_core.providers.base import TextDelta, ToolCallDelta, TurnDone

            if not any(m.get("role") == "tool" for m in messages):
                yield ToolCallDelta(index=0, id="x1", name="not_exist", arguments="{}")
                yield TurnDone(finish_reason="tool_calls")
                return
            yield TextDelta("抱歉，查不到。")
            yield TurnDone(finish_reason="stop")

    loop = AgentLoop(BadToolProvider(), ToolRegistry(), max_steps=3)
    session = Session()
    events = await _collect(loop, session, "试试")

    result = next(e for e in events if e.type == "tool_result")
    assert result.data["ok"] is False
    assert "不存在" in result.data["content"]
    assert events[-1].data["reason"] == "completed"
