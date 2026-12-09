"""OpenAI 兼容 provider —— 一个实现覆盖绝大多数厂商。

DeepSeek / 阿里百炼 / 智谱 / 月之暗面 / vLLM / Ollama / 豆包(兼容模式) 都能走这里，
只需要换 OPENAI_BASE_URL + AGENT_MODEL。
"""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Any

from ..cancel import Cancelled, CancelToken
from .base import Chunk, TextDelta, ToolCallDelta, TurnDone

logger = logging.getLogger(__name__)


class OpenAICompatProvider:
    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float = 0.7,
        request_timeout: float = 60.0,
        include_usage: bool = True,
    ) -> None:
        from openai import AsyncOpenAI  # 延迟导入：离线模式下不需要它

        self.model = model or "gpt-4o-mini"
        self.temperature = temperature
        # 流式默认不返回 token 用量，要显式要。极少数网关不认这个字段，可以关掉。
        self.include_usage = include_usage
        self.client = AsyncOpenAI(
            api_key=api_key,
            base_url=base_url,
            timeout=request_timeout,
        )

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": self.temperature,
            "stream": True,
        }
        if self.include_usage:
            kwargs["stream_options"] = {"include_usage": True}
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        stream = await self.client.chat.completions.create(**kwargs)
        try:
            async for chunk in stream:
                if cancel is not None and cancel.cancelled:
                    raise Cancelled(cancel.reason or "cancelled")

                # usage 的位置两种形态都有：
                #   OpenAI 官方 —— finish 之后单独一个 choices 为空的 chunk
                #   DeepSeek 等 —— 直接挂在最后一个带 choices 的 chunk 上
                # 所以先无条件读一次，再看正文
                usage = getattr(chunk, "usage", None)
                if usage:
                    yield TurnDone(
                        prompt_tokens=usage.prompt_tokens,
                        completion_tokens=usage.completion_tokens,
                    )

                if not chunk.choices:
                    continue

                choice = chunk.choices[0]
                delta = choice.delta

                if delta.content:
                    yield TextDelta(delta.content)

                for tc in delta.tool_calls or []:
                    fn = tc.function
                    yield ToolCallDelta(
                        index=tc.index,
                        id=tc.id,
                        name=fn.name if fn else None,
                        arguments=fn.arguments if fn else None,
                    )

                if choice.finish_reason:
                    yield TurnDone(finish_reason=choice.finish_reason)
        finally:
            # 取消 / 异常时把 HTTP 连接放掉，别让底层一直挂着
            await stream.close()
