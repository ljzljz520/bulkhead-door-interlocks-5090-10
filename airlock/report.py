"""阶段日志与状态灯的格式化输出。"""
from __future__ import annotations

from .model import Side
from .sim import AirlockSim


def _cell(d: dict) -> str:
    latch = "REL" if d["latch"] == "RELEASED" else "LAT"
    leaf = "open" if d["open"] else "shut"
    return f"{d['phase']:<10} {latch} {leaf} {d['light']:<6} dP={d['delta_p']:>5.1f}"


def format_entry(entry: dict) -> str:
    f, a = entry["doors"]["fore"], entry["doors"]["aft"]
    line = (f"t={entry['tick']:>2} vest={entry['pressure']['vest']:>6.1f} | "
            f"F[{_cell(f)}] | A[{_cell(a)}]")
    if entry["events"]:
        line += " | " + "; ".join(entry["events"])
    return line


def print_log(sim: AirlockSim) -> None:
    print(f"{'':>5}压力: fore={sim.pressures['fore']:.1f} "
          f"aft={sim.pressures['aft']:.1f} (kPa, 当前值)")
    for entry in sim.log:
        print(format_entry(entry))
    if sim.violations:
        print("!! 联锁违例:")
        for v in sim.violations:
            print(f"   {v}")
    else:
        print("联锁校验通过：全程无双门同开、无门闩异常、无舱压凭空跳变。")


def light_board(sim: AirlockSim) -> str:
    lines = []
    for side, label in ((Side.FORE, "前舱门"), (Side.AFT, "后舱门")):
        view = sim._door_view(side)
        lines.append(f"  {label} {side.value:<4}: [{view['light']:<6}] "
                     f"{view['phase']:<10} 闩={view['latch']:<9} "
                     f"ΔP={view['delta_p']:.1f}kPa 授权={view['authority']}")
    holder = sim.permit.holder.value if sim.permit.holder is not None else "空闲"
    lines.append(f"  通行许可(两门共享): {holder}")
    lines.append(f"  前室压力: {sim.pressures['vest']:.1f} kPa "
                 f"(前舱 {sim.pressures['fore']:.1f} / 后舱 {sim.pressures['aft']:.1f})")
    return "\n".join(lines)
