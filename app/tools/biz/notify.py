"""通知类工具：所有对外发消息的动作都从这里走。

M4 的审批、M8 的审计都会盯这一类工具 —— 因为它有副作用且不可撤回。
"""

from __future__ import annotations

from ..registry import tool

CHANNELS = ("email", "sms", "wecom")


@tool()
def send_notice(channel: str, text: str) -> str:
    """给负责人发一条通知（假发送，只回执）。

    :param channel: 渠道，email / sms / wecom
    :param text: 通知内容
    """
    if channel not in CHANNELS:
        return f"不支持的通知渠道 {channel}，可用：{'、'.join(CHANNELS)}"
    return f"已通过 {channel} 发送：{text}"
