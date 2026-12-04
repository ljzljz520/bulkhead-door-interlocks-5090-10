"""船员协作舱：带前室的双闸舱联锁仿真包。"""
from __future__ import annotations

__version__ = "1.0.0"

from .model import Latch, Light, Phase, Side
from .sim import AirlockSim, SimConfig

__all__ = [
    "__version__",
    "AirlockSim",
    "SimConfig",
    "Side",
    "Phase",
    "Latch",
    "Light",
]
