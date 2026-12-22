"""把代码里 `@tool` 装饰过的函数写进数据库：`python -m app.db.seed_tools`（或 `make db-seed`）。

**不建表。** 表由人手工建，建表语句就是 `app/db/schema.sql`：

    psql -U postgres -d agent_core -f app/db/schema.sql

这个脚本只做一件事：把本地函数对应的工具定义灌进库里。
幂等 —— 已存在的工具不会被覆盖，想改定义走 `POST /tools/{name}/versions`。
"""

from __future__ import annotations

import sys

from sqlalchemy import Engine

from ..config import Settings
from ..tools.registry import default_registry
from . import build_engine
from .repository import ToolExists, ToolRepository


def seed(engine: Engine) -> list[str]:
    """把 `@tool` 装饰过的函数写进数据库，返回本次新增的工具名。"""
    repo = ToolRepository(engine)
    created: list[str] = []

    for spec in default_registry().specs():
        if spec.func is None:
            continue
        target = f"{spec.func.__module__}:{spec.func.__name__}"
        try:
            repo.create_tool(
                name=spec.name,
                description=spec.description,
                input_schema=spec.parameters,
                executor={"kind": "local", "target": target},
                risk_level=spec.risk_level,
            )
        except ToolExists:
            continue
        created.append(spec.name)

    return created


def main() -> int:
    settings = Settings()
    if not settings.agent_database_url:
        print("缺少 AGENT_DATABASE_URL，先在 .env 里填上数据库连接串。", file=sys.stderr)
        return 1

    engine = build_engine(settings.agent_database_url)
    created = seed(engine)
    engine.dispose()

    if created:
        print(f"新增工具 {len(created)} 个：{'、'.join(created)}")
    else:
        print("工具已存在，未新增（定义不会被覆盖）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
