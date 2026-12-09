"""会话存储的往返与持久化。SQLite 用 tmp_path，不碰真实数据目录。"""

from __future__ import annotations

from pathlib import Path

from app.session import Session
from app.store import MemoryStore, SQLiteStore


def _seed(session: Session) -> Session:
    session.append_user("你好")
    session.append({"role": "assistant", "content": "在的"})
    return session


def test_memory_store_roundtrip():
    store = MemoryStore()
    session = _seed(Session())
    store.save(session)

    loaded = store.get(session.id)
    assert loaded is not None
    assert loaded.messages == session.messages

    store.delete(session.id)
    assert store.get(session.id) is None


def test_sqlite_store_survives_new_connection(tmp_path: Path):
    """换一个连接还能读到 —— 说明真的落盘了，进程重启不丢。"""
    path = tmp_path / "agent.db"
    session = _seed(Session())

    first = SQLiteStore(path)
    first.save(session)
    first.close()

    reopened = SQLiteStore(path)
    loaded = reopened.get(session.id)
    assert loaded is not None
    assert loaded.messages == session.messages
    assert loaded.system_prompt == session.system_prompt

    reopened.delete(session.id)
    assert reopened.get(session.id) is None
    reopened.close()


def test_sqlite_store_overwrites_same_id(tmp_path: Path):
    store = SQLiteStore(tmp_path / "agent.db")
    session = _seed(Session())
    store.save(session)

    session.append_user("再问一句")
    store.save(session)

    loaded = store.get(session.id)
    assert loaded is not None
    assert len(loaded.messages) == 3
    store.close()
