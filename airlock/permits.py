"""两门共享的通行许可（占用状态显式化）。

历史上占用只隐含在各 Door 的 phase 里（`pump_busy` 临时扫一遍阶段），
重复确认是否会双开只能靠"另一门此刻在不在活动阶段"间接判断，没有一个
可以被显式持有、消费、释放的对象，也无法在回放/重开工程时核对占用。

这里把门闩之外的第二道联锁显式化：
  - 整个双闸舱只有一张通行许可 `transit_permit`；
  - 均压启动（REQUESTED -> EQUALIZING）时由启动一侧 *获取* 许可；
  - 只有持有许可的门才能解锁、开门；
  - 循环密封（RECOVERING -> SEALED）或中止复位（ABORTING -> SEALED）
    时 *释放* 许可，另一侧此时才能受理并消费下一张许可。

因此"锁住一边门后才能给另一边发可消费许可"成为一条可单测的不变量，
而不再是散落在物理结算里的隐含时序。
"""
from __future__ import annotations

from .model import Side


class TransitPermit:
    """单张共享通行许可：任一时刻至多被一侧门持有。"""

    def __init__(self) -> None:
        self._holder: Side | None = None

    @property
    def holder(self) -> Side | None:
        return self._holder

    @property
    def is_free(self) -> bool:
        return self._holder is None

    def acquire(self, side: Side) -> bool:
        """请求占用许可；已被任一侧持有时返回 False（拒绝双开）。"""
        if self._holder is not None:
            return False
        self._holder = side
        return True

    def release(self, side: Side) -> bool:
        """释放许可；只有持有方自己能释放，释放成功返回 True。"""
        if self._holder is side:
            self._holder = None
            return True
        return False

    def held_by(self, side: Side) -> bool:
        return self._holder is side

    def reset(self) -> None:
        self._holder = None
