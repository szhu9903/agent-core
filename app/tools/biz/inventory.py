"""库存类工具：查库存、调库存。

`adjust_stock` 是写操作 —— 等到 M4 加风险等级和审批，它就是第一个该被拦下来的。
现在先老实执行，把"写操作"这件事记在心里。
"""

from __future__ import annotations

from ..registry import tool

_STOCK: dict[str, dict[str, object]] = {
    "SKU-1001": {"name": "无线键盘", "qty": 120},
    "SKU-1002": {"name": "机械键盘", "qty": 8},
    "SKU-1003": {"name": "显示器支架", "qty": 45},
}


@tool()
def check_stock(sku: str) -> str:
    """查询某个 SKU 的当前库存。

    :param sku: 商品编码，例如 SKU-1001
    """
    item = _STOCK.get(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    return f"{sku} {item['name']} 当前库存 {item['qty']}"


@tool()
def adjust_stock(sku: str, delta: int) -> str:
    """调整库存数量，正数入库、负数出库。

    :param sku: 商品编码，例如 SKU-1002
    :param delta: 变动数量，正数入库、负数出库
    """
    item = _STOCK.get(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    new_qty = int(item["qty"]) + delta  # type: ignore[call-overload]
    if new_qty < 0:
        return f"调整失败：{sku} 当前只有 {item['qty']}，不足以扣减 {abs(delta)}"
    item["qty"] = new_qty
    return f"{sku} {item['name']} 库存已调整为 {new_qty}"
