"""会话存储 —— 把「会话放在哪儿」从进程内存里拆出来。

为什么要有这一层：`server.py` 原本用模块级 dict 存会话，进程一重启全丢，
多实例部署时请求打到另一台直接 404。接口先定成 get / save / delete 三个方法，
实现先给内存和 SQLite；将来换 Postgres 只加一个类，`server.py` 一行不用改。

SQLite 这里是同步调用。会话读写的量级是「每轮一次」，本地文件微秒级，
不值得为它引入异步驱动。
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Protocol

from .session import Session

_SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id         TEXT PRIMARY KEY,
    data       TEXT NOT NULL,
    updated_at REAL NOT NULL
)
"""


class SessionStore(Protocol):
    def get(self, session_id: str) -> Session | None: ...

    def save(self, session: Session) -> None: ...

    def delete(self, session_id: str) -> None: ...


class MemoryStore:
    """进程内存储。测试默认用它，跑完即弃。"""

    def __init__(self) -> None:
        self._data: dict[str, Session] = {}

    def get(self, session_id: str) -> Session | None:
        return self._data.get(session_id)

    def save(self, session: Session) -> None:
        self._data[session.id] = session

    def delete(self, session_id: str) -> None:
        self._data.pop(session_id, None)

    def __len__(self) -> int:
        return len(self._data)


class SQLiteStore:
    """落盘存储。整条会话序列化成一个 JSON 字段，够用且不用拆表。

    连接用 check_same_thread=False：FastAPI 可能在不同线程里调它，真正的并发
    保护靠下面这把锁。
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        # 允许别的线程拿着同一个连接对象来 execute
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        with self._lock:
            self._conn.execute(_SCHEMA)
            self._conn.commit()

    def get(self, session_id: str) -> Session | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT data FROM sessions WHERE id = ?", (session_id,)
            ).fetchone()
        if row is None:
            return None
        return Session.from_dict(json.loads(row[0]))

    def save(self, session: Session) -> None:
        payload = json.dumps(session.to_dict(), ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                "INSERT INTO sessions (id, data, updated_at) VALUES (?, ?, ?)"
                " ON CONFLICT(id) DO UPDATE SET data = excluded.data,"
                " updated_at = excluded.updated_at",
                (session.id, payload, time.time()),
            )
            self._conn.commit()

    def delete(self, session_id: str) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()
