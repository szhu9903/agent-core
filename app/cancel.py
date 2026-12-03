"""取消令牌。

为什么单独一个文件、而且要贯穿到底：
纯文本场景的「取消」= 用户关页面，一天几次；
语音场景的「取消」= 用户开口打断，一分钟几次。
如果内核不原生支持「说着说着被打断」，最后一定会像旧项目那样，在好几个地方
散落 client_abort / epoch 补丁。所以这块从第一天就做进内核。

用法：
    cancel = CancelToken()
    ...
    cancel.cancel()            # 任意线程 / 任意协程都能调
    cancel.raise_if_cancelled()  # 在循环的关键点检查
"""

from __future__ import annotations


class Cancelled(Exception):
    """协作式取消。不要当错误处理，当控制流处理。"""


class CancelToken:
    __slots__ = ("_cancelled", "reason")

    def __init__(self) -> None:
        self._cancelled = False
        self.reason: str | None = None

    @property
    def cancelled(self) -> bool:
        return self._cancelled

    def cancel(self, reason: str | None = None) -> None:
        """幂等：重复取消不报错。"""
        self._cancelled = True
        if reason:
            self.reason = reason

    def reset(self) -> None:
        """复用同一个会话对象时，新一轮开始前清掉。"""
        self._cancelled = False
        self.reason = None

    def raise_if_cancelled(self) -> None:
        if self._cancelled:
            raise Cancelled(self.reason or "cancelled")
