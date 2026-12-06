"""可玩关卡：带前室的双闸舱。

目标：先完成前舱门循环，再完成后舱门循环（船员从前舱经前室到后舱）。
玩家用两门状态灯复盘每一拍的联锁结算。
"""
from __future__ import annotations

from .commands import ABORT, CANCEL, OPEN, TRANSFER
from .model import Side
from .projects import build_project, save_project
from .report import format_entry, light_board
from .sim import AirlockSim

INTRO = """=== 船员协作舱：带前室的双闸舱 ===
目标：先完成前舱门(fore)循环，再完成后舱门(aft)循环。
指令：
  open fore|aft        以当前授权者身份请求开门
  cancel fore|aft      取消待处理请求（仅均压未开始时有效）
  abort fore|aft       中止均压（安全复位，不跳过均压）
  transfer fore|aft P  把门的授权移交给玩家 P（如 P2）
  tick [n]             推进 n 拍（默认 1）
  lights               查看两门状态灯
  save <路径>          把可编辑输入与操作步骤存为工程（可 open-project 重开）
  review               复盘全部阶段日志
  quit                 退出
"""

HELP = INTRO[INTRO.index("指令"):]


def _goal_status(sim: AirlockSim) -> tuple[bool, bool]:
    fore_done = aft_done = False
    for e in sim.log:
        for ev in e["events"]:
            if "循环完成" in ev:
                if ev.startswith("fore"):
                    fore_done = True
                elif ev.startswith("aft") and fore_done:
                    aft_done = True
    return fore_done, aft_done


def play() -> None:
    sim = AirlockSim()
    print(INTRO)
    print(light_board(sim))
    while True:
        fore_done, aft_done = _goal_status(sim)
        if fore_done and aft_done:
            print(f"\n*** LEVEL COMPLETE：两循环按序完成，共 {sim.tick} 拍，"
                  f"违例 {len(sim.violations)} 起。可用 review 复盘。 ***")
        try:
            line = input(f"\n[t={sim.tick} fore={'✓' if fore_done else '·'} "
                         f"aft={'✓' if aft_done else '·'}] 指令> ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\n离开协作舱。")
            return
        if not line:
            continue
        parts = line.split()
        cmd = parts[0].lower()

        if cmd in ("quit", "q"):
            return
        if cmd in ("help", "h", "?"):
            print(HELP)
            continue
        if cmd == "lights":
            print(light_board(sim))
            continue
        if cmd == "save":
            if len(parts) != 2:
                print("用法：save <工程路径.json>")
                continue
            project = build_project(sim, title="play_session",
                                    description="船员协作舱可玩关卡操作步骤")
            out = save_project(parts[1], project)
            print(f"已保存工程：{out}（{len(project['commands'])} 步操作，"
                  f"horizon={project['horizon']} 拍）。可用 "
                  f"python -m airlock open-project {out} 重开。")
            continue
        if cmd == "review":
            for e in sim.log:
                print(format_entry(e))
            continue
        if cmd in ("tick", "t"):
            n = int(parts[1]) if len(parts) > 1 else 1
            for _ in range(max(1, n)):
                print(format_entry(sim.step()))
            print(light_board(sim))
            continue

        side = None
        if len(parts) >= 2 and parts[1] in ("fore", "aft"):
            side = Side(parts[1])
        if cmd == "open" and side:
            door = sim.doors[side]
            sim.issue(OPEN, side, door.authority)
            print(f"已登记：{side.value} 开门请求（授权者 {door.authority}），"
                  f"tick 后结算。")
        elif cmd == "cancel" and side:
            door = sim.doors[side]
            sim.issue(CANCEL, side, door.authority)
            print(f"已登记：取消 {side.value} 待处理请求。")
        elif cmd == "abort" and side:
            door = sim.doors[side]
            sim.issue(ABORT, side, door.authority)
            print(f"已登记：中止 {side.value} 均压（走安全复位）。")
        elif cmd == "transfer" and side and len(parts) == 3:
            door = sim.doors[side]
            sim.issue(TRANSFER, side, door.authority, args=(parts[2],))
            print(f"已登记：{side.value} 授权 {door.authority} -> {parts[2]}。")
        else:
            print("未知指令，输入 help 查看。")
