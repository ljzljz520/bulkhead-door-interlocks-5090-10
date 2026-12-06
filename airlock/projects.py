"""工程持久化：保存可编辑输入与操作步骤，重开后逐拍复现同一局面。

工程文件（JSON，可手工编辑）记录：
  - config：仿真参数（SimConfig 全字段）
  - commands：操作步骤，每条含 tick(发出拍)/delay(在途拍数)/kind/door/issuer/args
  - horizon：推进拍数

重开工程不直接反序列化运行态，而是按 commands 用确定性回放重建
（复用 replay.replay 的同一套逻辑），因此新建工程与重开的旧工程必然触发
相同操作、得到逐拍一致的两门状态灯与占用许可。
"""
from __future__ import annotations

import json
from pathlib import Path

from .commands import KINDS, Command
from .model import Side
from .sim import AirlockSim, SimConfig

CONFIG_FIELDS = tuple(SimConfig.__dataclass_fields__.keys())
PROJECT_VERSION = "1.0"


def _config_to_dict(cfg: SimConfig) -> dict:
    return {k: getattr(cfg, k) for k in CONFIG_FIELDS}


def _config_from_dict(data: dict) -> SimConfig:
    unknown = set(data) - set(CONFIG_FIELDS)
    if unknown:
        raise ValueError(f"工程含未知仿真参数: {sorted(unknown)}")
    return SimConfig(**data)


def _command_to_dict(cmd: Command) -> dict:
    return {
        "tick": cmd.issue_tick,
        "delay": cmd.deliver_tick - cmd.issue_tick,
        "kind": cmd.kind,
        "door": cmd.door.value,
        "issuer": cmd.issuer,
        "args": list(cmd.args),
    }


def build_project(sim: AirlockSim, horizon: int | None = None,
                  title: str = "", description: str = "") -> dict:
    """从一次运行提取可编辑工程（参数 + 操作步骤）。"""
    commands = [_command_to_dict(c) for c in
                sorted(sim.issued, key=lambda c: (c.issue_tick, c.seq))]
    return {
        "project_version": PROJECT_VERSION,
        "title": title,
        "description": description,
        "source": {
            "package": "airlock",
            "package_version": _package_version(),
            "scenario": title,
            "editable_inputs": "commands/config 均为可手工编辑的 JSON 字段",
            "recheck": "python -m airlock open-project <本文件> --check",
        },
        "config": _config_to_dict(sim.cfg),
        "horizon": horizon if horizon is not None else len(sim.log),
        "commands": commands,
    }


def _package_version() -> str:
    try:
        from . import __version__
        return __version__
    except Exception:  # pragma: no cover - 版本始终存在，仅作防御
        return "unknown"


def save_project(path: str | Path, project: dict) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(project, ensure_ascii=False, indent=2),
                 encoding="utf-8")
    return p


def load_project(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _validate_command(row: dict, index: int) -> tuple:
    for field in ("tick", "delay", "kind", "door", "issuer"):
        if field not in row:
            raise ValueError(f"第 {index} 条操作缺少字段 {field}")
    if row["kind"] not in KINDS:
        raise ValueError(f"第 {index} 条操作指令未知: {row['kind']}")
    if not isinstance(row["tick"], int) or row["tick"] < 0:
        raise ValueError(f"第 {index} 条操作 tick 须为非负整数")
    if not isinstance(row["delay"], int) or row["delay"] < 0:
        raise ValueError(f"第 {index} 条操作 delay 须为非负整数")
    side = Side(row["door"])
    args = tuple(row.get("args", ()))
    return row["tick"], row["delay"], row["kind"], side, row["issuer"], args


def open_project(path: str | Path) -> AirlockSim:
    """重开工程：校验可编辑输入后，按操作步骤确定性重建整次运行。"""
    project = load_project(path)
    if project.get("project_version") != PROJECT_VERSION:
        raise ValueError(
            f"工程版本 {project.get('project_version')!r} 与当前 {PROJECT_VERSION} 不符")
    cfg = _config_from_dict(project["config"])
    horizon = int(project["horizon"])
    rows = [_validate_command(row, i) for i, row in enumerate(project["commands"])]

    # 还原为按发出拍分组的 Command 序列，交给确定性回放。
    by_tick: dict[int, list[Command]] = {}
    seq = 0
    for tick, delay, kind, side, issuer, args in rows:
        cmd = Command(seq=seq, kind=kind, door=side, issuer=issuer, args=args,
                      issue_tick=tick, deliver_tick=tick + delay, generation=0)
        by_tick.setdefault(tick, []).append(cmd)
        seq += 1

    sim = AirlockSim(cfg)
    for _ in range(horizon):
        for cmd in by_tick.get(sim.tick, []):
            sim.issue(cmd.kind, cmd.door, cmd.issuer, args=cmd.args,
                      delay=cmd.deliver_tick - cmd.issue_tick)
        sim.step()
    return sim


def reopen_matches(sim: AirlockSim, path: str | Path) -> tuple[bool, int | None]:
    """重开工程并与原运行逐拍比对哈希（含占用许可），返回 (是否一致, 首分叉拍)。"""
    rebuilt = open_project(path)
    for entry, other in zip(sim.log, rebuilt.log):
        if entry["hash"] != other["hash"]:
            return False, entry["tick"]
    return len(sim.log) == len(rebuilt.log), (
        None if len(sim.log) == len(rebuilt.log) else min(len(sim.log), len(rebuilt.log)))


__all__ = [
    "PROJECT_VERSION", "CONFIG_FIELDS",
    "build_project", "save_project", "load_project",
    "open_project", "reopen_matches",
]
