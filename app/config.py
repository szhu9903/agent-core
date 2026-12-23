"""配置集中一处：全部来自环境变量 / .env。

以后要加 Redis、加多租户，也只在这里加字段，不要在业务代码里 os.getenv 满天飞。
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

from .confirm import Confirmer
from .db import build_engine
from .db.repository import ToolRepository
from .embedding import Embedder, LocalEmbedder
from .loop import AgentLoop
from .providers.base import LLMProvider
from .providers.openai_compat import OpenAICompatProvider
from .store import MemoryStore, SessionStore, SQLiteStore
from .tools.gateway import ToolGateway
from .tools.loader import spec_from_row
from .tools.registry import ToolRegistry
from .tools.retrieval import ToolRetriever


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 模型
    openai_api_key: str = ""
    openai_base_url: str | None = None
    agent_model: str = "gpt-4o-mini"
    # 流式要 token 用量。少数网关不认 stream_options，那就设成 false
    agent_stream_usage: bool = True

    # 内核
    agent_max_steps: int = 5
    agent_tool_timeout: float = 20.0
    agent_tool_max_chars: int = 4000
    agent_history_limit: int = 12
    # 同会话高风险确认最长等多久（秒），超时按拒绝处理
    agent_confirm_timeout: float = 120.0

    # 状态与观测
    agent_store: str = "sqlite"  # sqlite | memory
    agent_db_path: str = "data/agent.db"
    agent_trace_path: str = "logs/trace.jsonl"

    # 数据库 postgresql+psycopg://user:pass@host:5432/dbname
    agent_database_url: str = ""

    # 工具召回（M3）：本地 embedding 模型 + 每轮发给模型的候选工具数
    agent_embed_model: str = "BAAI/bge-small-zh-v1.5"
    agent_recall_top_k: int = 8


def build_provider(settings: Settings) -> LLMProvider:
    if not settings.openai_api_key:
        raise RuntimeError(
            "缺少 OPENAI_API_KEY：cp .env.example .env，填好 Key / BASE_URL / 模型名再启动。"
        )
    return OpenAICompatProvider(
        model=settings.agent_model,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
        include_usage=settings.agent_stream_usage,
    )


def build_store(settings: Settings | None = None) -> SessionStore:
    settings = settings or Settings()
    if settings.agent_store.lower() == "memory":
        return MemoryStore()
    return SQLiteStore(settings.agent_db_path)


def build_repo(settings: Settings | None = None) -> ToolRepository:
    settings = settings or Settings()
    if not settings.agent_database_url:
        raise RuntimeError(
            "缺少 AGENT_DATABASE_URL：在 .env 里填上"
            " postgresql+psycopg://user:pass@host:5432/dbname。"
        )
    return ToolRepository(build_engine(settings.agent_database_url))


def build_registry(
    settings: Settings | None = None,
    repo: ToolRepository | None = None,
) -> ToolRegistry:
    """从数据库装载工具。启用中的工具，各取最新版本。

    数据库连不上时直接抛错
    """
    repo = repo or build_repo(settings)
    try:
        rows = repo.enabled_specs()
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(
            f"读不到工具表：{exc}。确认 PG 已启动、表已建好"
            "（psql -f app/db/schema.sql）。"
        ) from exc

    registry = ToolRegistry()
    registry.load([spec_from_row(row) for row in rows])
    return registry


def build_embedder(settings: Settings | None = None) -> Embedder:
    settings = settings or Settings()
    return LocalEmbedder(settings.agent_embed_model)


def build_retriever(
    settings: Settings | None = None,
    repo: ToolRepository | None = None,
    registry: ToolRegistry | None = None,
) -> ToolRetriever:
    settings = settings or Settings()
    repo = repo or build_repo(settings)
    registry = registry or build_registry(settings, repo)
    return ToolRetriever(
        repo=repo,
        embedder=build_embedder(settings),
        registry=registry,
        top_k=settings.agent_recall_top_k,
    )


def build_gateway(
    settings: Settings | None = None,
    registry: ToolRegistry | None = None,
    repo: ToolRepository | None = None,
) -> ToolGateway:
    settings = settings or Settings()
    repo = repo or build_repo(settings)
    registry = registry or build_registry(settings, repo)
    return ToolGateway(
        registry,
        repo=repo,
        timeout=settings.agent_tool_timeout,
        max_chars=settings.agent_tool_max_chars,
    )


def build_loop(
    settings: Settings | None = None,
    registry: ToolRegistry | None = None,
    provider: LLMProvider | None = None,
    repo: ToolRepository | None = None,
    confirmer: Confirmer | None = None,
) -> AgentLoop:
    settings = settings or Settings()
    repo = repo or build_repo(settings)
    registry = registry or build_registry(settings, repo)
    return AgentLoop(
        provider=provider or build_provider(settings),
        registry=registry,
        max_steps=settings.agent_max_steps,
        tool_timeout=settings.agent_tool_timeout,
        tool_max_chars=settings.agent_tool_max_chars,
        history_limit=settings.agent_history_limit,
        retriever=build_retriever(settings, repo=repo, registry=registry),
        gateway=build_gateway(settings, registry=registry, repo=repo),
        confirmer=confirmer,
    )
