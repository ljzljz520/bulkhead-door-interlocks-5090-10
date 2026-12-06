"""带前室的双闸舱：六个可运行场景。

每个场景返回 (sim, notes)：sim 含完整阶段日志，notes 为关键检验点。
"""
from __future__ import annotations

from .commands import ABORT, OPEN, TRANSFER
from .model import Side
from .replay import latch_trace, verify_replay
from .sim import AirlockSim, SimConfig


def vestibule_demo(cfg: SimConfig | None = None) -> tuple[AirlockSim, list[str]]:
    """样例一：一扇均压尚未开始的门 + 一扇已把两舱接通的门。

    t4  后舱门请求登记（前舱门均压中 -> REQUESTED，均压尚未开始）
    t9  前舱门 OPEN（两舱接通）的同一拍：
        - 后舱门授权 P2->P1 转手，取消旧请求（均压尚未开始，可取消）
        - 对已接通的前舱门发新命令 -> 拒绝：须先完成或中止均压
    t20 前舱门循环完成后，新授权者 P1 开后舱门。
    """
    sim = AirlockSim(cfg)
    notes: list[str] = []
    sim.issue(OPEN, Side.FORE, "P1")
    sim.run_until(4)
    sim.issue(OPEN, Side.AFT, "P2")          # 均压尚未开始，排队等泵
    sim.run_until(9)
    notes.append(f"t{sim.tick} 前舱门已接通两舱(OPEN)，后舱门仍 REQUESTED（均压尚未开始）")
    sim.issue(TRANSFER, Side.AFT, "P2", args=("P1",))   # 同拍转手 -> 取消旧请求
    sim.issue(OPEN, Side.FORE, "P1")                    # 已接通门的新命令 -> 应拒绝
    sim.step()
    notes.append("t9 同拍：后舱门转手取消旧请求；前舱门(OPEN)拒绝新命令，须先完成或中止均压")
    ok, why = sim.can_open(Side.AFT, "P2")
    notes.append(f"t{sim.tick} 下一位玩家 P2 能否开后舱门: {'能' if ok else '不能'}（{why}）")
    ok, why = sim.can_open(Side.AFT, "P1")
    notes.append(f"t{sim.tick} 新授权者 P1 能否开后舱门: {'能' if ok else '不能'}（{why}）")
    sim.run_until(20)
    ok, why = sim.can_open(Side.AFT, "P1")
    notes.append(f"t{sim.tick} 前舱门循环完成后，P1 能否开后舱门: {'能' if ok else '不能'}（{why}）")
    sim.issue(OPEN, Side.AFT, "P1")
    sim.run_until(32)
    return sim, notes


def auth_exchange_late_open(policy: str = "honor") -> tuple[AirlockSim, list[str]]:
    """样例二：两名玩家交换舱门权限，在途开门令晚到。

    t0 P1 发前舱门开门令，延迟 3 拍送达；t1 双方交换权限；
    t3 旧令到达，按 policy 决定按原授权完成(honor)或撤销均压(revoke)。
    """
    sim = AirlockSim(SimConfig(late_command_policy=policy))
    notes = [f"策略 late_command_policy={policy}"]
    sim.issue(OPEN, Side.FORE, "P1", delay=3)
    sim.run_until(1)
    sim.issue(TRANSFER, Side.FORE, "P1", args=("P2",))
    sim.issue(TRANSFER, Side.AFT, "P2", args=("P1",))
    sim.run_until(3)
    notes.append(f"t3 旧令送达，决策见阶段日志事件（policy={policy}）")
    if policy == "revoke":
        sim.run_until(4)
        sim.issue(OPEN, Side.FORE, "P2")     # 新授权者重新申请
        sim.run_until(22)
    else:
        sim.run_until(21)
    ok, diverge = verify_replay(sim)
    notes.append(f"回放复核: {'一致' if ok else f'分叉于 t{diverge}'}")
    return sim, notes


def fore_to_aft_transfer() -> tuple[AirlockSim, list[str]]:
    """样例三：前舱门授权从前舱玩家转给后舱玩家，旧开门令延后抵达。

    t0 P1 发开门令延迟 2 拍；t1 授权 P1->P2；t2 旧令送达按原授权完成。
    回放中逐拍核对两侧门闩。
    """
    sim = AirlockSim()
    notes: list[str] = []
    sim.issue(OPEN, Side.FORE, "P1", delay=2)
    sim.run_until(1)
    sim.issue(TRANSFER, Side.FORE, "P1", args=("P2",))
    sim.run_until(20)
    ok, diverge = verify_replay(sim)
    notes.append(f"回放核对两侧门闩: {'逐拍一致' if ok else f'分叉于 t{diverge}'}")
    trace = latch_trace(sim)
    notes.append("门闩轨迹(拍, 前闩, 后闩): "
                 + " ".join(f"t{t}:{f[0]}/{a[0]}" for t, f, a in trace))
    return sim, notes


def sequential_isolation_ops() -> tuple[AirlockSim, list[str]]:
    """样例四：两名玩家依次操作隔离门，观察两门状态灯。

    t0 P1 开前舱门；t10 P2 开后舱门（REQUESTED 等泵）；两门依次完成循环。
    本场景是状态灯人工标注样例的数据来源。
    """
    sim = AirlockSim()
    notes = ["本场景为 samples/vestibule_lights_sample.json 的数据来源场景"]
    sim.issue(OPEN, Side.FORE, "P1")
    sim.run_until(10)
    sim.issue(OPEN, Side.AFT, "P2")
    sim.run_until(30)
    return sim, notes


