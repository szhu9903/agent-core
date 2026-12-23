"""把启用工具的最新版本描述算成向量写进 `tool_embeddings`：

    python -m app.db.embed_tools     # 或 make embed-tools

**不建表。** `tool_embeddings` 的建表语句在 `app/db/schema.sql`，由人手工执行。
全量重算、幂等：工具新增 / 改描述 / 换 embedding 模型后跑一次即可。
"""

from __future__ import annotations

import sys

from sqlalchemy import Engine

from ..config import Settings, build_embedder
from ..embedding import Embedder
from . import build_engine
from .repository import ToolRepository


def embed_text(name: str, description: str) -> str:
    """送给 embedding 模型的文本：工具名 + 描述（名字里常带英文关键词，一起算上）。"""
    return f"{name}\n{description}"


def embed_all(engine: Engine, embedder: Embedder) -> int:
    repo = ToolRepository(engine)
    rows = repo.enabled_specs()
    texts = [embed_text(row["name"], row["description"]) for row in rows]
    vectors = embedder.embed_documents(texts)
    items = [
        (int(row["tool_version_id"]), vec)
        for row, vec in zip(rows, vectors, strict=True)
    ]
    return repo.replace_embeddings(items)


def main() -> int:
    settings = Settings()
    if not settings.agent_database_url:
        print("缺少 AGENT_DATABASE_URL，先在 .env 里填上数据库连接串。", file=sys.stderr)
        return 1

    engine = build_engine(settings.agent_database_url)
    count = embed_all(engine, build_embedder(settings))
    engine.dispose()

    print(f"已为 {count} 个启用工具写入向量（模型 {settings.agent_embed_model}）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
