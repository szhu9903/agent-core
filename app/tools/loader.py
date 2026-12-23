"""把数据库里的 executor 引用解析成可调用对象。

executor 存的是这么一段 JSON：

    {"kind": "local", "target": "app.tools.biz.order:get_order"}

`kind` 是执行器类型，`target` 是"在哪能找到它"。**数据库里不存代码**，
所以改实现不用改库，改库也不用改代码 —— 这就是"定义与执行分离"。

M2 只支持 kind=local。http / mcp 是 M6 的事，现在遇到就解析成 None，
由执行器回一句人话（"执行器尚未实现"），而不是启动即崩。
"""

from __future__ import annotations

import importlib
import logging
from collections.abc import Callable
from typing import Any, cast

from .registry import ToolSpec

logger = logging.getLogger(__name__)


def resolve(target: str) -> Callable[..., Any]:
    """`"包.模块:函数名"` → 函数对象。"""
    module_path, _, attr = target.partition(":")
    if not module_path or not attr:
        raise ValueError(f"executor.target 应为 '模块:函数'，实际是 {target!r}")
    module = importlib.import_module(module_path)
    return cast("Callable[..., Any]", getattr(module, attr))


def spec_from_row(row: dict[str, Any]) -> ToolSpec:
    """一行数据库记录 → 一个 ToolSpec。"""
    executor: dict[str, Any] = row.get("executor") or {}
    func: Callable[..., Any] | None = None

    if executor.get("kind") == "local":
        try:
            func = resolve(str(executor.get("target", "")))
        except Exception:  # noqa: BLE001 —— 解析失败不该让整个注册表加载失败
            logger.exception(
                "工具执行器解析失败 name=%s target=%s",
                row.get("name"),
                executor.get("target"),
            )

    return ToolSpec(
        name=row["name"],
        description=row.get("description") or "",
        parameters=row.get("input_schema") or {"type": "object", "properties": {}},
        func=func,
        version=int(row.get("version") or 1),
        risk_level=str(row.get("risk_level") or "low"),
    )
