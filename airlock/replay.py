"""按阶段日志回放：重放同一批指令，逐拍核对状态哈希与两侧门闩。"""
from __future__ import annotations

from collections import defaultdict

from .commands import Command
from .sim import AirlockSim, SimConfig


def replay(config: SimConfig, issued: list[Command], horizon: int) -> AirlockSim:
    """用相同配置与指令序列重建一次运行（确定性）。"""
    sim = AirlockSim(config)
    by_tick: dict[int, list[Command]] = defaultdict(list)
    for cmd in issued:
        by_tick[cmd.issue_tick].append(cmd)
    for _ in range(horizon):
        for cmd in by_tick.get(sim.tick, []):
            sim.issue(cmd.kind, cmd.door, cmd.issuer, args=cmd.args,
                      delay=cmd.deliver_tick - cmd.issue_tick)
        sim.step()
    return sim


def verify_replay(sim: AirlockSim) -> tuple[bool, int | None]:
    """回放并与原日志逐拍比对哈希；返回 (是否一致, 首个分叉拍)。"""
    clone = replay(sim.cfg, sim.issued, len(sim.log))
    for entry, clone_entry in zip(sim.log, clone.log):
        if entry["hash"] != clone_entry["hash"]:
            return False, entry["tick"]
    return True, None


def latch_trace(sim: AirlockSim) -> list[tuple[int, str, str]]:
    """逐拍两侧门闩状态，用于回放核对。"""
    return [(e["tick"], e["doors"]["fore"]["latch"], e["doors"]["aft"]["latch"])
            for e in sim.log]
