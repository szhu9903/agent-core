"""工具层测试：schema 生成 + 异常归一。"""

from __future__ import annotations

import pytest

from agent_core.cancel import CancelToken
from agent_core.tools.executor import ToolExecutor
from agent_core.tools.registry import ToolRegistry, build_spec


def _registry() -> ToolRegistry:
    registry = ToolRegistry()

    def add(a: int, b: int = 1) -> int:
        """两数相加。

        :param a: 第一个数
        :param b: 第二个数
        """
        return a + b

    def boom() -> str:
        """总是抛异常。"""
        raise RuntimeError("数据库连不上")

    async def slow() -> str:
        """故意超时。"""
        import asyncio

        await asyncio.sleep(5)
        return "done"

    registry.register(build_spec(add))
    registry.register(build_spec(boom))
    registry.register(build_spec(slow))
    return registry


def test_schema_shape():
    schema = _registry().schemas()[0]
    fn = schema["function"]
    assert fn["name"] == "add"
    assert fn["description"] == "两数相加。"
    assert fn["parameters"]["properties"]["a"] == {
        "type": "integer",
        "description": "第一个数",
    }
    assert fn["parameters"]["required"] == ["a"]  # 有默认值的不算必填


async def test_success_and_type_coercion():
    ex = ToolExecutor(_registry())
    r = await ex.run("add", '{"a": 2, "b": 3}', "c1")
    assert r.ok and r.content == "5"


async def test_bad_json_is_fed_back():
    ex = ToolExecutor(_registry())
    r = await ex.run("add", '{"a": ', "c1")
    assert not r.ok and r.error == "bad_arguments"
    assert "JSON" in r.content


async def test_unknown_tool_lists_available():
    ex = ToolExecutor(_registry())
    r = await ex.run("nope", "{}", "c1")
    assert not r.ok and r.error == "unknown_tool"
    assert "add" in r.content


async def test_exception_is_normalized():
    ex = ToolExecutor(_registry())
    r = await ex.run("boom", "{}", "c1")
    assert not r.ok and r.error == "exception"
    assert "数据库连不上" in r.content


async def test_timeout_is_normalized():
    ex = ToolExecutor(_registry(), timeout=0.05)
    r = await ex.run("slow", "{}", "c1")
    assert not r.ok and r.error == "timeout"


async def test_output_truncated():
    registry = ToolRegistry()
    registry.register(build_spec(lambda: "x" * 5000))
    ex = ToolExecutor(registry, max_chars=100)
    r = await ex.run("<lambda>", "{}", "c1")
    assert r.ok and len(r.content) < 200 and "已截断" in r.content


async def test_cancel_before_execution_raises():
    from agent_core.cancel import Cancelled

    ex = ToolExecutor(_registry())
    token = CancelToken()
    token.cancel()
    with pytest.raises(Cancelled):
        await ex.run("add", '{"a":1}', "c1", cancel=token)
