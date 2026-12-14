"""订单类工具：查单条、按状态列表。

数据是写死的假数据 —— M2 要验证的是「工具定义来自数据库」，不是接真实 ERP。
"""

from __future__ import annotations

from ..registry import tool

_ORDERS: dict[str, dict[str, object]] = {
    "SO20261207001": {
        "customer": "北京华创",
        "amount": 12800.0,
        "status": "paid",
        "created": "2026-12-07",
    },
    "SO20261207002": {
        "customer": "上海远东",
        "amount": 4600.0,
        "status": "pending",
        "created": "2026-12-07",
    },
    "SO20261208001": {
        "customer": "深圳启明",
        "amount": 23500.0,
        "status": "paid",
        "created": "2026-12-08",
    },
}


@tool()
def get_order(order_id: str) -> str:
    """按订单号查询订单详情。

    :param order_id: 订单号，例如 SO20261207001
    """
    order = _ORDERS.get(order_id)
    if order is None:
        return f"没有找到订单 {order_id}"
    return (
        f"订单 {order_id}：客户 {order['customer']}，金额 {order['amount']} 元，"
        f"状态 {order['status']}，创建于 {order['created']}"
    )


@tool()
def list_orders(status: str = "all", limit: int = 5) -> str:
    """按状态列出订单，最多返回 limit 条。

    :param status: 订单状态，paid / pending / all
    :param limit: 最多返回几条
    """
    picked = [(k, v) for k, v in _ORDERS.items() if status in ("all", v["status"])][
        :limit
    ]
    if not picked:
        return f"没有状态为 {status} 的订单"
    return "\n".join(
        f"{k} {v['customer']} {v['amount']} 元 {v['status']}" for k, v in picked
    )