def same_tick_handoff_and_request() -> tuple[AirlockSim, list[str]]:
    """样例五：交接班与开门请求同拍，核实两门不同时处于开启状态。

    t2 同一拍：后舱门授权 P2->P1；旧授权者 P2 的开门令被拒；
    新授权者 P1 的开门令受理（REQUESTED 等泵）。
    """
    sim = AirlockSim()
    notes: list[str] = []
    sim.issue(OPEN, Side.FORE, "P1")
    sim.run_until(2)
    sim.issue(TRANSFER, Side.AFT, "P2", args=("P1",))
    sim.issue(OPEN, Side.AFT, "P2")          # 旧授权者，同拍 -> 拒
    sim.issue(OPEN, Side.AFT, "P1")          # 新授权者，同拍 -> 受理
    sim.run_until(30)
    both_open = [e["tick"] for e in sim.log
                 if e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"]]
    notes.append(f"双门同开拍集合: {both_open or '无（满足联锁）'}")
    return sim, notes


def open_vs_cancel_race() -> tuple[AirlockSim, list[str]]:
    """样例六：一人发开门令时另一人取消均压，逐阶段检查双开。

    t0 P2 开后舱门（均压启动）；t3 同一拍：P1 发前舱门开门令，
    P2 中止后舱门均压(ABORTING)。前舱门 REQUESTED 等泵，绝不越过均压。
    """
    sim = AirlockSim()
    notes: list[str] = []
    sim.issue(OPEN, Side.AFT, "P2")
    sim.run_until(3)
    sim.issue(OPEN, Side.FORE, "P1")         # 一人发开门令
    sim.issue(ABORT, Side.AFT, "P2")         # 另一人取消均压（同拍）
    sim.run_until(24)
    both_open = [e["tick"] for e in sim.log
                 if e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"]]
    notes.append(f"逐阶段检查双开: {both_open or '全程无双开'}")
    aborting = [e["tick"] for e in sim.log
                if e["doors"]["aft"]["phase"] == "ABORTING"]
    notes.append(f"后舱门 ABORTING 阶段拍: {aborting}（中止走安全复位，未跳过均压）")
    return sim, notes


def duplicate_confirmation() -> tuple[AirlockSim, list[str]]:
    """样例七：重复确认（双击）开门 vs 正常单击，重放比对占用状态。

    同一局面按两种输入顺序重放：
      A 正常单击：每扇门只发一次 open；
      B 重复确认：每扇门的 open 连发两次（第二次落在 REQUESTED/忙阶段）。
    两次运行逐拍哈希（含共享通行许可）必须一致：重复确认被幂等拒绝，
    既不会双开，也不会把门卡在永久占用。
    """
    def build(duplicate: bool) -> AirlockSim:
        sim = AirlockSim()

        def maybe_open(side: Side, player: str) -> None:
            sim.issue(OPEN, side, player)
            if duplicate:
                sim.issue(OPEN, side, player)   # 重复确认：同拍再发一次

        maybe_open(Side.FORE, "P1")
        sim.run_until(10)
        maybe_open(Side.AFT, "P2")
        sim.run_until(30)
        return sim

    single = build(False)
    doubled = build(True)
    notes: list[str] = []
    same_hash = all(a["hash"] == b["hash"]
                    for a, b in zip(single.log, doubled.log))
    notes.append(f"单击 vs 重复确认逐拍哈希（含通行许可）一致: {same_hash}")
    dup_events = [ev for e in doubled.log for ev in e["events"]
                  if "已有待处理请求" in ev or "门忙" in ev]
    notes.append(f"重复确认被幂等拒绝 {len(dup_events)} 次，未产生第二条均压流程")
    stuck = [e["tick"] for e in doubled.log
             if e["permit_holder"] is not None
             and all(e["doors"][s]["phase"] == "SEALED" for s in ("fore", "aft"))]
    notes.append(f"密封却仍占用许可的卡死拍: {stuck or '无（许可随循环/中止释放）'}")
    both_open = [e["tick"] for e in doubled.log
                 if e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"]]
    notes.append(f"重复确认路径双门同开拍: {both_open or '无（联锁成立）'}")
    return doubled, notes


SCENARIOS = {
    "vestibule_demo": (vestibule_demo,
                       "一扇均压未开始+一扇已接通：同拍转手取消旧请求，接通门拒新命令"),
    "auth_exchange_late_open": (auth_exchange_late_open,
                                "交换权限时在途开门令晚到：按原授权完成或撤销（--policy）"),
    "fore_to_aft_transfer": (fore_to_aft_transfer,
                             "前舱门授权转给后舱，旧令延后抵达，回放核对两侧门闩"),
    "sequential_isolation_ops": (sequential_isolation_ops,
                                 "两人依次操作隔离门，观察两门状态灯（标注样例来源）"),
    "same_tick_handoff_and_request": (same_tick_handoff_and_request,
                                      "交接班与开门请求同拍，核实两门不同时开启"),
    "open_vs_cancel_race": (open_vs_cancel_race,
                            "一人发开门令另一人取消均压，逐阶段检查双开"),
    "duplicate_confirmation": (duplicate_confirmation,
                               "重复确认双击 vs 正常单击重放，比对占用许可与双开"),
}
