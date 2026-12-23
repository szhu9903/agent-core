"""同会话确认：高风险工具执行前，让当前用户点允许 / 拒绝。

这里只放“怎么问人”的抽象和进程内实现，不涉及跨用户审批。
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Protocol

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class ConfirmationRequest:
    session_id: str
    call_id: str
    tool_name: str
    arguments: str
    risk_level: str = "high"


class Confirmer(Protocol):
    async def confirm(self, request: ConfirmationRequest) -> bool: ...


class SessionConfirmationBroker:
    """服务端用：把等待确认的 future 按 (session_id, call_id) 挂起，

    前端 POST /sessions/{id}/confirm 时调 resolve() 放行或拒绝。
    """

    def __init__(self, timeout: float = 120.0) -> None:
        self.timeout = timeout
        self._pending: dict[tuple[str, str], asyncio.Future[bool]] = {}

    async def confirm(self, request: ConfirmationRequest) -> bool:
        key = (request.session_id, request.call_id)
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending[key] = future
        try:
            return await asyncio.wait_for(future, timeout=self.timeout)
        except TimeoutError:
            logger.warning("等待确认超时 session=%s call=%s", *key)
            return False
        finally:
            if self._pending.get(key) is future:
                self._pending.pop(key, None)

    def resolve(self, session_id: str, call_id: str, allow: bool) -> bool:
        """前端提交决定。找不到等待中的 future 说明已超时或已处理，返回 False。"""
        key = (session_id, call_id)
        future = self._pending.get(key)
        if future is None or future.done():
            return False
        future.set_result(allow)
        return True

    def cancel_session(self, session_id: str) -> None:
        """打断时把所有待确认的调用按拒绝处理，让等待中的 loop 立刻醒来。"""
        for (sid, _call_id), future in list(self._pending.items()):
            if sid == session_id and not future.done():
                future.set_result(False)


