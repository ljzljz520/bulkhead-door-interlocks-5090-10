"""小样核验：人工标注的两门状态灯 对 仿真原值。

samples/vestibule_lights_sample.json 中每拍记录：
  - 原值：phase/latch/open/pressure（来自仿真运行，可回查）
  - 标注：light（人工依据 LIGHT_RULE 标注）
verify_sample 重新运行来源场景，逐拍比对原值与标注。
"""
from __future__ import annotations

import json
from pathlib import Path

from .lights import derive_light
from .model import Phase
from .scenarios import SCENARIOS

DEFAULT_SAMPLE = (Path(__file__).resolve().parent.parent
                  / "samples" / "vestibule_lights_sample.json")

REQUIRED_SOURCE_FIELDS = ("scenario", "package_version", "light_rule",
                          "annotated_by", "annotation_date", "recheck")


def load_sample(path: str | Path | None = None) -> dict:
    p = Path(path) if path else DEFAULT_SAMPLE
    return json.loads(p.read_text(encoding="utf-8"))


def verify_sample(path: str | Path | None = None) -> tuple[bool, list[str]]:
    """逐拍核验样例；返回 (是否全部一致, 逐拍明细含原值回查)。"""
    data = load_sample(path)
    src = data["source"]
    lines: list[str] = []
    ok = True

    missing = [k for k in REQUIRED_SOURCE_FIELDS if k not in src]
    if missing:
        return False, [f"样例缺少来源字段: {missing}"]

    scenario = src["scenario"]
    if scenario not in SCENARIOS:
        return False, [f"未知来源场景: {scenario}"]
    sim, _ = SCENARIOS[scenario][0]()

    for row in data["ticks"]:
        t = row["tick"]
        if t >= len(sim.log):
            lines.append(f"t={t}: 超出仿真范围")
            ok = False
            continue
        entry = sim.log[t]
        if abs(entry["pressure"]["vest"] - row["vest_pressure"]) > 1e-6:
            lines.append(f"t={t}: 前室压力原值不符 样例={row['vest_pressure']} "
                         f"仿真={entry['pressure']['vest']}")
            ok = False
        for side in ("fore", "aft"):
            ann = row["doors"][side]
            orig = entry["doors"][side]
            mismatches = [k for k in ("phase", "latch", "open")
                          if ann[k] != orig[k]]
            derived = derive_light(Phase(orig["phase"])).value
            if mismatches:
                ok = False
                bad = {k: ann[k] for k in mismatches}
                lines.append(f"t={t} {side}: 原值不符 {mismatches} "
                             f"样例={bad} 仿真={orig}")
            if ann["light"] != derived:
                ok = False
                lines.append(f"t={t} {side}: 灯标注不符 标注={ann['light']} "
                             f"规则推导={derived} (phase={orig['phase']})")
            lines.append(
                f"t={t:>2} {side:<4} 原值: {orig['phase']:<10} {orig['latch']:<9} "
                f"open={orig['open']!s:<5} dP={orig['delta_p']:>5.1f} | "
                f"标注灯={ann['light']:<6} 推导={derived:<6} "
                f"{'OK' if not mismatches and ann['light'] == derived else 'MISMATCH'}")
    return ok, lines
