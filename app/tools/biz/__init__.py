"""业务工具（模拟数据）。

按类别分文件，不按"一个工具一个文件" —— 这一类工具的生命周期、数据来源都一样，
拆太碎只会让"我要找哪个工具"变难。

import 即注册：`@tool` 装饰器把函数塞进全局注册表，`make db-seed` 扫一遍把它
们写进数据库。之后新增工具走 API，不用再动这里。
"""

from . import inventory, notify, order, report  # noqa: F401

__all__ = ["inventory", "notify", "order", "report"]
