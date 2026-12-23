"""报表类工具：销售汇总、排行、趋势、对比、预测。"""

from __future__ import annotations

from typing import Any

from ..registry import tool

_SALES: dict[str, dict[str, Any]] = {
    "2026-11": {"total": 386000.0, "orders": 128, "target": 400000.0, "cost": 262000.0},
    "2026-12": {"total": 412800.0, "orders": 96, "target": 400000.0, "cost": 278500.0},
}

_TOP: dict[str, list[tuple[str, float]]] = {
    "2026-11": [("机械键盘", 98000.0), ("无线键盘", 72000.0), ("显示器支架", 41000.0)],
    "2026-12": [("显示器支架", 108000.0), ("机械键盘", 95000.0), ("无线键盘", 66000.0)],
}

_REGION: dict[str, list[tuple[str, float]]] = {
    "2026-11": [("华东", 168000.0), ("华南", 124000.0), ("华北", 94000.0)],
    "2026-12": [("华东", 182000.0), ("华南", 131000.0), ("华北", 99800.0)],
}

_CATEGORY: dict[str, list[tuple[str, float]]] = {
    "2026-11": [("外设", 232000.0), ("配件", 154000.0)],
    "2026-12": [("外设", 245000.0), ("配件", 167800.0)],
}

_CUSTOMERS: dict[str, list[tuple[str, int, float]]] = {
    "2026-11": [("北京华创", 42, 132000.0), ("深圳启明", 31, 108000.0), ("上海远东", 25, 86000.0)],
    "2026-12": [("深圳启明", 35, 126000.0), ("北京华创", 33, 118000.0), ("上海远东", 18, 64000.0)],
}

_DAILY: dict[str, float] = {
    "2026-12-01": 12800.0,
    "2026-12-02": 15600.0,
    "2026-12-03": 14200.0,
    "2026-12-08": 23500.0,
}

_CHANNEL: dict[str, list[tuple[str, float]]] = {
    "2026-11": [("直营", 214000.0), ("分销", 172000.0)],
    "2026-12": [("直营", 236000.0), ("分销", 176800.0)],
}

_REFUND: dict[str, dict[str, Any]] = {
    "2026-11": {"count": 6, "amount": 12800.0},
    "2026-12": {"count": 3, "amount": 5600.0},
}

_ORDER_STATUS: dict[str, dict[str, int]] = {
    "2026-11": {"paid": 86, "shipped": 35, "cancelled": 5, "refunded": 2},
    "2026-12": {"paid": 52, "shipped": 38, "cancelled": 4, "refunded": 2},
}


def _month_data(month: str) -> dict[str, Any] | None:
    return _SALES.get(month)


@tool()
def sales_summary(month: str) -> str:
    """查询某个月的销售汇总，含目标和达成率。

    :param month: 月份，格式 YYYY-MM，例如 2026-12
    """
    data = _month_data(month)
    if data is None:
        return f"没有 {month} 的销售数据"
    total = float(data["total"])
    target = float(data["target"])
    rate = total / target * 100
    return (
        f"{month} 销售额 {total:.0f} 元，订单 {data['orders']} 笔，"
        f"目标 {target:.0f} 元，达成率 {rate:.1f}%"
    )


@tool()
def top_products(month: str, limit: int = 3) -> str:
    """查询某个月销售额最高的商品。

    :param month: 月份，格式 YYYY-MM，例如 2026-12
    :param limit: 返回前几名
    """
    items = _TOP.get(month)
    if not items:
        return f"没有 {month} 的商品排行"
    return "\n".join(
        f"{i}. {name} {amount:.0f} 元"
        for i, (name, amount) in enumerate(items[:limit], start=1)
    )


@tool()
def sales_by_region(month: str) -> str:
    """查询某个月各地区（华东 / 华南 / 华北）的销售额。

    :param month: 月份，格式 YYYY-MM
    """
    rows = _REGION.get(month)
    if not rows:
        return f"没有 {month} 的地区销售数据"
    return "\n".join(f"{region}：{amount:.0f} 元" for region, amount in rows)


@tool()
def sales_by_category(month: str) -> str:
    """查询某个月各商品分类的销售额。

    :param month: 月份，格式 YYYY-MM
    """
    rows = _CATEGORY.get(month)
    if not rows:
        return f"没有 {month} 的分类销售数据"
    return "\n".join(f"{category}：{amount:.0f} 元" for category, amount in rows)


@tool()
def sales_trend(months: int = 2) -> str:
    """查看最近几个月的销售额走势。

    :param months: 返回最近几个月的趋势，默认 2 个月
    """
    picked = sorted(_SALES.items())[-months:]
    if not picked:
        return "没有销售趋势数据"
    return "\n".join(f"{m}：{float(v['total']):.0f} 元" for m, v in picked)


