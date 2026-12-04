"""舱门联锁回归用例：覆盖带前室的双闸舱。

运行：python -m unittest discover -s tests -v
"""
from __future__ import annotations

import unittest

from airlock.commands import ABORT, CANCEL, OPEN, TRANSFER
from airlock.lights import LIGHT_RULE, derive_light
from airlock.model import ACTIVE_PHASES, Phase, Side
from airlock.replay import latch_trace, replay, verify_replay
from airlock.sampledata import DEFAULT_SAMPLE, load_sample, verify_sample
from airlock.scenarios import SCENARIOS, sequential_isolation_ops
from airlock.sim import AirlockSim, SimConfig


def run_all_scenarios():
    return {name: fn() for name, (fn, _) in SCENARIOS.items()}


class TestInterlockInvariants(unittest.TestCase):
    """双门按气闸阶段互锁的通用不变量。"""

    @classmethod
    def setUpClass(cls):
        cls.results = run_all_scenarios()

    def test_no_violations_any_scenario(self):
        for name, (sim, _) in self.results.items():
            self.assertEqual(sim.violations, [], f"{name}: {sim.violations}")

    def test_never_both_doors_open(self):
        for name, (sim, _) in self.results.items():
            for e in sim.log:
                self.assertFalse(
                    e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"],
                    f"{name} t{e['tick']}: 双门同时开启")

    def test_never_both_latches_released(self):
        for name, (sim, _) in self.results.items():
            for e in sim.log:
                self.assertFalse(
                    e["doors"]["fore"]["latch"] == "RELEASED"
                    and e["doors"]["aft"]["latch"] == "RELEASED",
                    f"{name} t{e['tick']}: 双门闩同时释放")

    def test_single_active_cycle(self):
        for name, (sim, _) in self.results.items():
            active = {p.value for p in ACTIVE_PHASES}
            for e in sim.log:
                n = sum(e["doors"][s]["phase"] in active for s in ("fore", "aft"))
                self.assertLessEqual(n, 1, f"{name} t{e['tick']}: 多门同处活动阶段")

    def test_pressure_continuity(self):
        """舱压不得凭空跳变：前室每拍变化不超过泵速+开门容差。"""
        for name, (sim, _) in self.results.items():
            limit = sim.cfg.pump_rate + sim.cfg.equalized_threshold + 1e-6
            prev = sim.cfg.vestibule_rest
            for e in sim.log:
                v = e["pressure"]["vest"]
                self.assertLessEqual(abs(v - prev), limit,
                                     f"{name} t{e['tick']}: 前室压力跳变")
                prev = v

    def test_latch_only_released_after_equalized(self):
        """门闩释放只能出现在均压达标之后的阶段。"""
        allowed = {"UNLATCHED", "OPEN", "CLOSING", "ABORTING"}
        for name, (sim, _) in self.results.items():
            for e in sim.log:
                for s in ("fore", "aft"):
                    d = e["doors"][s]
                    if d["latch"] == "RELEASED":
                        self.assertIn(d["phase"], allowed,
                                      f"{name} t{e['tick']} {s}: 未均压先解锁")

    def test_open_requires_small_delta_p(self):
        for name, (sim, _) in self.results.items():
            thr = sim.cfg.equalized_threshold + 1e-6
            for e in sim.log:
                for s in ("fore", "aft"):
                    d = e["doors"][s]
                    if d["open"]:
                        self.assertLessEqual(d["delta_p"], thr,
                                             f"{name} t{e['tick']} {s}: 带压开门")


