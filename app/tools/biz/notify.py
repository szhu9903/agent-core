"""通知类工具：所有对外发消息的动作都从这里走。

M4 的审批、M8 的审计都会盯这一类工具 —— 因为它有副作用且不可撤回。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from ..registry import tool

CHANNELS = ("email", "sms", "wecom")

_NOTICES: dict[str, dict[str, Any]] = {}
_SCHEDULED: dict[str, dict[str, Any]] = {}
_TEMPLATES: dict[str, str] = {
    "order_paid": "您的订单已支付成功，感谢购买。",
    "stock_low": "商品 {sku} 库存不足，请及时补货。",
}
_SUBSCRIPTIONS: set[str] = {"stock_low", "order_paid"}


def _next_id(prefix: str) -> str:
    return f"{prefix}{len(_NOTICES) + len(_SCHEDULED) + 1:04d}"


@tool(risk_level="high")
def send_notice(channel: str, text: str) -> str:
    """给负责人发一条通知（假发送，只回执）。

    :param channel: 渠道，email / sms / wecom
    :param text: 通知内容
    """
    if channel not in CHANNELS:
        return f"不支持的通知渠道 {channel}，可用：{'、'.join(CHANNELS)}"
    notice_id = _next_id("N")
    _NOTICES[notice_id] = {
        "channel": channel,
        "text": text,
        "status": "sent",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return f"已通过 {channel} 发送：{text}（单号 {notice_id}）"


@tool(risk_level="high")
def send_email(to: str, subject: str, body: str) -> str:
    """发送一封邮件。

    :param to: 收件人邮箱
    :param subject: 邮件主题
    :param body: 邮件正文
    """
    notice_id = _next_id("N")
    _NOTICES[notice_id] = {
        "channel": "email",
        "text": f"致 {to}：{subject}",
        "status": "sent",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return f"邮件已发送至 {to}，主题《{subject}》（单号 {notice_id}）"


@tool(risk_level="high")
def send_sms(phone: str, text: str) -> str:
    """发送一条短信。

    :param phone: 手机号
    :param text: 短信内容
    """
    notice_id = _next_id("N")
    _NOTICES[notice_id] = {
        "channel": "sms",
        "text": text,
        "status": "sent",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return f"短信已发送至 {phone}（单号 {notice_id}）"


@tool(risk_level="high")
def send_wecom(user: str, text: str) -> str:
    """发送一条企业微信消息。

    :param user: 企业微信用户名或账号
    :param text: 消息内容
    """
    notice_id = _next_id("N")
    _NOTICES[notice_id] = {
        "channel": "wecom",
        "text": text,
        "status": "sent",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return f"企业微信消息已发送给 {user}（单号 {notice_id}）"


@tool(risk_level="high")
def send_alert(level: str, text: str) -> str:
    """发送告警，按级别路由到不同渠道。

    :param level: 告警级别：info / warning / critical
    :param text: 告警内容
    """
    routes = {"info": "wecom", "warning": "wecom", "critical": "sms"}
    if level not in routes:
        return f"不支持的告警级别 {level}，可用：info / warning / critical"
    channel = routes[level]
    notice_id = _next_id("A")
    _NOTICES[notice_id] = {
        "channel": channel,
        "text": f"[{level}] {text}",
        "status": "sent",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return f"已通过 {channel} 发出 {level} 告警：{text}（单号 {notice_id}）"


@tool(risk_level="high")
def schedule_notice(channel: str, text: str, time: str) -> str:
    """定时发送一条通知。

    :param channel: 渠道，email / sms / wecom
    :param text: 通知内容
    :param time: 发送时间，格式 YYYY-MM-DD HH:MM
    """
    if channel not in CHANNELS:
        return f"不支持的通知渠道 {channel}，可用：{'、'.join(CHANNELS)}"
    notice_id = _next_id("S")
    _SCHEDULED[notice_id] = {
        "channel": channel,
        "text": text,
        "time": time,
        "status": "scheduled",
    }
    return f"已排期：{time} 通过 {channel} 发送（单号 {notice_id}）"


@tool()
def cancel_scheduled_notice(notice_id: str) -> str:
    """取消一条尚未发送的定时通知。

    :param notice_id: 定时通知单号，例如 S0001
    """
    item = _SCHEDULED.get(notice_id)
    if item is None:
        return f"没有找到定时通知 {notice_id}"
    if item["status"] != "scheduled":
        return f"定时通知 {notice_id} 状态为 {item['status']}，无法取消"
    item["status"] = "cancelled"
    return f"定时通知 {notice_id} 已取消"


@tool()
def list_notifications(channel: str = "all") -> str:
    """列出已发送的通知记录，可按渠道过滤。

    :param channel: 渠道过滤：email / sms / wecom / all
    """
    hits = [
        (nid, item)
        for nid, item in _NOTICES.items()
        if channel in ("all", item["channel"])
    ]
    if not hits:
        return f"没有 {channel} 渠道的通知记录"
    return "\n".join(
        f"{nid} [{item['channel']}] {item['text']}（{item['status']}）"
        for nid, item in hits
    )


@tool()
def get_notification_status(notice_id: str) -> str:
    """查询某条通知的发送状态。

    :param notice_id: 通知单号
    """
    item = _NOTICES.get(notice_id) or _SCHEDULED.get(notice_id)
    if item is None:
        return f"没有找到通知 {notice_id}"
    return f"{notice_id} 状态 {item['status']}，渠道 {item['channel']}"


@tool()
def subscribe_alert(event_type: str) -> str:
    """订阅某类告警事件。

    :param event_type: 事件类型，例如 stock_low / order_paid
    """
    _SUBSCRIPTIONS.add(event_type)
    return f"已订阅告警事件 {event_type}"


@tool()
def unsubscribe_alert(event_type: str) -> str:
    """取消订阅某类告警事件。

    :param event_type: 事件类型
    """
    if event_type not in _SUBSCRIPTIONS:
        return f"尚未订阅 {event_type}"
    _SUBSCRIPTIONS.remove(event_type)
    return f"已取消订阅告警事件 {event_type}"


@tool(risk_level="high")
def send_batch_notice(channel: str, text: str, users: list[str]) -> str:
    """批量给多个用户发送通知。

    :param channel: 渠道，email / sms / wecom
    :param text: 通知内容
    :param users: 用户标识列表
    """
    if channel not in CHANNELS:
        return f"不支持的通知渠道 {channel}，可用：{'、'.join(CHANNELS)}"
    if not users:
        return "用户列表为空，未发送任何通知"
    for _ in users:
        notice_id = _next_id("B")
        _NOTICES[notice_id] = {
            "channel": channel,
            "text": text,
            "status": "sent",
            "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
        }
    return f"已通过 {channel} 批量发送给 {len(users)} 人：{'、'.join(users)}"


@tool(risk_level="high")
def broadcast_notice(text: str) -> str:
    """向全员广播通知（走企业微信）。

    :param text: 广播内容
    """
    notice_id = _next_id("ALL")
    _NOTICES[notice_id] = {
        "channel": "wecom",
        "text": text,
        "status": "sent",
        "created": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    return f"已向全员广播：{text}（单号 {notice_id}）"


@tool()
def get_notification_template(name: str) -> str:
    """查看一条通知模板的内容。

    :param name: 模板名，例如 order_paid
    """
    text = _TEMPLATES.get(name)
    if text is None:
        return f"没有名为 {name} 的通知模板"
    return f"模板 {name}：{text}"


@tool()
def create_notification_template(name: str, text: str) -> str:
    """新建一条通知模板。

    :param name: 模板名
    :param text: 模板内容
    """
    if name in _TEMPLATES:
        return f"模板 {name} 已存在"
    _TEMPLATES[name] = text
    return f"已创建通知模板 {name}"
