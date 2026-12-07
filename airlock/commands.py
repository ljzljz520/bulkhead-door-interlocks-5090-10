"""指令与在途延迟模型：指令发出后可延迟若干拍才送达结算。"""
from __future__ import annotations

from dataclasses import dataclass

from .model import Side

OPEN = "open"          # 请求开门（受理后进入 REQUESTED）
CONFIRM = "confirm"    # 二次确认开门请求（REQUESTED 有效；重复确认按同一请求去重）
CANCEL = "cancel"      # 取消待处理请求（仅 REQUESTED 阶段有效）
ABORT = "abort"        # 中止均压（ACTIVE 阶段有效，走 ABORTING 安全复位）
TRANSFER = "transfer"  # 移交门的授权，args=(新授权者,)
KINDS = (OPEN, CONFIRM, CANCEL, ABORT, TRANSFER)


@dataclass(frozen=True)
class Command:
    seq: int
    kind: str
    door: Side
    issuer: str
    args: tuple = ()
    issue_tick: int = 0      # 发出时的拍
    deliver_tick: int = 0    # 送达结算的拍
    generation: int = 0      # 发出时门授权的代数

    def summary(self) -> str:
        extra = f" args={self.args}" if self.args else ""
        return (f"#{self.seq} {self.kind}({self.door.value}){extra} by {self.issuer} "
                f"@t{self.issue_tick}->t{self.deliver_tick} gen={self.generation}")
