# import 即注册：让 @tool 装饰过的函数进入全局注册表
from . import demo  # noqa: E402,F401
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
