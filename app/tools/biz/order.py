"""订单类工具：查单、改单、退款、导出。

数据是写死的假数据 —— M2 要验证的是「工具定义来自数据库」，不是接真实 ERP。
"""

from __future__ import annotations

from datetime import date
from typing import Any

from ..registry import tool

_STATUSES = ("pending", "paid", "shipped", "cancelled", "refunded")

_ORDERS: dict[str, dict[str, Any]] = {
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
    "SO20261210001": {
        "customer": "北京华创",
        "amount": 8800.0,
        "status": "shipped",
        "created": "2026-12-10",
    },
    "SO20261211001": {
        "customer": "杭州云栖",
        "amount": 5600.0,
        "status": "pending",
        "created": "2026-12-11",
    },
    "SO20261212001": {
        "customer": "深圳启明",
        "amount": 17800.0,
        "status": "cancelled",
        "created": "2026-12-12",
    },
}

_ITEMS: dict[str, list[tuple[str, int, float]]] = {
    "SO20261207001": [("SKU-1001", 40, 199.0), ("SKU-1003", 10, 89.0)],
    "SO20261207002": [("SKU-1002", 10, 460.0)],
    "SO20261208001": [("SKU-1003", 150, 156.67)],
}

_TIMELINE: dict[str, list[str]] = {
    "SO20261207001": ["2026-12-07 10:12 创建", "2026-12-07 10:15 支付成功"],
    "SO20261207002": ["2026-12-07 11:03 创建"],
}

_NOTES: dict[str, list[str]] = {}


def _find(order_id: str) -> dict[str, Any] | None:
    return _ORDERS.get(order_id)


@tool()
def get_order(order_id: str) -> str:
    """按订单号查询订单详情。

    :param order_id: 订单号，例如 SO20261207001
    """
    order = _find(order_id)
    if order is None:
        return f"没有找到订单 {order_id}"
    return (
        f"订单 {order_id}：客户 {order['customer']}，金额 {order['amount']} 元，"
        f"状态 {order['status']}，创建于 {order['created']}"
    )


