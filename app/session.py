"""会话状态：一个 append-only 的 messages 列表 + 裁剪规则。

设计原则：**状态可以被序列化成 JSON**，所以它能塞 Redis / PG / 文件，
进程重启能接着聊。旧项目把语句批次、情绪、打断标记全塞在 Connection 的内存属性里，
进程一挂这轮就没了 —— 这是它离「企业级」最远的一处。
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from typing import Any

DEFAULT_SYSTEM_PROMPT = (
    "你是一个简洁、可靠的助手。需要事实、数据、查询时，优先调用工具，不要凭空编造。"
    "回答用中文口语短句，不要复述 JSON，不要输出工具参数。"
)


def _drop_dangling_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """删掉「有 tool_calls 但没等到工具结果」的 assistant 消息。

    什么时候会出现：用户在工具执行中途打断，task 被取消，tool 消息没来得及写。
    不清理的话，下一次请求会被服务端拒掉（OpenAI 协议要求 tool_calls 必须成对）。
    """
    if not messages:
        return messages
    last = messages[-1]
    if last.get("role") != "assistant" or not last.get("tool_calls"):
        return messages

    answered = {m.get("tool_call_id") for m in messages if m.get("role") == "tool"}
    pending = [c["id"] for c in last["tool_calls"] if c["id"] not in answered]
    if pending:
        return messages[:-1]
    return messages


@dataclass
class Session:
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    system_prompt: str = DEFAULT_SYSTEM_PROMPT
    messages: list[dict[str, Any]] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)

    # ------------------------------------------------------------------ 写入

    def append(self, message: dict[str, Any]) -> None:
        self.messages.append(message)

    def append_user(self, text: str) -> None:
        self.append({"role": "user", "content": text})

    def reset(self) -> None:
        """清空对话，保留 system_prompt。"""
        self.messages.clear()

    # ------------------------------------------------------------------ 读取

    def build_messages(self, history_limit: int = 12) -> list[dict[str, Any]]:
        """拼出要发给模型的消息列表。

        - system 永远在第一位
        - 只保留最近 history_limit 条，但要保证 tool 往返不被切断
          （历史窗口的起点不能是孤立的 tool 消息，否则服务端 400）
        """
        tail = self._tail(history_limit)
        return [{"role": "system", "content": self.system_prompt}, *tail]

    def _tail(self, history_limit: int) -> list[dict[str, Any]]:
        msgs = _drop_dangling_tool_calls(self.messages)
        if history_limit <= 0 or len(msgs) <= history_limit:
            return list(msgs)

        start = len(msgs) - history_limit
        # 起点落在 tool 上 → 往前推到对应的 assistant(tool_calls)
        while start > 0 and msgs[start].get("role") == "tool":
            start -= 1
        return list(msgs[start:])

    def last_user_text(self) -> str:
        for msg in reversed(self.messages):
            if msg.get("role") == "user":
                return str(msg.get("content") or "")
        return ""

    # -------------------------------------------------------------- 序列化

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "system_prompt": self.system_prompt,
            "messages": self.messages,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Session:
        return cls(
            id=data.get("id") or uuid.uuid4().hex,
            system_prompt=data.get("system_prompt") or DEFAULT_SYSTEM_PROMPT,
            messages=data.get("messages") or [],
            created_at=data.get("created_at") or time.time(),
        )
