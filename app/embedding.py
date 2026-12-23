"""文本向量化：把一句话变成定长浮点数组。

M3 用本地模型 `BAAI/bge-small-zh-v1.5`（512 维），由 sentence-transformers 加载，
进程内常驻。接口只有两个方法，以后换模型或换成独立 embedding 服务（HTTP），
召回代码不用改。
"""

from __future__ import annotations

import threading
from typing import Any, Protocol

# bge 中文系列做检索时，query 前要加这句指令；文档（工具描述）侧不加
QUERY_PREFIX = "为这个句子生成表示以用于检索相关文章："


class Embedder(Protocol):
    def embed_documents(self, texts: list[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


class LocalEmbedder:
    """进程内加载 sentence-transformers 模型。

    懒加载：构造时什么都不做，首次 embed 才加载模型 —— 这样不跑召回的脚本
    （如 db-seed）和测试不会白白花几秒去加载模型。
    """

    def __init__(self, model_name: str = "BAAI/bge-small-zh-v1.5") -> None:
        self.model_name = model_name
        self._model: Any = None
        self._lock = threading.Lock()

    def _get_model(self) -> Any:
        if self._model is None:
            with self._lock:
                if self._model is None:
                    from sentence_transformers import SentenceTransformer

                    self._model = SentenceTransformer(self.model_name)
        return self._model

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        vectors = self._get_model().encode(texts, normalize_embeddings=True)
        return [[float(x) for x in vec] for vec in vectors]

    def embed_query(self, text: str) -> list[float]:
        vectors = self._get_model().encode(
            [QUERY_PREFIX + text], normalize_embeddings=True
        )
        return [float(x) for x in vectors[0]]
