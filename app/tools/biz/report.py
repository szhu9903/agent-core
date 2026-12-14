"""报表类工具：月度汇总、畅销榜。"""

from __future__ import annotations

from ..registry import tool

_SALES: dict[str, dict[str, object]] = {
    "2026-11": {"total": 386000.0, "orders": 128, "target": 400000.0},
    "2026-12": {"total": 412800.0, "orders": 96, "target": 400000.0},
}

_TOP: dict[str, list[tuple[str, float]]] = {
    "2026-11": [("机械键盘", 98000.0), ("无线键盘", 72000.0), ("显示器支架", 41000.0)],
    "2026-12": [("显示器支架", 108000.0), ("机械键盘", 95000.0), ("无线键盘", 66000.0)],
}


@tool()
def sales_summary(month: str) -> str:
    """查询某个月的销售汇总，含目标和达成率。

    :param month: 月份，格式 YYYY-MM，例如 2026-12
    """
    data = _SALES.get(month)
    if data is None:
        return f"没有 {month} 的销售数据"
    total = float(data["total"])  # type: ignore[arg-type]
    target = float(data["target"])  # type: ignore[arg-type]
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
