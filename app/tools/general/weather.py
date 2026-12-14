"""天气查询（同步工具）。"""

from __future__ import annotations

from ..registry import tool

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
