"""笔记检索（异步工具）。"""

from __future__ import annotations

import asyncio

from ..registry import tool


@tool()
async def search_notes(keyword: str, limit: int = 3) -> str:
    """在本地笔记里按关键词检索（异步工具的示例）。

    :param keyword: 关键词
    :param limit: 最多返回几条
    """
    await asyncio.sleep(0.05)  # 模拟 IO
    fake = [f"{keyword} 相关的第 {i} 条笔记" for i in range(1, limit + 1)]
    return "\n".join(fake)