@tool()
def sales_compare(month_a: str, month_b: str) -> str:
    """对比两个月的销售额，给出增减幅度。

    :param month_a: 基准月份，格式 YYYY-MM
    :param month_b: 对比月份，格式 YYYY-MM
    """
    a = _month_data(month_a)
    b = _month_data(month_b)
    if a is None or b is None:
        return f"缺少 {month_a} 或 {month_b} 的销售数据"
    total_a = float(a["total"])
    total_b = float(b["total"])
    change = (total_b - total_a) / total_a * 100
    return f"{month_a} {total_a:.0f} 元 → {month_b} {total_b:.0f} 元，变化 {change:+.1f}%"


@tool()
def target_achievement(month: str) -> str:
    """查询某个月销售目标的达成情况。

    :param month: 月份，格式 YYYY-MM
    """
    data = _month_data(month)
    if data is None:
        return f"没有 {month} 的销售数据"
    total = float(data["total"])
    target = float(data["target"])
    gap = total - target
    verdict = "已达成" if gap >= 0 else "未达成"
    return (
        f"{month} 目标 {target:.0f} 元，实际 {total:.0f} 元，"
        f"{verdict}，差额 {gap:+.0f} 元"
    )


@tool()
def order_status_report(month: str) -> str:
    """统计某个月各状态的订单数量分布。

    :param month: 月份，格式 YYYY-MM
    """
    counts = _ORDER_STATUS.get(month)
    if not counts:
        return f"没有 {month} 的订单状态数据"
    return "，".join(f"{status} {n} 笔" for status, n in counts.items())


@tool()
def inventory_turnover_report(month: str) -> str:
    """计算某个月的库存周转天数。

    :param month: 月份，格式 YYYY-MM
    """
    data = _month_data(month)
    if data is None:
        return f"没有 {month} 的周转数据"
    avg_inventory = float(data["cost"]) * 0.6
    turnover = float(data["cost"]) / avg_inventory if avg_inventory else 0.0
    days = 30 / turnover if turnover else 0.0
    return f"{month} 库存周转约 {turnover:.2f} 次，周转天数约 {days:.1f} 天"


@tool()
def customer_ranking(month: str, limit: int = 3) -> str:
    """列出某个月销售额最高的客户。

    :param month: 月份，格式 YYYY-MM
    :param limit: 返回前几名
    """
    rows = _CUSTOMERS.get(month)
    if not rows:
        return f"没有 {month} 的客户排行"
    return "\n".join(
        f"{i}. {name} {amount:.0f} 元（{orders} 笔）"
        for i, (name, orders, amount) in enumerate(rows[:limit], start=1)
    )


@tool()
def refund_report(month: str) -> str:
    """统计某个月的退款笔数和退款金额。

    :param month: 月份，格式 YYYY-MM
    """
    data = _REFUND.get(month)
    if data is None:
        return f"没有 {month} 的退款数据"
    return f"{month} 退款 {data['count']} 笔，金额 {float(data['amount']):.0f} 元"


@tool()
def daily_sales(day: str) -> str:
    """查询某一天的销售额。

    :param day: 日期，格式 YYYY-MM-DD
    """
    total = _DAILY.get(day)
    if total is None:
        return f"没有 {day} 的销售数据"
    return f"{day} 销售额 {total:.0f} 元"


@tool()
def weekly_sales(week: str) -> str:
    """按周汇总销售额，week 用 ISO 周格式如 2026-W50。

    :param week: ISO 周，例如 2026-W50
    """
    # 假数据：直接按周的尾号取一个稳定的数
    if not week.startswith("2026-W"):
        return f"不支持的周格式 {week}，请用 2026-W50 这种形式"
    week_no = int(week.split("-W")[1])
    total = 28000.0 + (week_no % 12) * 1500.0
    return f"{week} 销售额约 {total:.0f} 元"


@tool()
def profit_report(month: str) -> str:
    """查询某个月的毛利润和毛利率。

    :param month: 月份，格式 YYYY-MM
    """
    data = _month_data(month)
    if data is None:
        return f"没有 {month} 的利润数据"
    total = float(data["total"])
    cost = float(data["cost"])
    profit = total - cost
    margin = profit / total * 100 if total else 0.0
    return f"{month} 毛利润 {profit:.0f} 元，毛利率 {margin:.1f}%"


@tool()
def channel_report(month: str) -> str:
    """查询某个月各销售渠道的销售额。

    :param month: 月份，格式 YYYY-MM
    """
    rows = _CHANNEL.get(month)
    if not rows:
        return f"没有 {month} 的渠道数据"
    return "\n".join(f"{channel}：{amount:.0f} 元" for channel, amount in rows)
