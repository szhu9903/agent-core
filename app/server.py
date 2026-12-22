"""HTTP 层：把 loop 的事件流变成 SSE。

这一层故意做得很薄 —— 换 WebSocket、换 gRPC、换电话网关，都只动这个文件，
loop.py 一行不用改。这就是「内核与接入分离」的实际收益。
"""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel, Field

from .cancel import CancelToken
from .config import Settings, build_loop, build_repo, build_store
from .confirm import SessionConfirmationBroker
from .db.repository import ToolExists, ToolNotFound, ToolRepository
from .loop import AgentLoop
from .session import Session
from .store import SessionStore
from .tools.loader import spec_from_row
from .trace import JsonlSink, TraceRecorder, traced_events

logger = logging.getLogger(__name__)

# 页面是独立静态文件，启动时读一次进内存（改页面内容需重启服务）
_STATIC = Path(__file__).parent / "static"
INDEX_HTML = (_STATIC / "index.html").read_text(encoding="utf-8")
TOOLS_HTML = (_STATIC / "tools.html").read_text(encoding="utf-8")
CALLS_HTML = (_STATIC / "calls.html").read_text(encoding="utf-8")

settings = Settings()
store: SessionStore = build_store(settings)
repo: ToolRepository = build_repo(settings)
# 同会话高风险确认：按 (session_id, call_id) 挂起，POST /confirm 时唤醒
confirm_broker = SessionConfirmationBroker(timeout=settings.agent_confirm_timeout)
# 工具不再来自代码里的全局注册表，而是从数据库装载（启动时读一次快照）
loop: AgentLoop = build_loop(settings, repo=repo, confirmer=confirm_broker)
trace_sink = JsonlSink(settings.agent_trace_path)

app = FastAPI(title="agent-core", version="0.1.0")

# 会话状态已经外置到 store；这里只留「正在跑的取消令牌」，它本来就是进程内的东西
_cancels: dict[str, CancelToken] = {}


class ChatRequest(BaseModel):
    message: str


class ToolCreateRequest(BaseModel):
    name: str = Field(pattern=r"^[a-zA-Z_][a-zA-Z0-9_]*$")
    description: str = ""
    input_schema: dict[str, Any]
    executor: dict[str, Any]
    risk_level: Literal["low", "high"] = "low"


class ToolVersionRequest(BaseModel):
    input_schema: dict[str, Any]
    executor: dict[str, Any]


class ToolPatchRequest(BaseModel):
    enabled: bool | None = None
    risk_level: Literal["low", "high"] | None = None


class ConfirmRequest(BaseModel):
    call_id: str
    allow: bool


def _reload_tools() -> None:
    """工具表变了，把内存快照重载一遍 —— 不用重启进程。

    注意重载的是**同一个** registry 对象的内容，网关手里拿着它的引用，
    所以这里不需要重建 loop。
    """
    loop.registry.load([spec_from_row(row) for row in repo.enabled_specs()])


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {
        "ok": True,
        "model": settings.agent_model,
        "max_steps": settings.agent_max_steps,
        "store": settings.agent_store,
        "tools": len(loop.registry),
    }


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return INDEX_HTML


@app.get("/ui/tools", response_class=HTMLResponse)
async def tools_page() -> str:
    return TOOLS_HTML


@app.get("/ui/calls", response_class=HTMLResponse)
async def calls_page() -> str:
    return CALLS_HTML


# ---------------------------------------------------------------- 工具管理（M2）


@app.get("/tools")
async def list_tools(enabled_only: bool = False) -> list[dict[str, Any]]:
    return repo.list_tools(enabled_only=enabled_only)


@app.get("/tools/{name}")
async def get_tool(name: str, version: int | None = None) -> dict[str, Any]:
    """单个工具的最新版本（或指定版本）定义，页面发新版本时用来回填。"""
    row = repo.get_tool(name, version=version)
    if row is None:
        raise HTTPException(404, f"工具 {name} 不存在")
    return row


@app.post("/tools", status_code=201)
async def create_tool(payload: ToolCreateRequest) -> dict[str, Any]:
    """建工具 + v1。定义进库即生效，Agent 不用改代码、不用重启。"""
    try:
        repo.create_tool(
            name=payload.name,
            description=payload.description,
            input_schema=payload.input_schema,
            executor=payload.executor,
            risk_level=payload.risk_level,
        )
    except ToolExists:
        raise HTTPException(409, f"工具 {payload.name} 已存在，改定义请发新版本") from None
    _reload_tools()
    return {"name": payload.name, "version": 1}


@app.post("/tools/{name}/versions", status_code=201)
async def publish_tool_version(name: str, payload: ToolVersionRequest) -> dict[str, Any]:
    """发新版本。旧版本不删不改，按版本号还能查回来。"""
    try:
        version = repo.publish_version(name, payload.input_schema, payload.executor)
    except ToolNotFound:
        raise HTTPException(404, f"工具 {name} 不存在") from None
    _reload_tools()
    return {"name": name, "version": version}


@app.patch("/tools/{name}")
async def patch_tool(name: str, payload: ToolPatchRequest) -> dict[str, Any]:
    """启用 / 停用、调整风险等级。停用后模型立刻看不到了（schema 不再下发）。"""
    if payload.enabled is None and payload.risk_level is None:
        raise HTTPException(400, "至少提供 enabled 或 risk_level 之一")
    if payload.enabled is not None and not repo.set_enabled(name, payload.enabled):
        raise HTTPException(404, f"工具 {name} 不存在")
    if payload.risk_level is not None and not repo.set_risk_level(name, payload.risk_level):
        raise HTTPException(404, f"工具 {name} 不存在")
    _reload_tools()
    return {"name": name, "enabled": payload.enabled, "risk_level": payload.risk_level}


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
    confirm_broker.cancel_session(session_id)
    return {"deleted": True}


@app.post("/sessions/{session_id}/cancel")
async def cancel(session_id: str) -> dict[str, bool]:
    """打断正在生成的那一轮。语音场景里这是最高频的接口。"""
    token = _cancels.get(session_id)
    if token is None:
        return {"cancelled": False}
    token.cancel("user_abort")
    confirm_broker.cancel_session(session_id)
    return {"cancelled": True}


@app.get("/tool_calls")
async def list_tool_calls(
    limit: int = 50, session_id: str | None = None
) -> list[dict[str, Any]]:
    """最近的工具调用审计记录，倒序。"""
    limit = max(1, min(limit, 200))
    return repo.list_tool_calls(limit=limit, session_id=session_id)


@app.post("/sessions/{session_id}/confirm")
async def confirm_tool_call(session_id: str, payload: ConfirmRequest) -> dict[str, bool]:
    """同会话确认：对等待中的高风险工具调用提交 允许 / 拒绝。"""
    if not confirm_broker.resolve(session_id, payload.call_id, payload.allow):
        raise HTTPException(404, "没有待确认的调用（可能已超时或已处理）")
    return {"resolved": True}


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
