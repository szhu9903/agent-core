"""示例工具。留两个就够：一个纯计算、一个模拟 IO，覆盖同步/异步两种写法。"""

from __future__ import annotations

import asyncio

from .registry import tool

_WEATHER = {
    "北京": "晴，26℃，西北风 2 级",
    "上海": "多云，29℃，东南风 3 级",
    "深圳": "雷阵雨，31℃，南风 2 级",
}


@tool()
def get_weather(city: str) -> str:
    """查询指定城市的实时天气。

    :param city: 城市名，例如 北京 / 上海 / 深圳
    """
    return _WEATHER.get(city, f"暂无 {city} 的天气数据")


@tool()
async def search_notes(keyword: str, limit: int = 3) -> str:
    """在本地笔记里按关键词检索（异步工具的示例）。

    :param keyword: 关键词
    :param limit: 最多返回几条
    """
    await asyncio.sleep(0.05)  # 模拟 IO
    fake = [f"{keyword} 相关的第 {i} 条笔记" for i in range(1, limit + 1)]
    return "\n".join(fake)
