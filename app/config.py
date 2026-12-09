"""配置集中一处：全部来自环境变量 / .env。

以后要加 Redis、加多租户，也只在这里加字段，不要在业务代码里 os.getenv 满天飞。
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

from .loop import AgentLoop
from .providers.base import LLMProvider
from .providers.openai_compat import OpenAICompatProvider
from .store import MemoryStore, SessionStore, SQLiteStore
from .tools.registry import ToolRegistry, default_registry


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

    # 状态与观测
    agent_store: str = "sqlite"  # sqlite | memory
    agent_db_path: str = "data/agent.db"
    agent_trace_path: str = "logs/trace.jsonl"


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


def build_loop(
    settings: Settings | None = None,
    registry: ToolRegistry | None = None,
    provider: LLMProvider | None = None,
) -> AgentLoop:
    settings = settings or Settings()
    return AgentLoop(
        provider=provider or build_provider(settings),
        registry=registry or default_registry(),
        max_steps=settings.agent_max_steps,
        tool_timeout=settings.agent_tool_timeout,
        tool_max_chars=settings.agent_tool_max_chars,
        history_limit=settings.agent_history_limit,
    )
