"""库存类工具：查库存、出入库、预占、调拨、盘点。

`adjust_stock` / `stock_out` 是写操作 —— 等到 M4 加风险等级和审批，它们就是第一批
该被拦下来的。现在先老实执行，把"写操作"这件事记在心里。
"""

from __future__ import annotations

from typing import Any

from ..registry import tool

_STOCK: dict[str, dict[str, Any]] = {
    "SKU-1001": {
        "name": "无线键盘",
        "qty": 120,
        "category": "外设",
        "price": 199.0,
        "warehouse": "华东仓",
        "reserved": 0,
    },
    "SKU-1002": {
        "name": "机械键盘",
        "qty": 8,
        "category": "外设",
        "price": 460.0,
        "warehouse": "华东仓",
        "reserved": 0,
    },
    "SKU-1003": {
        "name": "显示器支架",
        "qty": 45,
        "category": "配件",
        "price": 89.0,
        "warehouse": "华南仓",
        "reserved": 0,
    },
}


def _find(sku: str) -> dict[str, Any] | None:
    return _STOCK.get(sku)


@tool()
def check_stock(sku: str) -> str:
    """查询某个 SKU 的当前库存。

    :param sku: 商品编码，例如 SKU-1001
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    return f"{sku} {item['name']} 当前库存 {item['qty']}"


@tool(risk_level="high")
def adjust_stock(sku: str, delta: int) -> str:
    """调整库存数量，正数入库、负数出库。

    :param sku: 商品编码，例如 SKU-1002
    :param delta: 变动数量，正数入库、负数出库
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    new_qty = int(item["qty"]) + delta
    if new_qty < 0:
        return f"调整失败：{sku} 当前只有 {item['qty']}，不足以扣减 {abs(delta)}"
    item["qty"] = new_qty
    return f"{sku} {item['name']} 库存已调整为 {new_qty}"


@tool()
def list_low_stock(threshold: int = 10) -> str:
    """列出库存低于安全阈值的商品。

    :param threshold: 安全库存阈值，默认 10
    """
    low = [
        f"{sku} {item['name']} 仅剩 {item['qty']}"
        for sku, item in _STOCK.items()
        if int(item["qty"]) < threshold
    ]
    if not low:
        return f"没有库存低于 {threshold} 的商品"
    return "\n".join(low)


@tool(risk_level="high")
def stock_in(sku: str, qty: int) -> str:
    """商品入库，增加库存。

    :param sku: 商品编码
    :param qty: 入库数量，必须为正数
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    if qty <= 0:
        return "入库数量必须大于 0"
    item["qty"] = int(item["qty"]) + qty
    return f"{sku} {item['name']} 入库 {qty}，当前库存 {item['qty']}"


@tool(risk_level="high")
def stock_out(sku: str, qty: int) -> str:
    """商品出库，减少库存。

    :param sku: 商品编码
    :param qty: 出库数量，必须为正数
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    if qty <= 0:
        return "出库数量必须大于 0"
    if int(item["qty"]) < qty:
        return f"出库失败：{sku} 库存只有 {item['qty']}，不足 {qty}"
    item["qty"] = int(item["qty"]) - qty
    return f"{sku} {item['name']} 出库 {qty}，当前库存 {item['qty']}"


@tool()
def reserve_stock(sku: str, qty: int) -> str:
    """为待发货订单预占库存。

    :param sku: 商品编码
    :param qty: 预占数量
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    available = int(item["qty"]) - int(item["reserved"])
    if available < qty:
        return f"预占失败：{sku} 可售库存只有 {available}"
    item["reserved"] = int(item["reserved"]) + qty
    return f"{sku} 已预占 {qty}，当前预占总量 {item['reserved']}"


@tool()
def release_reservation(sku: str, qty: int) -> str:
    """释放之前预占的库存。

    :param sku: 商品编码
    :param qty: 释放数量
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    if int(item["reserved"]) < qty:
        return f"释放失败：{sku} 当前只预占了 {item['reserved']}"
    item["reserved"] = int(item["reserved"]) - qty
    return f"{sku} 已释放预占 {qty}，当前预占总量 {item['reserved']}"