class TestHandoffRules(unittest.TestCase):
    """权限转手与在途指令。"""

    def test_same_tick_handoff_cancels_pending_request(self):
        """均压尚未开始的门：同拍转手可取消旧请求。"""
        sim, _ = SCENARIOS["vestibule_demo"][0]()
        t9 = sim.log[9]
        self.assertIn("同拍转手，取消旧请求", ";".join(t9["events"]))
        self.assertEqual(t9["doors"]["aft"]["phase"], "SEALED")
        # 取消后后舱门从未进入均压
        for e in sim.log[:10]:
            self.assertNotEqual(e["doors"]["aft"]["phase"], "EQUALIZING")

    def test_connected_door_rejects_new_commands(self):
        """已接通两舱的门：须先完成或中止均压再受理新命令。"""
        sim, _ = SCENARIOS["vestibule_demo"][0]()
        events9 = ";".join(sim.log[9]["events"])
        self.assertIn("门忙", events9)
        self.assertIn("须先完成或中止均压", events9)
        # 前舱门未被新命令打断，走完 OPEN 全程
        phases = [e["doors"]["fore"]["phase"] for e in sim.log]
        self.assertIn("OPEN", phases)
        self.assertEqual(phases[19], "SEALED")

    def test_late_command_honored_per_original_authorization(self):
        sim, _ = SCENARIOS["auth_exchange_late_open"][0](policy="honor")
        events3 = ";".join(sim.log[3]["events"])
        self.assertIn("按原授权完成", events3)
        self.assertIn("OPEN", [e["doors"]["fore"]["phase"] for e in sim.log])

    def test_late_command_revoked_on_handoff(self):
        sim, _ = SCENARIOS["auth_exchange_late_open"][0](policy="revoke")
        events3 = ";".join(sim.log[3]["events"])
        self.assertIn("撤销均压请求", events3)
        # 旧令被撤销后，前舱门直到新授权者重新申请才启动
        self.assertEqual(sim.log[3]["doors"]["fore"]["phase"], "SEALED")
        self.assertEqual(sim.log[4]["doors"]["fore"]["phase"], "EQUALIZING")

    def test_transfer_requires_authority(self):
        sim = AirlockSim()
        sim.issue(TRANSFER, Side.FORE, "P9", args=("P2",))
        sim.step()
        self.assertIn("只有当前授权者/指挥员可移交", ";".join(sim.log[0]["events"]))
        self.assertEqual(sim.doors[Side.FORE].authority, "P1")

    def test_same_tick_handoff_settles_old_and_new_authority(self):
        """交接班与开门请求同拍：旧授权者被拒，新授权者受理，双门不同时开。"""
        sim, notes = SCENARIOS["same_tick_handoff_and_request"][0]()
        events2 = ";".join(sim.log[2]["events"])
        self.assertIn("非本门授权者", events2)               # 旧授权者 P2 被拒
        self.assertIn("accept 开门请求 aft by P1", events2)  # 新授权者 P1 受理
        self.assertIn("无（满足联锁）", notes[-1])

    def test_cancel_only_before_equalization(self):
        """换岗或取消不得跳过均压：均压启动后 cancel 无效，只能 abort。"""
        sim = AirlockSim()
        sim.issue(OPEN, Side.FORE, "P1")
        sim.run_until(2)  # EQUALIZING
        sim.issue(CANCEL, Side.FORE, "P1")
        sim.step()
        self.assertIn("不得跳过均压", ";".join(sim.log[2]["events"]))
        self.assertEqual(sim.doors[Side.FORE].phase, Phase.EQUALIZING)


class TestReplay(unittest.TestCase):
    """回放复核。"""

    def test_replay_deterministic_all_scenarios(self):
        for name, (fn, _) in SCENARIOS.items():
            sim, _ = fn()
            ok, diverge = verify_replay(sim)
            self.assertTrue(ok, f"{name}: 回放分叉于 t{diverge}")

    def test_latch_trace_matches_on_replay(self):
        """授权前舱转后舱、旧令延后抵达：回放中两侧门闩逐拍一致。"""
        sim, _ = SCENARIOS["fore_to_aft_transfer"][0]()
        clone = replay(sim.cfg, sim.issued, len(sim.log))
        self.assertEqual(latch_trace(sim), latch_trace(clone))
        # 前闩确实释放过、后闩全程锁紧
        fore_latches = {f for _, f, _ in latch_trace(sim)}
        aft_latches = {a for _, _, a in latch_trace(sim)}
        self.assertEqual(fore_latches, {"ENGAGED", "RELEASED"})
        self.assertEqual(aft_latches, {"ENGAGED"})


