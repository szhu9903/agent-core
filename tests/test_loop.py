"""循环行为的回归测试。用本文件里的桩 provider，不联网、不花钱。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any

from app.cancel import CancelToken
from app.loop import AgentLoop
from app.providers.base import Chunk, TextDelta, ToolCallDelta, TurnDone
from app.session import Session
from app.tools.registry import ToolRegistry, build_spec
from app.trace import MemorySink, TraceRecorder, traced_events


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


class BrokenProvider:
    """模拟鉴权失败 / 网络错误：stream 一开始就抛。"""

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        if False:  # 让这个方法成为 async generator
            yield TextDelta("")
        raise RuntimeError("401 unauthorized")


class UsageTail:
    """真实的 OpenAI 形态：finish_reason 一个 chunk，usage 是之后单独一个。"""

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        yield TextDelta("好的。")
        yield TurnDone(finish_reason="stop")
        yield TurnDone(prompt_tokens=10, completion_tokens=5)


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


async def test_llm_error_ends_with_done_not_silence():
    """模型侧失败也要有明确结局，不能只发一个 error 就没了。"""
    loop = _loop(BrokenProvider())
    events = await _collect(loop, Session(), "你好")

    assert [e.type for e in events][-2:] == ["error", "done"]
    assert events[-1].data["reason"] == "llm_error"
    assert "401" in events[-1].data["error"]


async def test_usage_tail_is_not_dropped():
    """usage 是 finish_reason 之后单独来的，提前 break 就丢了。"""
    loop = _loop(UsageTail())
    events = await _collect(loop, Session(), "你好")

    assert events[-1].data["usage"] == {"prompt_tokens": 10, "completion_tokens": 5}


async def test_traced_run_writes_one_record():
    sink = MemorySink()
    loop = _loop()
    session = Session()
    recorder = TraceRecorder(session_id=session.id, sink=sink)

    events = [e async for e in traced_events(loop.run(session, "北京天气"), recorder)]

    assert events[-1].data["reason"] == "completed"
    assert len(sink.records) == 1
    record = sink.records[0]
    assert record["reason"] == "completed"
    assert record["tools"][0]["name"] == "get_weather"
    assert len(record["steps"]) == 2
    assert record["ttft_ms"] is not None


class TwoToolsInOneTurn:
    """一次下发两个工具调用 —— 模型"并行"要两个工具时的真实形态。"""

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        if not any(m.get("role") == "tool" for m in messages):
            yield ToolCallDelta(index=0, id="c1", name="trip", arguments='{"who": "甲"}')
            yield ToolCallDelta(index=1, id="c2", name="trip", arguments='{"who": "乙"}')
            yield TurnDone(finish_reason="tool_calls")
            return
        yield TextDelta("好。")
        yield TurnDone(finish_reason="stop")


def _pairs_ok(messages: list[dict[str, Any]]) -> bool:
    """每个 tool_call 都有对应结果，且没有孤立 tool 消息。"""
    asked = [
        c["id"]
        for m in messages
        if m.get("role") == "assistant" and m.get("tool_calls")
        for c in m["tool_calls"]
    ]
    answered = [m["tool_call_id"] for m in messages if m.get("role") == "tool"]
    return sorted(asked) == sorted(answered)


async def test_cancel_between_two_tools_leaves_paired_history():
    """第一个工具执行中被打断 → 第二个补占位，历史必须自身完整。

    这是第三道自测题的回归：模型一次要两个工具时打断，assistant 里写着两个
    call，只回填了一个，剩下的不补就是坏消息，下一次请求直接 400。
    """
    cancel = CancelToken()
    registry = ToolRegistry()

    def trip(who: str) -> str:
        """走到目的地。

        :param who: 谁
        """
        cancel.cancel("user_abort")  # 模拟执行中途被打断
        return f"{who} 到了"

    registry.register(build_spec(trip))
    loop = AgentLoop(TwoToolsInOneTurn(), registry)
    session = Session()

    events = [e async for e in loop.run(session, "两个人一起走", cancel=cancel)]

    assert events[-1].data["reason"] == "cancelled"
    assert [e.type for e in events].count("tool_result") == 1  # 第二个没执行

    roles = [m["role"] for m in session.messages]
    assert roles == ["user", "assistant", "tool", "tool"]

    assert session.messages[2]["tool_call_id"] == "c1"
    assert "到了" in session.messages[2]["content"]
    assert session.messages[3]["tool_call_id"] == "c2"
    assert "中断" in session.messages[3]["content"]

    # 关键：不靠清理函数兜底，历史本身就是合法的
    assert _pairs_ok(session.messages)


def test_dangling_tool_calls_dropped_when_tail_is_tool():
    """末尾是 tool 消息的悬挂也要剔除 —— 旧实现只看最后一条，这种形态会漏。"""
    session = Session()
    session.append({"role": "user", "content": "查两件事"})
    session.append(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
                {"id": "c2", "type": "function", "function": {"name": "b", "arguments": "{}"}},
            ],
        }
    )
    session.append({"role": "tool", "tool_call_id": "c1", "content": "A"})

    assert [m["role"] for m in session.build_messages()] == ["system", "user"]


def test_complete_pair_survives_repair():
    """配齐的往返不能被误删。"""
    session = Session()
    session.append({"role": "user", "content": "查"})
    session.append(
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "a", "arguments": "{}"}},
            ],
        }
    )
    session.append({"role": "tool", "tool_call_id": "c1", "content": "A"})

    assert [m["role"] for m in session.build_messages()] == [
        "system",
        "user",
        "assistant",
        "tool",
    ]