@tool()
def get_stock_by_warehouse(sku: str, warehouse: str) -> str:
    """查询某个仓库中某 SKU 的库存。

    :param sku: 商品编码
    :param warehouse: 仓库名称，例如 华东仓 / 华南仓
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    if item["warehouse"] != warehouse:
        return f"{sku} 不在 {warehouse}，其所在仓库为 {item['warehouse']}"
    return f"{warehouse} 的 {sku} {item['name']} 库存 {item['qty']}"


@tool(risk_level="high")
def transfer_stock(sku: str, from_warehouse: str, to_warehouse: str, qty: int) -> str:
    """在两个仓库之间调拨库存。

    :param sku: 商品编码
    :param from_warehouse: 调出仓库
    :param to_warehouse: 调入仓库
    :param qty: 调拨数量
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    if item["warehouse"] != from_warehouse:
        return f"{from_warehouse} 没有 {sku} 的库存（当前在 {item['warehouse']}）"
    if int(item["qty"]) < qty:
        return f"调拨失败：{sku} 库存不足 {qty}"
    item["qty"] = int(item["qty"]) - qty
    item["warehouse"] = to_warehouse
    return f"{sku} 已从 {from_warehouse} 调拨 {qty} 到 {to_warehouse}"


@tool()
def list_skus(category: str = "all") -> str:
    """列出商品，可按分类过滤。

    :param category: 分类，例如 外设 / 配件 / all
    """
    hits = [
        (sku, item)
        for sku, item in _STOCK.items()
        if category in ("all", item["category"])
    ]
    if not hits:
        return f"没有分类为 {category} 的商品"
    return "\n".join(
        f"{sku} {item['name']} 分类 {item['category']} 售价 {item['price']} 元"
        for sku, item in hits
    )


@tool()
def get_sku_detail(sku: str) -> str:
    """查看商品详情：名称、分类、售价、所在仓库。

    :param sku: 商品编码
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    return (
        f"{sku}：名称 {item['name']}，分类 {item['category']}，"
        f"售价 {item['price']} 元，仓库 {item['warehouse']}"
    )


@tool()
def create_sku(name: str, category: str, price: float) -> str:
    """新建一个商品档案。

    :param name: 商品名称
    :param category: 商品分类
    :param price: 售价（元）
    """
    sku = f"SKU-{1001 + len(_STOCK)}"
    _STOCK[sku] = {
        "name": name,
        "qty": 0,
        "category": category,
        "price": float(price),
        "warehouse": "华东仓",
        "reserved": 0,
    }
    return f"已创建商品 {sku}：{name}，分类 {category}，售价 {price} 元"


@tool(risk_level="high")
def stock_take(sku: str, actual_qty: int) -> str:
    """盘点：按实际清点数量修正库存。

    :param sku: 商品编码
    :param actual_qty: 实际清点到的数量
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    diff = actual_qty - int(item["qty"])
    item["qty"] = actual_qty
    sign = "+" if diff >= 0 else ""
    return f"{sku} 盘点完成，库存 {item['qty']}（差异 {sign}{diff}）"


@tool()
def get_stock_valuation() -> str:
    """统计全部库存的总价值（数量 × 售价）。"""
    total = sum(float(item["qty"]) * float(item["price"]) for item in _STOCK.values())
    return f"库存总价值 {total:.2f} 元，共 {len(_STOCK)} 个 SKU"


@tool()
def check_stock_availability(sku: str, qty: int) -> str:
    """检查某 SKU 是否有足够库存可供销售（扣除已预占）。

    :param sku: 商品编码
    :param qty: 需要的数量
    """
    item = _find(sku)
    if item is None:
        return f"没有找到 SKU {sku}"
    available = int(item["qty"]) - int(item["reserved"])
    if available >= qty:
        return f"{sku} 有足够库存：可售 {available}，需要 {qty}"
    return f"{sku} 库存不足：可售 {available}，需要 {qty}"