@tool()
def list_orders(status: str = "all", limit: int = 5) -> str:
    """按状态列出订单，最多返回 limit 条。

    :param status: 订单状态，paid / pending / shipped / cancelled / refunded / all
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


@tool()
def create_order(customer: str, amount: float) -> str:
    """为客户新建一个订单，初始状态为 pending。

    :param customer: 客户名称，例如 北京华创
    :param amount: 订单金额（元）
    """
    order_id = f"SO{date.today().strftime('%Y%m%d')}{len(_ORDERS) + 1:03d}"
    _ORDERS[order_id] = {
        "customer": customer,
        "amount": float(amount),
        "status": "pending",
        "created": date.today().isoformat(),
    }
    _TIMELINE[order_id] = [f"{date.today().isoformat()} 创建"]
    return f"已创建订单 {order_id}：客户 {customer}，金额 {amount} 元"


@tool(risk_level="high")
def cancel_order(order_id: str, reason: str = "") -> str:
    """取消一个未发货的订单。

    :param order_id: 订单号
    :param reason: 取消原因
    """
    order = _find(order_id)
    if order is None:
        return f"没有找到订单 {order_id}"
    if order["status"] in ("shipped", "cancelled", "refunded"):
        return f"订单 {order_id} 当前状态为 {order['status']}，不能取消"
    order["status"] = "cancelled"
    _TIMELINE.setdefault(order_id, []).append(
        f"{date.today().isoformat()} 取消：{reason or '未填写原因'}"
    )
    return f"订单 {order_id} 已取消"


@tool(risk_level="high")
def refund_order(order_id: str, amount: float) -> str:
    """对已支付订单发起退款，amount 为空时默认全额退款。

    :param order_id: 订单号
    :param amount: 退款金额（元）
    """
    order = _find(order_id)
    if order is None:
        return f"没有找到订单 {order_id}"
    if order["status"] != "paid":
        return f"订单 {order_id} 状态为 {order['status']}，不支持退款"
    total = float(order["amount"])
    if amount <= 0 or amount > total:
        return f"退款金额无效：订单金额 {total} 元，申请退款 {amount} 元"
    if amount >= total:
        order["status"] = "refunded"
    _TIMELINE.setdefault(order_id, []).append(
        f"{date.today().isoformat()} 退款 {amount} 元"
    )
    return f"订单 {order_id} 已退款 {amount} 元"


@tool(risk_level="high")
def update_order_status(order_id: str, status: str) -> str:
    """修改订单状态。

    :param order_id: 订单号
    :param status: 新状态：pending / paid / shipped / cancelled / refunded
    """
    if status not in _STATUSES:
        return f"不支持的状态 {status}，可用：{'、'.join(_STATUSES)}"
    order = _find(order_id)
    if order is None:
        return f"没有找到订单 {order_id}"
    old = order["status"]
    order["status"] = status
    _TIMELINE.setdefault(order_id, []).append(
        f"{date.today().isoformat()} 状态 {old} → {status}"
    )
    return f"订单 {order_id} 状态已由 {old} 改为 {status}"


@tool()
def search_orders_by_customer(customer: str) -> str:
    """按客户名称模糊查询订单。

    :param customer: 客户名称或关键字，例如 华创
    """
    hits = [(k, v) for k, v in _ORDERS.items() if customer in str(v["customer"])]
    if not hits:
        return f"没有找到客户 {customer} 的订单"
    return "\n".join(
        f"{k} {v['customer']} {v['amount']} 元 {v['status']}" for k, v in hits
    )


@tool()
def count_orders_by_status() -> str:
    """统计各状态的订单数量。"""
    counts: dict[str, int] = {}
    for order in _ORDERS.values():
        status = str(order["status"])
        counts[status] = counts.get(status, 0) + 1
    return "，".join(f"{k} {v} 单" for k, v in sorted(counts.items()))


@tool()
def list_overdue_orders(days: int = 7) -> str:
    """列出超过 days 天仍未支付的订单。

    :param days: 超期天数阈值，默认 7 天
    """
    today = date.today()
    picked = []
    for order_id, order in _ORDERS.items():
        if order["status"] != "pending":
            continue
        age = (today - date.fromisoformat(str(order["created"]))).days
        if age > days:
            picked.append(f"{order_id} {order['customer']} 已逾期 {age} 天")
    if not picked:
        return f"没有逾期超过 {days} 天的待支付订单"
    return "\n".join(picked)


@tool()
def get_order_timeline(order_id: str) -> str:
    """查看订单的状态流转历史。

    :param order_id: 订单号
    """
    if _find(order_id) is None:
        return f"没有找到订单 {order_id}"
    events = _TIMELINE.get(order_id) or [f"{_ORDERS[order_id]['created']} 创建"]
    return "\n".join(events)


@tool()
def add_order_note(order_id: str, note: str) -> str:
    """给订单添加一条备注。

    :param order_id: 订单号
    :param note: 备注内容
    """
    if _find(order_id) is None:
        return f"没有找到订单 {order_id}"
    _NOTES.setdefault(order_id, []).append(note)
    return f"订单 {order_id} 已添加备注：{note}"


@tool()
def get_order_items(order_id: str) -> str:
    """查看订单包含的商品明细。

    :param order_id: 订单号
    """
    if _find(order_id) is None:
        return f"没有找到订单 {order_id}"
    items = _ITEMS.get(order_id)
    if not items:
        return f"订单 {order_id} 没有商品明细"
    return "\n".join(
        f"{sku} × {qty} 单价 {price} 元" for sku, qty, price in items
    )


@tool()
def list_orders_by_amount(min_amount: float, max_amount: float) -> str:
    """按金额区间筛选订单。

    :param min_amount: 最低金额（元）
    :param max_amount: 最高金额（元）
    """
    hits = [
        (k, v)
        for k, v in _ORDERS.items()
        if float(v["amount"]) >= min_amount and float(v["amount"]) <= max_amount
    ]
    if not hits:
        return f"没有金额在 {min_amount}~{max_amount} 元之间的订单"
    return "\n".join(
        f"{k} {v['customer']} {v['amount']} 元 {v['status']}" for k, v in hits
    )


@tool()
def export_orders(month: str) -> str:
    """导出某个月的订单清单（CSV 文本）。

    :param month: 月份，格式 YYYY-MM
    """
    rows = [
        (k, v) for k, v in _ORDERS.items() if str(v["created"]).startswith(month)
    ]
    if not rows:
        return f"{month} 没有订单可导出"
    lines = ["order_id,customer,amount,status"] + [
        f"{k},{v['customer']},{v['amount']},{v['status']}" for k, v in rows
    ]
    return "\n".join(lines)


@tool(risk_level="high")
def batch_update_order_status(order_ids: list[str], status: str) -> str:
    """批量修改多个订单的状态。

    :param order_ids: 订单号列表
    :param status: 新状态
    """
    if status not in _STATUSES:
        return f"不支持的状态 {status}，可用：{'、'.join(_STATUSES)}"
    changed = []
    for order_id in order_ids:
        order = _find(order_id)
        if order is None:
            continue
        order["status"] = status
        changed.append(order_id)
    if not changed:
        return "没有找到任何可修改的订单"
    return f"已更新 {len(changed)} 个订单状态为 {status}：{'、'.join(changed)}"
