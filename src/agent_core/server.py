"""HTTP 层：把 loop 的事件流变成 SSE。

这一层故意做得很薄 —— 换 WebSocket、换 gRPC、换电话网关，都只动这个文件，
loop.py 一行不用改。这就是「内核与接入分离」的实际收益。
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse, StreamingResponse
from pydantic import BaseModel

from .cancel import CancelToken
from .config import Settings, build_loop
from .loop import AgentLoop
from .session import Session

logger = logging.getLogger(__name__)

settings = Settings()
loop: AgentLoop = build_loop(settings)

app = FastAPI(title="agent-core", version="0.1.0")

_sessions: dict[str, Session] = {}
_cancels: dict[str, CancelToken] = {}


class ChatRequest(BaseModel):
    message: str


def _sse(event: str, data: dict[str, Any]) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.get("/healthz")
async def healthz() -> dict[str, Any]:
    return {
        "ok": True,
        "model": "fake" if settings.agent_fake else settings.agent_model,
        "max_steps": settings.agent_max_steps,
        "sessions": len(_sessions),
    }


@app.post("/sessions")
async def create_session() -> dict[str, str]:
    session = Session()
    _sessions[session.id] = session
    return {"session_id": session.id}


@app.get("/sessions/{session_id}")
async def get_session(session_id: str) -> dict[str, Any]:
    session = _sessions.get(session_id)
    if session is None:
        raise HTTPException(404, "session not found")
    return session.to_dict()


@app.delete("/sessions/{session_id}")
async def delete_session(session_id: str) -> dict[str, bool]:
    _sessions.pop(session_id, None)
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
    session = _sessions.get(session_id)
    if session is None:
        raise HTTPException(404, "session not found")

    cancel_token = CancelToken()
    _cancels[session_id] = cancel_token

    async def event_stream() -> AsyncIterator[str]:
        try:
            async for event in loop.run(session, payload.message, cancel=cancel_token):
                yield _sse(event.type, event.data)
                await asyncio.sleep(0)  # 让出控制权，保证取消能及时生效
        except Exception as exc:  # noqa: BLE001
            logger.exception("loop crashed")
            yield _sse("error", {"message": str(exc)})
        finally:
            if _cancels.get(session_id) is cancel_token:
                _cancels.pop(session_id, None)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/", response_class=HTMLResponse)
async def index() -> str:
    return INDEX_HTML


INDEX_HTML = """<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<title>agent-core</title>
<style>
  :root { color-scheme: light; }
  body { font: 15px/1.6 -apple-system, system-ui, sans-serif; max-width: 760px;
         margin: 40px auto; padding: 0 16px; color: #1f2328; background: #fff; }
  h1 { font-size: 18px; margin: 0 0 4px; }
  .hint { color: #6b7280; font-size: 13px; margin-bottom: 20px; }
  #log { border: 1px solid #e5e7eb; border-radius: 8px; padding: 14px;
         min-height: 260px; white-space: pre-wrap; }
  .tool { color: #0b6bcb; font-size: 13px; }
  .step { color: #9ca3af; font-size: 12px; }
  .cue { color: #b45309; font-size: 12px; }
  form { display: flex; gap: 8px; margin-top: 12px; }
  input { flex: 1; padding: 9px 12px; border: 1px solid #d1d5db; border-radius: 8px; font: inherit; }
  button { padding: 9px 16px; border: 1px solid #d1d5db; border-radius: 8px;
           background: #f9fafb; font: inherit; cursor: pointer; }
  button:disabled { opacity: .5; cursor: default; }
</style></head>
<body>
<h1>agent-core</h1>
<div class="hint">试一句「北京天气怎么样」—— 会走一次完整的工具调用循环。</div>
<div id="log">准备就绪。</div>
<form id="f">
  <input id="q" value="北京天气怎么样" autocomplete="off">
  <button id="send">发送</button>
  <button id="stop" type="button">打断</button>
</form>
<script>
let sid = null, abortCtl = null;
const log = document.getElementById("log");
const send = document.getElementById("send");
function add(text, cls) {
  const span = document.createElement("span");
  if (cls) span.className = cls;
  span.textContent = text;
  log.appendChild(span);
  log.scrollTop = log.scrollHeight;
}
document.getElementById("stop").onclick = async () => {
  if (sid) await fetch(`/sessions/${sid}/cancel`, {method: "POST"});
};
document.getElementById("f").onsubmit = async (e) => {
  e.preventDefault();
  const q = document.getElementById("q").value.trim();
  if (!q) return;
  if (!sid) {
    sid = (await (await fetch("/sessions", {method: "POST"})).json()).session_id;
  }
  log.textContent = "";
  send.disabled = true;
  abortCtl = new AbortController();
  const res = await fetch(`/sessions/${sid}/chat`, {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({message: q}),
    signal: abortCtl.signal,
  });
  const reader = res.body.getReader();
  const dec = new TextDecoder();
  let buf = "";
  while (true) {
    const {value, done} = await reader.read();
    if (done) break;
    buf += dec.decode(value, {stream: true});
    const parts = buf.split("\\n\\n");
    buf = parts.pop();
    for (const block of parts) {
      const ev = /^event: (.*)$/m.exec(block);
      const dt = /^data: (.*)$/m.exec(block);
      if (!ev || !dt) continue;
      const type = ev[1], data = JSON.parse(dt[1]);
      if (type === "text") add(data.text);
      else if (type === "step") add(`\\n[第 ${data.step} 轮]\\n`, "step");
      else if (type === "tool_call") add(`\\n→ 调用 ${data.name}(${data.arguments})\\n`, "tool");
      else if (type === "tool_result") add(`← ${data.ok ? "成功" : "失败"} ${data.content} (${data.elapsed_ms}ms)\\n`, "tool");
      else if (type === "done") add(`\\n[${data.reason} · ${data.steps} 轮]\\n`, "cue");
      else if (type === "error") add(`\\n[错误] ${data.message}\\n`, "cue");
    }
  }
  send.disabled = false;
};
</script>
</body></html>"""
