"""trace 汇总逻辑。不联网、不落盘。"""

from __future__ import annotations

from app.loop import LoopEvent
from app.trace import MemorySink, TraceRecorder


def test_summarizes_one_completed_run():
    sink = MemorySink()
    rec = TraceRecorder(session_id="s1", sink=sink)

    rec.observe(LoopEvent("step", {"step": 1}))
    rec.observe(LoopEvent("text", {"text": "我查一下"}))
    rec.observe(LoopEvent("tool_call", {"id": "c1", "name": "get_weather"}))
    rec.observe(
        LoopEvent(
            "tool_result",
            {"id": "c1", "name": "get_weather", "ok": True, "elapsed_ms": 12},
        )
    )
    rec.observe(LoopEvent("step", {"step": 2}))
    rec.observe(LoopEvent("text", {"text": "北京晴"}))
    rec.observe(
        LoopEvent(
            "done",
            {"reason": "completed", "usage": {"prompt_tokens": 120, "completion_tokens": 45}},
        )
    )
    rec.finish()

    assert len(sink.records) == 1
    record = sink.records[0]
    assert record["reason"] == "completed"
    assert record["ttft_ms"] is not None
    assert len(record["steps"]) == 2
    assert record["tools"] == [{"name": "get_weather", "ok": True, "elapsed_ms": 12}]
    assert record["usage"]["total_tokens"] == 165
    assert record["error"] is None


def test_marks_unfinished_run_as_client_gone():
    """消费方中途断开 → loop 发不出 done，只能由 trace 记成 client_gone。"""
    sink = MemorySink()
    rec = TraceRecorder(session_id="s1", sink=sink)
    rec.observe(LoopEvent("step", {"step": 1}))
    rec.observe(LoopEvent("text", {"text": "半"}))
    rec.finish()

    assert sink.records[0]["reason"] == "client_gone"


def test_finish_is_idempotent():
    sink = MemorySink()
    rec = TraceRecorder(session_id="s1", sink=sink)
    rec.observe(LoopEvent("done", {"reason": "completed"}))
    rec.finish()
    rec.finish()

    assert len(sink.records) == 1


def test_llm_error_is_carried_into_record():
    sink = MemorySink()
    rec = TraceRecorder(session_id="s1", sink=sink)
    rec.observe(LoopEvent("error", {"message": "401 unauthorized"}))
    rec.observe(LoopEvent("done", {"reason": "llm_error", "error": "401 unauthorized"}))
    rec.finish()

    assert sink.records[0]["reason"] == "llm_error"
    assert sink.records[0]["error"] == "401 unauthorized"
