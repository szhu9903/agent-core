# import 即注册：让 @tool 装饰过的函数进入全局注册表
# biz = 业务工具（订单 / 库存 / 报表 / 通知），general = 通用工具（天气 / 笔记）
from . import biz, general  # noqa: E402,F401
from .executor import ToolExecutor, ToolResult
from .registry import ToolRegistry, ToolSpec, build_spec, default_registry, tool

__all__ = [
    "ToolExecutor",
    "ToolRegistry",
    "ToolResult",
    "ToolSpec",
    "build_spec",
    "default_registry",
    "tool",
]
