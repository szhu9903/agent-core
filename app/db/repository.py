"""工具表的读写。

这个文件是**唯一**写 SQL 的地方。业务代码（registry / server / loader）只调方法，
不拼 SQL —— 以后换表结构、加索引、加字段，改这里一处。

用 SQLAlchemy 的 `text()` 加命名参数，不拼字符串：参数绑定由驱动做，
既不用手写转义，也不会因为工具描述里带引号把 SQL 搞坏。
"""

from __future__ import annotations

import json
from typing import Any

from sqlalchemy import Engine, text


class ToolExists(Exception):
    """同名工具已存在。"""


class ToolNotFound(Exception):
    """工具不存在。"""


def _json(value: Any) -> str:
    """jsonb 列要字符串进去，由 `CAST(... AS jsonb)` 转。"""
    return json.dumps(value, ensure_ascii=False)


class ToolRepository:
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # ------------------------------------------------------------------ 写

    def create_tool(
        self,
        name: str,
        description: str,
        input_schema: dict[str, Any],
        executor: dict[str, Any],
        enabled: bool = True,
    ) -> int:
        """建工具并同时落 v1。两条 INSERT 在同一个事务里，不会出现「有工具没版本」。"""
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO tools (name, description, enabled)"
                    " VALUES (:name, :description, :enabled)"
                    " ON CONFLICT (name) DO NOTHING"
                    " RETURNING id"
                ),
                {"name": name, "description": description, "enabled": enabled},
            ).first()
            if row is None:
                raise ToolExists(name)

            tool_id = int(row[0])
            conn.execute(
                text(
                    "INSERT INTO tool_versions (tool_id, version, input_schema, executor)"
                    " VALUES (:tool_id, 1, CAST(:input_schema AS jsonb), CAST(:executor AS jsonb))"
                ),
                {
                    "tool_id": tool_id,
                    "input_schema": _json(input_schema),
                    "executor": _json(executor),
                },
            )
        return tool_id

    def publish_version(
        self,
        name: str,
        input_schema: dict[str, Any],
        executor: dict[str, Any],
    ) -> int:
        """发一个新版本，版本号 = 当前最大值 + 1。

        没有 UPDATE 路径：旧版本永远留着，这就是「不可原地覆盖」的落地方式。
        """
        with self.engine.begin() as conn:
            row = conn.execute(
                text("SELECT id FROM tools WHERE name = :name"), {"name": name}
            ).first()
            if row is None:
                raise ToolNotFound(name)

            row = conn.execute(
                text(
                    "INSERT INTO tool_versions (tool_id, version, input_schema, executor)"
                    " SELECT :tool_id, COALESCE(MAX(version), 0) + 1,"
                    "        CAST(:input_schema AS jsonb), CAST(:executor AS jsonb)"
                    " FROM tool_versions WHERE tool_id = :tool_id"
                    " RETURNING version"
                ),
                {
                    "tool_id": int(row[0]),
                    "input_schema": _json(input_schema),
                    "executor": _json(executor),
                },
            ).first()
        if row is None:
            # INSERT ... SELECT 一定产出一行，除非工具在事务中间被删了
            raise ToolNotFound(name)
        return int(row[0])

    def set_enabled(self, name: str, enabled: bool) -> bool:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "UPDATE tools SET enabled = :enabled, updated_at = now()"
                    " WHERE name = :name RETURNING id"
                ),
                {"name": name, "enabled": enabled},
            ).first()
        return row is not None

    # ------------------------------------------------------------------ 读

    def list_tools(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = (
            "SELECT t.name, t.description, t.enabled,"
            "       COALESCE(v.latest, 0) AS latest_version,"
            "       COALESCE(v.total, 0)  AS version_count"
            " FROM tools t"
            " LEFT JOIN ("
            "     SELECT tool_id, MAX(version) AS latest, COUNT(*) AS total"
            "     FROM tool_versions GROUP BY tool_id"
            " ) v ON v.tool_id = t.id"
        )
        if enabled_only:
            sql += " WHERE t.enabled"
        sql += " ORDER BY t.name"

        with self.engine.connect() as conn:
            rows = conn.execute(text(sql)).mappings().all()
        return [dict(r) for r in rows]

    def get_tool(self, name: str, version: int | None = None) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT t.name, t.description, t.enabled,"
                    "       v.version, v.input_schema, v.executor"
                    " FROM tools t JOIN tool_versions v ON v.tool_id = t.id"
                    " WHERE t.name = :name"
                    "   AND (CAST(:version AS integer) IS NULL OR v.version = :version)"
                    " ORDER BY v.version DESC LIMIT 1"
                ),
                {"name": name, "version": version},
            ).mappings().first()
        return dict(row) if row else None

    def enabled_specs(self) -> list[dict[str, Any]]:
        """每个启用工具的**最新版本**。注册表启动时就加载这一份。

        LATERAL 子查询是「每组取最新一行」，比 `WHERE version = (SELECT MAX...)`
        少扫一遍，也不会因为并列版本取到两行。
        """
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT t.name, t.description, v.version,"
                    "       v.input_schema, v.executor"
                    " FROM tools t"
                    " JOIN LATERAL ("
                    "     SELECT version, input_schema, executor FROM tool_versions"
                    "     WHERE tool_id = t.id ORDER BY version DESC LIMIT 1"
                    " ) v ON true"
                    " WHERE t.enabled"
                    " ORDER BY t.name"
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- 维护

    def delete_tool(self, name: str) -> bool:
        """删工具（版本靠外键 cascade 一起走）。给测试和手工清理用。"""
        with self.engine.begin() as conn:
            row = conn.execute(
                text("DELETE FROM tools WHERE name = :name RETURNING id"), {"name": name}
            ).first()
        return row is not None
