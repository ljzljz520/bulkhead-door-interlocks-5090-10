"""两门状态灯的唯一判定来源。

判定规则（纯阶段函数；人工标注样例 samples/vestibule_lights_sample.json 亦依此核对）：
  SEALED           -> RED     锁紧密封，禁止通行
  UNLATCHED / OPEN -> GREEN   门闩已释放，可以通行
  其余过渡阶段      -> YELLOW  流程进行中（均压/关门/恢复/中止），等待
"""
from __future__ import annotations

from .model import Light, Phase

_GREEN_PHASES = frozenset({Phase.UNLATCHED, Phase.OPEN})

LIGHT_RULE = "SEALED->RED; UNLATCHED/OPEN->GREEN; 其余过渡阶段->YELLOW"


def derive_light(phase: Phase) -> Light:
    if phase in _GREEN_PHASES:
        return Light.GREEN
    if phase is Phase.SEALED:
        return Light.RED
    return Light.YELLOW
