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


def _vec(values: list[float]) -> str:
    """pgvector 的文本输入格式：[0.1,0.2,...]，由 `CAST(... AS vector)` 转。"""
    return json.dumps([float(v) for v in values])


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
        risk_level: str = "low",
    ) -> int:
        """建工具并同时落 v1。两条 INSERT 在同一个事务里，不会出现「有工具没版本」。"""
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO tools (name, description, enabled, risk_level)"
                    " VALUES (:name, :description, :enabled, :risk_level)"
                    " ON CONFLICT (name) DO NOTHING"
                    " RETURNING id"
                ),
                {
                    "name": name,
                    "description": description,
                    "enabled": enabled,
                    "risk_level": risk_level,
                },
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

    def set_risk_level(self, name: str, risk_level: str) -> bool:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "UPDATE tools SET risk_level = :risk_level, updated_at = now()"
                    " WHERE name = :name RETURNING id"
                ),
                {"name": name, "risk_level": risk_level},
            ).first()
        return row is not None

    def replace_embeddings(self, items: list[tuple[int, list[float]]]) -> int:
        """整表替换向量：先清空再写入，同一事务。

        向量是派生数据，全量重算最简单；工具新增 / 改描述 / 换模型后重跑一次即可。
        """
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM tool_embeddings"))
            if items:
                conn.execute(
                    text(
                        "INSERT INTO tool_embeddings (tool_version_id, embedding)"
                        " VALUES (:tool_version_id, CAST(:embedding AS vector))"
                    ),
                    [
                        {"tool_version_id": vid, "embedding": _vec(vec)}
                        for vid, vec in items
                    ],
                )
        return len(items)

    # ------------------------------------------------------------------ 读

    def list_tools(self, enabled_only: bool = False) -> list[dict[str, Any]]:
        sql = (
            "SELECT t.name, t.description, t.enabled, t.risk_level,"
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
                    "SELECT t.name, t.description, t.enabled, t.risk_level,"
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
        """每个启用工具的**最新版本**。注册表加载、算向量都用这一份。

        LATERAL 子查询是「每组取最新一行」，比 `WHERE version = (SELECT MAX...)`
        少扫一遍，也不会因为并列版本取到两行。
        """
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT v.id AS tool_version_id, t.name, t.description, t.risk_level,"
                    "       v.version, v.input_schema, v.executor"
                    " FROM tools t"
                    " JOIN LATERAL ("
                    "     SELECT id, version, input_schema, executor FROM tool_versions"
                    "     WHERE tool_id = t.id ORDER BY version DESC LIMIT 1"
                    " ) v ON true"
                    " WHERE t.enabled"
                    " ORDER BY t.name"
                )
            ).mappings().all()
        return [dict(r) for r in rows]

    def literal_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        """字面召回：pg_trgm 的 word_similarity，字符三元组重叠。

        用 word_similarity 而不是 similarity：后者拿整段描述和短 query 比，长描述会把
        分数稀释到接近 0；word_similarity 找的是「描述里跟 query 最像的那一段」。
        """
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT t.name,"
                    "       word_similarity(:q, t.name || ' ' || t.description) AS score"
                    " FROM tools t"
                    " WHERE t.enabled"
                    "   AND word_similarity(:q, t.name || ' ' || t.description) > 0"
                    " ORDER BY score DESC"
                    " LIMIT :limit"
                ),
                {"q": query, "limit": limit},
            ).mappings().all()
        return [dict(r) for r in rows]

    def vector_search(self, query_vector: list[float], limit: int) -> list[dict[str, Any]]:
        """向量召回：启用工具最新版本的向量，按余弦距离取最近的 limit 个。

        `<=>` 是 pgvector 的余弦距离（0 相同 ~ 2 相反），1 - 距离 = 余弦相似度。
        """
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT t.name,"
                    "       1 - (e.embedding <=> CAST(:q AS vector)) AS score"
                    " FROM tools t"
                    " JOIN LATERAL ("
                    "     SELECT id FROM tool_versions"
                    "     WHERE tool_id = t.id ORDER BY version DESC LIMIT 1"
                    " ) v ON true"
                    " JOIN tool_embeddings e ON e.tool_version_id = v.id"
                    " WHERE t.enabled"
                    " ORDER BY e.embedding <=> CAST(:q AS vector)"
                    " LIMIT :limit"
                ),
                {"q": _vec(query_vector), "limit": limit},
            ).mappings().all()
        return [dict(r) for r in rows]


    # ------------------------------------------------------------ 调用审计（M4）

    def create_tool_call(
        self,
        *,
        session_id: str,
        call_id: str,
        tool_name: str,
        tool_version: int | None = None,
        risk_level: str = "low",
        arguments: dict[str, Any] | None = None,
        status: str = "running",
        result: str | None = None,
        error: str | None = None,
        elapsed_ms: int = 0,
        idempotency_key: str | None = None,
    ) -> int:
        """插入一次调用记录，返回行 id。执行前先落 running，结束后再收尾。"""
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    "INSERT INTO tool_calls ("
                    "  session_id, call_id, tool_name, tool_version, risk_level,"
                    "  arguments, result, error, status, elapsed_ms, idempotency_key"
                    ") VALUES ("
                    "  :session_id, :call_id, :tool_name, :tool_version, :risk_level,"
                    "  CAST(:arguments AS jsonb), :result, :error, :status, :elapsed_ms,"
                    "  :idempotency_key"
                    ") RETURNING id"
                ),
                {
                    "session_id": session_id,
                    "call_id": call_id,
                    "tool_name": tool_name,
                    "tool_version": tool_version,
                    "risk_level": risk_level,
                    "arguments": _json(arguments or {}),
                    "result": result,
                    "error": error,
                    "status": status,
                    "elapsed_ms": elapsed_ms,
                    "idempotency_key": idempotency_key,
                },
            ).first()
        return int(row[0]) if row else 0

    def finish_tool_call(
        self,
        record_id: int,
        *,
        status: str,
        result: str | None = None,
        error: str | None = None,
        elapsed_ms: int = 0,
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE tool_calls"
                    " SET status = :status, result = :result, error = :error,"
                    "     elapsed_ms = :elapsed_ms, finished_at = now()"
                    " WHERE id = :id"
                ),
                {
                    "id": record_id,
                    "status": status,
                    "result": result,
                    "error": error,
                    "elapsed_ms": elapsed_ms,
                },
            )

    def find_successful_call(self, idempotency_key: str) -> dict[str, Any] | None:
        """同幂等键已经成功执行过的调用，用来避免重复副作用。"""
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT id, tool_name, result, elapsed_ms"
                    " FROM tool_calls"
                    " WHERE idempotency_key = :key AND status = 'success'"
                    " ORDER BY id LIMIT 1"
                ),
                {"key": idempotency_key},
            ).mappings().first()
        return dict(row) if row else None

    def list_tool_calls(
        self, limit: int = 50, session_id: str | None = None
    ) -> list[dict[str, Any]]:
        """最近的调用记录（倒序）。页面展示和事后排查用。"""
        sql = (
            "SELECT id, session_id, call_id, tool_name, tool_version, risk_level,"
            "       arguments, result, error, status, elapsed_ms, idempotency_key,"
            "       created_at, finished_at"
            " FROM tool_calls"
        )
        params: dict[str, Any] = {"limit": limit}
        if session_id:
            sql += " WHERE session_id = :session_id"
            params["session_id"] = session_id
        sql += " ORDER BY id DESC LIMIT :limit"
        with self.engine.connect() as conn:
            rows = conn.execute(text(sql), params).mappings().all()
        return [dict(r) for r in rows]

    # ---------------------------------------------------------------- 维护

    def delete_tool(self, name: str) -> bool:
        """删工具（版本靠外键 cascade 一起走）。给测试和手工清理用。"""
        with self.engine.begin() as conn:
            row = conn.execute(
                text("DELETE FROM tools WHERE name = :name RETURNING id"), {"name": name}
            ).first()
        return row is not None
