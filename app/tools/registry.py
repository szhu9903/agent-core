"""工具注册表：函数签名 → JSON Schema。

价值所在：你写普通 Python 函数，schema 自动生成，不用手写那份又臭又长的
{"type": "function", "function": {...}}。旧项目里这块是靠 register.py 手写描述，
工具一多就极难维护。
"""

from __future__ import annotations

import contextlib
import inspect
import re
import typing
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any, TypeVar

F = TypeVar("F", bound=Callable[..., Any])

_PY_TO_JSON: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}

_PARAM_RE = re.compile(r":param\s+(\w+)\s*:\s*(.+)")


@dataclass(slots=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]
    # 从数据库加载的工具，执行代码可能解析不到（http / mcp 执行器还没实现）
    func: Callable[..., Any] | None
    version: int = 1
    # low = 直接执行；high = 执行前必须经过同会话确认
    risk_level: str = "low"

    def to_schema(self) -> dict[str, Any]:
        """转成 OpenAI tools 数组里的一个元素。"""
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _first_line(doc: str | None) -> str:
    if not doc:
        return ""
    for line in doc.strip().splitlines():
        line = line.strip()
        if line:
            return line
    return ""


def _param_docs(doc: str | None) -> dict[str, str]:
    if not doc:
        return {}
    return {m.group(1): m.group(2).strip() for m in _PARAM_RE.finditer(doc)}


def build_spec(
    func: Callable[..., Any],
    name: str | None = None,
    description: str | None = None,
    risk_level: str = "low",
) -> ToolSpec:
    sig = inspect.signature(func)
    try:
        hints = typing.get_type_hints(func)
    except Exception:  # 前向引用之类的边角情况，退回原始注解
        hints = {}

    docs = _param_docs(func.__doc__)
    props: dict[str, Any] = {}
    required: list[str] = []

    for pname, param in sig.parameters.items():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if pname in ("self", "cls"):
            continue

        ann = hints.get(pname, param.annotation)
        origin = typing.get_origin(ann)
        if origin in (list,):
            schema: dict[str, Any] = {"type": "array"}
        elif origin in (dict,):
            schema = {"type": "object"}
        else:
            schema = {"type": _PY_TO_JSON.get(ann, "string")}

        schema["description"] = docs.get(pname, "")
        if param.default is inspect.Parameter.empty:
            required.append(pname)
        else:
            # 默认值只是给模型的提示，序列化不了就不带，不影响调用
            with contextlib.suppress(TypeError, ValueError):
                schema["default"] = param.default
        props[pname] = schema

    return ToolSpec(
        name=name or func.__name__,
        description=description or _first_line(func.__doc__),
        parameters={
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
        func=func,
        risk_level=risk_level,
    )


class ToolRegistry:
    def __init__(self) -> None:
        self._specs: dict[str, ToolSpec] = {}

    def add(
        self,
        func: Callable[..., Any],
        name: str | None = None,
        description: str | None = None,
        risk_level: str = "low",
    ) -> ToolSpec:
        spec = build_spec(func, name, description, risk_level=risk_level)
        self._specs[spec.name] = spec
        return spec

    def register(self, spec: ToolSpec) -> None:
        self._specs[spec.name] = spec

    def load(self, specs: Iterable[ToolSpec]) -> None:
        """整表替换。

        注意是**原地替换内容**，不是换一个 ToolRegistry 对象：ToolGateway 构造时
        就拿着这个注册表的引用，换对象它还是指向旧的。服务端热重载靠这一点生效。
        """
        self._specs = {s.name: s for s in specs}

    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    def get(self, name: str) -> ToolSpec | None:
        return self._specs.get(name)

    def names(self) -> list[str]:
        return list(self._specs)

    def schemas(self) -> list[dict[str, Any]]:
        return [s.to_schema() for s in self._specs.values()]

    def __contains__(self, name: object) -> bool:
        return name in self._specs

    def __len__(self) -> int:
        return len(self._specs)


# 全局默认注册表：@tool 装饰器直接注册进来，main 里 import 一下即可
_default = ToolRegistry()


def tool(
    name: str | None = None,
    description: str | None = None,
    risk_level: str = "low",
) -> Callable[[F], F]:
    """用法：

    @tool()
    def get_weather(city: str) -> str:
        \"\"\"查询城市天气。

        :param city: 城市名，如 北京
        \"\"\"
        return "晴 26度"
    """

    def deco(func: F) -> F:
        _default.add(func, name=name, description=description, risk_level=risk_level)
        return func

    return deco


def default_registry() -> ToolRegistry:
    return _default
