"""离线 FakeProvider —— 不联网就能跑通完整循环。

存在的意义：
1. 断网 / 没有 API Key 时，依然能验证 loop、工具、SSE 是不是通的；
2. 单元测试里当桩用，测试不依赖网络和钱；
3. 它故意模拟了「arguments 分片下发」这个真实坑，方便你观察累加逻辑。

行为规则（够用就好，别当产品）：
    - 用户说「天气」且本次还没有 tool 结果  → 发起 get_weather 调用
    - 本会话已有 tool 结果                 → 用结果拼一句回答
    - 其他                                → 回显
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

from ..cancel import Cancelled, CancelToken
from .base import Chunk, TextDelta, ToolCallDelta, TurnDone


class FakeProvider:
    def __init__(self, chunk_delay: float = 0.01) -> None:
        self.chunk_delay = chunk_delay

    async def stream(
        self,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel: CancelToken | None = None,
    ) -> AsyncIterator[Chunk]:
        last_user = ""
        last_user_idx = -1
        for idx in range(len(messages) - 1, -1, -1):
            if messages[idx].get("role") == "user":
                last_user = str(messages[idx].get("content") or "")
                last_user_idx = idx
                break

        # 只看**本轮**（最后一条 user 之后）的工具结果，
        # 否则上一轮的天气会污染这一轮的回答
        tool_msgs = [m for m in messages[last_user_idx + 1 :] if m.get("role") == "tool"]

        if "天气" in last_user and not tool_msgs and tools:
            city = next((c for c in ("北京", "上海", "深圳") if c in last_user), "北京")
            async for c in self._emit("我查一下。", cancel):
                yield c
            # 故意把参数拆成两片，复现真实 provider 的增量行为
            yield ToolCallDelta(index=0, id="call_fake_001", name="get_weather")
            for piece in ['{"city"', ': "' + city + '"}']:
                if cancel is not None and cancel.cancelled:
                    raise Cancelled(cancel.reason or "cancelled")
                await asyncio.sleep(self.chunk_delay)
                yield ToolCallDelta(index=0, arguments=piece)
            yield TurnDone(finish_reason="tool_calls")
            return

        if tool_msgs:
            text = f"查到了：{tool_msgs[-1].get('content', '')}"
        else:
            text = f"（离线模式）你说的是：{last_user}"

        async for c in self._emit(text, cancel):
            yield c
        yield TurnDone(finish_reason="stop")

    async def _emit(self, text: str, cancel: CancelToken | None) -> AsyncIterator[Chunk]:
        for ch in text:
            if cancel is not None and cancel.cancelled:
                raise Cancelled(cancel.reason or "cancelled")
            if self.chunk_delay:
                await asyncio.sleep(self.chunk_delay)
            yield TextDelta(ch)