class TestRaceAndAbort(unittest.TestCase):
    """开门令与取消均压的竞态。"""

    def test_open_vs_cancel_race_no_double_open(self):
        sim, notes = SCENARIOS["open_vs_cancel_race"][0]()
        self.assertEqual(sim.violations, [])
        self.assertIn("全程无双开", notes[0])

    def test_abort_goes_through_aborting_without_pressure_jump(self):
        sim, _ = SCENARIOS["open_vs_cancel_race"][0]()
        phases = [e["doors"]["aft"]["phase"] for e in sim.log]
        self.assertIn("ABORTING", phases)
        # 中止后回到密封，且前室压力单调回落无跳变
        idx = phases.index("ABORTING")
        vest = [sim.log[i]["pressure"]["vest"] for i in range(idx, idx + 3)]
        self.assertEqual(vest, sorted(vest, reverse=True))
        self.assertEqual(sim.log[idx + 2]["doors"]["aft"]["phase"], "SEALED")

    def test_requested_waits_for_pump(self):
        """单泵互锁：另一门活动时，请求保持 REQUESTED 不启动均压。"""
        sim, _ = SCENARIOS["open_vs_cancel_race"][0]()
        self.assertEqual(sim.log[3]["doors"]["fore"]["phase"], "REQUESTED")
        self.assertEqual(sim.log[4]["doors"]["fore"]["phase"], "REQUESTED")
        self.assertEqual(sim.log[5]["doors"]["fore"]["phase"], "EQUALIZING")


class TestLightsSample(unittest.TestCase):
    """两门状态灯小样：来源说明与人工标注核对。"""

    def test_sample_matches_simulation(self):
        ok, lines = verify_sample(DEFAULT_SAMPLE)
        self.assertTrue(ok, "\n".join(x for x in lines if "MISMATCH" in x or "不符" in x))

    def test_sample_provenance_fields(self):
        data = load_sample(DEFAULT_SAMPLE)
        src = data["source"]
        self.assertEqual(src["scenario"], "sequential_isolation_ops")
        self.assertEqual(src["package_version"], "1.0.0")
        self.assertEqual(src["light_rule"], LIGHT_RULE)
        self.assertTrue(src["annotated_by"])
        self.assertTrue(src["annotation_date"])
        self.assertIn("verify-sample", src["recheck"])

    def test_light_derivation_rule(self):
        self.assertEqual(derive_light(Phase.SEALED).value, "RED")
        self.assertEqual(derive_light(Phase.UNLATCHED).value, "GREEN")
        self.assertEqual(derive_light(Phase.OPEN).value, "GREEN")
        for p in (Phase.REQUESTED, Phase.EQUALIZING, Phase.EQUALIZED,
                  Phase.CLOSING, Phase.RECOVERING, Phase.ABORTING):
            self.assertEqual(derive_light(p).value, "YELLOW")

    def test_sample_covers_all_three_lights(self):
        data = load_sample(DEFAULT_SAMPLE)
        lights = {d["light"] for row in data["ticks"] for d in row["doors"].values()}
        self.assertEqual(lights, {"RED", "YELLOW", "GREEN"})


class TestSequentialOps(unittest.TestCase):
    """两人依次操作隔离门（标注样例来源场景）。"""

    def test_cycle_order_and_lights(self):
        sim, _ = sequential_isolation_ops()
        fore_open = next(e["tick"] for e in sim.log if e["doors"]["fore"]["open"])
        aft_open = next(e["tick"] for e in sim.log if e["doors"]["aft"]["open"])
        self.assertLess(fore_open, aft_open)
        # 前舱门开启期间后舱门灯非绿
        for e in sim.log:
            if e["doors"]["fore"]["open"]:
                self.assertNotEqual(e["doors"]["aft"]["light"], "GREEN")


if __name__ == "__main__":
    unittest.main()
