"""数据库连接。

只用 SQLAlchemy 的 **Core** 一层：拿 engine、管连接池、做参数绑定。
SQL 全部手写在 `repository.py` 里，不用 ORM，也不引 Alembic ——
表结构就是一份 `schema.sql`，由人手工执行（`psql -f app/db/schema.sql`），
代码里不做建表。

连接串形如：postgresql+psycopg://user:pass@host:5432/dbname
"""

from __future__ import annotations

from sqlalchemy import Engine, create_engine


def build_engine(database_url: str) -> Engine:
    """pool_pre_ping：连接被数据库单方面掐掉（重启、空闲超时）时自动重连。"""
    return create_engine(
        database_url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
    )
