"""Provider 抽象层。

职责只有一个：**把 messages + tools 变成一条事件流**。
它不做循环、不存状态、不碰 HTTP —— 循环在 loop.py，状态在 session.py。

这么切的理由：换模型厂商时只改这一个文件，loop.py 一行都不动。
（旧项目里 12 个 LLM provider 就是这个思路，只是外面套了太厚的 Connection。）
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Protocol

from ..cancel import CancelToken


@dataclass(slots=True)
class TextDelta:
    """一段增量文本。已经可以直接推给前端 / TTS。"""

    text: str


@dataclass(slots=True)
class ToolCallDelta:
    """工具调用的一个分片。

    OpenAI 协议里：
      - id / name 只在第一个分片出现（后续是 None）
      - arguments 每个分片都是**片段**，必须累加
    这个不对称是所有 provider 适配的通用坑，见 docs/05-三个深水区.md。
    """

    index: int
    id: str | None = None
    name: str | None = None
    arguments: str | None = None


@dataclass(slots=True)
class TurnDone:
    """一轮生成结束。finish_reason: stop / tool_calls / length / content_filter"""

    finish_reason: str | None = None
    prompt_tokens: int = 0
    completion_tokens: int = 0


Chunk = TextDelta | ToolCallDelta | TurnDone


class LLMProvider(Protocol):
    def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        """异步生成器。实现方必须：
        1. 每个分片立刻 yield（不要攒完再给，否则流式没意义）
        2. 感知 cancel，被取消时抛 Cancelled
        """
        ...
