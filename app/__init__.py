"""agent-core：不依赖任何 agent 框架的循环内核（核心 loop 250 行，全库约 1400 行含注释）。

分层（从上到下依赖，反向不成立）：

    server.py              ← 接入层：HTTP + SSE + 页面，随便换
        ↓
    loop.py                ← 唯一的编排逻辑：while + max_steps + cancel
        ↓
    providers/  tools/     ← 两个可插拔边界：模型怎么调、工具怎么跑
        ↓
    session.py             ← 状态：可序列化，能搬到 Redis
"""

from .cancel import Cancelled, CancelToken
from .loop import AgentLoop, LoopEvent
from .session import Session

__version__ = "0.1.0"

__all__ = [
    "AgentLoop",
    "CancelToken",
    "Cancelled",
    "LoopEvent",
    "Session",
    "__version__",
]
