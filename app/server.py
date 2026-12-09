"""HTTP 层：把 loop 的事件流变成 SSE。

这一层故意做得很薄 —— 换 WebSocket、换 gRPC、换电话网关，都只动这个文件，
loop.py 一行不用改。这就是「内核与接入分离」的实际收益。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from .cancel import CancelToken
from .config import Settings, build_loop, build_store
from .loop import AgentLoop
from .session import Session
from .store import SessionStore
from .trace import JsonlSink, TraceRecorder, traced_events

logger = logging.getLogger(__name__)

# 首页是独立静态文件，启动时读一次进内存（改页面内容需重启服务）
INDEX_HTML = (Path(__file__).parent / "static" / "index.html").read_text(encoding="utf-8")

settings = Settings()
loop: AgentLoop = build_loop(settings)
store: SessionStore = build_store(settings)
trace_sink = JsonlSink(settings.agent_trace_path)

app = FastAPI(title="agent-core", version="0.1.0")

# 会话状态已经外置到 store；这里只留「正在跑的取消令牌」，它本来就是进程内的东西
_cancels: dict[str, CancelToken] = {}


class ChatRequest(BaseModel):
    message: str


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {
        "ok": True,
        "model": settings.agent_model,
        "max_steps": settings.agent_max_steps,
        "store": settings.agent_store,
    }


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return INDEX_HTML


@app.post("/sessions")
async def create_session() -> dict[str, str]:
    session = Session()
    store.save(session)
    return {"session_id": session.id}


@app.get("/sessions/{session_id}")
async def get_session(session_id: str) -> dict[str, Any]:
    session = store.get(session_id)
    if session is None:
        raise HTTPException(404, "session not found")
    return session.to_dict()


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str) -> dict[str, bool]:
    store.delete(session_id)
    _cancels.pop(session_id, None)
    return {"deleted": True}


@app.post("/sessions/{session_id}/cancel")
async def cancel(session_id: str) -> dict[str, bool]:
    """打断正在生成的那一轮。语音场景里这是最高频的接口。"""
    token = _cancels.get(session_id)
    if token is None:
        return {"cancelled": False}
    token.cancel("user_abort")
    return {"cancelled": True}


@app.post("/sessions/{session_id}/chat")
async def chat(session_id: str, payload: ChatRequest) -> StreamingResponse:
    session = store.get(session_id)
    if session is None:
        raise HTTPException(404, "session not found")

    # 一个会话同一时刻只允许一轮。_cancels 里有登记 = 有流还没收尾。
    # 两条流并发写同一个 Session.messages 会交错，assistant(tool_calls) 和它的
    # tool 结果被另一条的 user 隔开，下一轮发给模型直接 400。
    if session_id in _cancels:
        raise HTTPException(409, "上一轮还在生成，先取消或等它结束")

    cancel_token = CancelToken()
    _cancels[session_id] = cancel_token
    recorder = TraceRecorder(session_id=session_id, sink=trace_sink)

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for event in traced_events(
                loop.run(session, payload.message, cancel=cancel_token), recorder
            ):
                yield _sse(event.type, event.data)
        except Exception as exc:  # noqa: BLE001
            logger.exception("loop crashed")
            yield _sse("error", {"message": str(exc)})
        finally:
            # 无论正常结束、取消还是客户端断开，都把这轮写过的消息存下来
            try:
                store.save(session)
            except Exception:  # noqa: BLE001 —— 存储故障不能掩盖真正的错误
                logger.exception("会话保存失败 session=%s", session_id)
            # 只注销「自己的」登记：同一会话若已被新请求顶替，删的会是别人的 token
            if _cancels.get(session_id) is cancel_token:
                _cancels.pop(session_id, None)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
