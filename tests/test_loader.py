"""executor 引用的解析 —— 不需要数据库，纯函数级测试。"""

from __future__ import annotations

from app.tools.loader import resolve, spec_from_row


def _row(**over: object) -> dict[str, object]:
    row: dict[str, object] = {
        "name": "get_order",
        "description": "查订单",
        "version": 3,
        "input_schema": {"type": "object", "properties": {}},
        "executor": {"kind": "local", "target": "app.tools.biz.order:get_order"},
    }
    row.update(over)
    return row


def test_resolve_returns_real_function() -> None:
    func = resolve("app.tools.biz.order:get_order")
    assert callable(func)
    assert func.__name__ == "get_order"


def test_local_executor_resolves_to_function() -> None:
    spec = spec_from_row(_row())
    assert spec.func is not None
    assert spec.version == 3
    assert "SO20261207001" in spec.func("SO20261207001")


def test_http_executor_stays_unimplemented() -> None:
    """http / mcp 执行器是 M6 的事，现在不该崩，只该解析成 None。"""
    spec = spec_from_row(_row(executor={"kind": "http", "target": "http://x"}))
    assert spec.func is None


def test_bad_target_does_not_break_loading() -> None:
    """一个工具的执行器写错，不能连累整个注册表加载失败。"""
    spec = spec_from_row(_row(executor={"kind": "local", "target": "no.such.module:x"}))
    assert spec.func is None
    assert spec.name == "get_order"
