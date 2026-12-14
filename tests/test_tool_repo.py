"""ToolRepository 的集成测试 —— 需要真实 PG。

跑法：

    AGENT_TEST_DATABASE_URL=postgresql+psycopg://postgres:pass@localhost:5432/agent_core \
        uv run pytest tests/test_tool_repo.py -q

前提：目标库里两张表已经建好（`psql -d agent_core -f app/db/schema.sql`）。
测试不建表，也不会去判断表在不在 —— 表是人的事。

没设这个环境变量就整体跳过：默认不碰任何数据库，`make test` 依然是「不需要 Key、不花钱」。
工具名带随机后缀，不会污染库里已有的数据；测完自己删干净。
"""

from __future__ import annotations

import os
import uuid

import pytest
from app.db import build_engine
from app.db.repository import ToolExists, ToolNotFound, ToolRepository

URL = os.getenv("AGENT_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(
    not URL, reason="需要 AGENT_TEST_DATABASE_URL 指向一个可写的测试库"
)

SCHEMA_V1 = {
    "type": "object",
    "properties": {"city": {"type": "string"}},
    "required": ["city"],
}
SCHEMA_V2 = {
    "type": "object",
    "properties": {"city": {"type": "string"}, "unit": {"type": "string"}},
    "required": ["city"],
}
EXECUTOR = {"kind": "local", "target": "app.tools.general.weather:get_weather"}


@pytest.fixture(scope="module")
def repo():
    engine = build_engine(URL)
    yield ToolRepository(engine)
    engine.dispose()


@pytest.fixture
def name(repo: ToolRepository):
    """随机工具名，用完（哪怕断言失败）也删干净。"""
    n = f"tmp_tool_{uuid.uuid4().hex[:8]}"
    yield n
    repo.delete_tool(n)


def test_create_then_read_back(repo: ToolRepository, name: str) -> None:
    repo.create_tool(name, "临时工具", SCHEMA_V1, EXECUTOR)

    row = repo.get_tool(name)
    assert row is not None
    assert row["version"] == 1
    assert row["input_schema"] == SCHEMA_V1
    assert row["executor"] == EXECUTOR

    assert name in [t["name"] for t in repo.list_tools()]


def test_duplicate_name_is_rejected(repo: ToolRepository, name: str) -> None:
    repo.create_tool(name, "临时工具", SCHEMA_V1, EXECUTOR)
    with pytest.raises(ToolExists):
        repo.create_tool(name, "重复建", SCHEMA_V1, EXECUTOR)


def test_publish_version_keeps_history(repo: ToolRepository, name: str) -> None:
    repo.create_tool(name, "临时工具", SCHEMA_V1, EXECUTOR)
    assert repo.publish_version(name, SCHEMA_V2, EXECUTOR) == 2

    latest = repo.get_tool(name)
    assert latest is not None and latest["version"] == 2

    old = repo.get_tool(name, version=1)
    assert old is not None and old["input_schema"] == SCHEMA_V1, "旧版本必须还能查回来"


def test_publish_unknown_tool_raises(repo: ToolRepository, name: str) -> None:
    with pytest.raises(ToolNotFound):
        repo.publish_version(name, SCHEMA_V1, EXECUTOR)


def test_disable_hides_tool_from_specs(repo: ToolRepository, name: str) -> None:
    repo.create_tool(name, "临时工具", SCHEMA_V1, EXECUTOR)
    assert name in {row["name"] for row in repo.enabled_specs()}

    assert repo.set_enabled(name, False) is True
    assert name not in {row["name"] for row in repo.enabled_specs()}
    # 返回值表示「工具在不在」，不是「值变没变」：重复停用仍算成功
    assert repo.set_enabled(f"{name}_missing", False) is False


def test_delete_cascades_versions(repo: ToolRepository, name: str) -> None:
    repo.create_tool(name, "临时工具", SCHEMA_V1, EXECUTOR)
    assert repo.delete_tool(name) is True
    assert repo.get_tool(name) is None
