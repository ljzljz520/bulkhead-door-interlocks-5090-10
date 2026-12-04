"""带前室的双闸舱：核心数据模型。

舱段：前舱(fore) -- 前舱门 -- 前室(vestibule) -- 后舱门 -- 后舱(aft)。
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Side(str, Enum):
    FORE = "fore"
    AFT = "aft"

    @property
    def other(self) -> "Side":
        return Side.AFT if self is Side.FORE else Side.FORE


class Phase(str, Enum):
    SEALED = "SEALED"          # 锁紧密封，无活动
    REQUESTED = "REQUESTED"    # 开门请求已受理，均压尚未开始（等待泵/另一门）
    EQUALIZING = "EQUALIZING"  # 均压进行中
    EQUALIZED = "EQUALIZED"    # 压差已达标，等待解锁
    UNLATCHED = "UNLATCHED"    # 门闩已释放
    OPEN = "OPEN"              # 门开启，两舱接通
    CLOSING = "CLOSING"        # 关门中
    RECOVERING = "RECOVERING"  # 前室压力恢复中
    ABORTING = "ABORTING"      # 中止均压：安全复位中


# 均压流程一旦进入这些阶段，必须先完成或中止(ABORTING)才能受理新命令
ACTIVE_PHASES = frozenset({
    Phase.EQUALIZING, Phase.EQUALIZED, Phase.UNLATCHED, Phase.OPEN,
    Phase.CLOSING, Phase.RECOVERING, Phase.ABORTING,
})


class Latch(str, Enum):
    ENGAGED = "ENGAGED"
    RELEASED = "RELEASED"


class Light(str, Enum):
    RED = "RED"
    YELLOW = "YELLOW"
    GREEN = "GREEN"


@dataclass
class Door:
    side: Side
    phase: Phase = Phase.SEALED
    latch: Latch = Latch.ENGAGED
    is_open: bool = False
    authority: str = "P1"          # 当前授权玩家
    auth_generation: int = 0       # 授权代数，每次移交 +1
    requester: str | None = None   # REQUESTED 阶段的请求人
    request_generation: int = 0    # 请求时的授权代数
    open_ticks_left: int = 0       # OPEN 阶段剩余保持拍数
