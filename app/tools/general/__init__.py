"""通用工具（与具体业务域无关）。

和 `biz/` 的区别只有一个：这些工具不依赖「订单 / 库存 / 报表 / 通知」这类业务概念，
任何 Agent 都可能用到，所以不塞进业务目录。

顺带保留了原来的同步 / 异步各一：`get_weather` 是纯查表（同步），`search_notes`
模拟 IO（异步），两条执行路径都有覆盖。
"""

from . import notes, weather  # noqa: F401

__all__ = ["notes", "weather"]
