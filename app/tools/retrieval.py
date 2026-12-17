"""工具召回：从全部启用工具里选出最相关的几个，只把这几个的 schema 发给模型。

链路：两路各自取前 20 → RRF 融合 → 取前 top_k 个。

| 一路 | 手段 | 擅长 |
|---|---|---|
| 字面召回 | pg_trgm `word_similarity` | 精确词、编号、专有名词；可解释 |
| 向量召回 | pgvector 余弦距离 | 换个说法也能抓到（「卖得怎么样」→ 销售汇总） |
| RRF | 只看名次，不看原始分数 | 两路分数量纲不同，不能直接相加 |
"""

from __future__ import annotations

import asyncio

from ..db.repository import ToolRepository
from ..embedding import Embedder
from .registry import ToolRegistry, ToolSpec

# 每一路先各取前 CANDIDATES 个，再融合
CANDIDATES = 20
# RRF 常数：平滑用，不让第一名甩开后面太多
RRF_K = 60


class ToolRetriever:
    def __init__(
        self,
        repo: ToolRepository,
        embedder: Embedder,
        registry: ToolRegistry,
        top_k: int = 8,
    ) -> None:
        self.repo = repo
        self.embedder = embedder
        self.registry = registry
        self.top_k = top_k

    async def retrieve(self, query: str) -> list[ToolSpec]:
        """同步的模型推理和数据库查询丢到线程里，不阻塞事件循环。"""
        names = await asyncio.to_thread(self._retrieve_names, query)
        specs = [self.registry.get(name) for name in names]
        return [spec for spec in specs if spec is not None]

    def _retrieve_names(self, query: str) -> list[str]:
        vector = self.embedder.embed_query(query)
        literal_hits = self.repo.literal_search(query, CANDIDATES)
        vector_hits = self.repo.vector_search(vector, CANDIDATES)

        # RRF: 每路按名次加分 1/(k+rank)，两路都靠前的自然排最前
        scores: dict[str, float] = {}
        for hits in (literal_hits, vector_hits):
            for rank, row in enumerate(hits, start=1):
                name = row["name"]
                scores[name] = scores.get(name, 0.0) + 1.0 / (RRF_K + rank)

        ranked = sorted(scores.items(), key=lambda item: item[1], reverse=True)
        return [name for name, _ in ranked[: self.top_k]]
