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
    request_id: str | None = None  # 当前请求的唯一标识（重复确认去重用）
    confirmed: bool = False        # 当前请求是否已二次确认
    confirm_generation: int = -1   # 确认落账时门授权的代数
    confirm_count: int = 0         # 当前请求收到的确认次数


class PermitState(str, Enum):
    FREE = "FREE"        # 前室空闲，无人占用
    HELD = "HELD"        # 已发给某一侧，等待/正在使用
    CONSUMED = "CONSUMED"  # 已被该侧消费（均压或开门中）


@dataclass
class Permit:
    """前室通行许可：同一时刻只存在一张，两门共享。

    它是“谁有权占用前室”的唯一台账；门自身阶段只描述物理状态。
    id 用于把许可绑定到具体请求，避免重复确认签发第二张许可。
    """
    permit_id: int = 0
    side: Side | None = None
    generation: int = -1        # 许可绑定的授权代数
    request_id: str | None = None
    state: PermitState = PermitState.FREE

    def is_free(self) -> bool:
        return self.state is PermitState.FREE
