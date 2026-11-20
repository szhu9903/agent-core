"""配置集中一处：全部来自环境变量 / .env。

以后要加 Redis、加多租户，也只在这里加字段，不要在业务代码里 os.getenv 满天飞。
"""

from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

from .loop import AgentLoop
from .providers.base import LLMProvider
from .providers.fake import FakeProvider
from .providers.openai_compat import OpenAICompatProvider
from .tools.registry import ToolRegistry, default_registry


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # 模型
    openai_api_key: str = ""
    openai_base_url: str | None = None
    agent_model: str = "gpt-4o-mini"

    # 内核
    agent_max_steps: int = 5
    agent_tool_timeout: float = 20.0
    agent_tool_max_chars: int = 4000
    agent_history_limit: int = 12

    # 离线模式
    agent_fake: bool = False


def build_provider(settings: Settings) -> LLMProvider:
    if settings.agent_fake:
        return FakeProvider()
    if not settings.openai_api_key:
        raise RuntimeError(
            "缺少 OPENAI_API_KEY。想先跑通流程请用离线模式：AGENT_FAKE=1 "
            "或 uv run python -m agent_core.cli --fake"
        )
    return OpenAICompatProvider(
        model=settings.agent_model,
        api_key=settings.openai_api_key,
        base_url=settings.openai_base_url,
    )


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
