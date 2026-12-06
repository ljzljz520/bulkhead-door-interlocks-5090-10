"""重复确认 / 共享通行许可 / 工程重开 的专项回归。

覆盖任务要点：
  - 重复确认（双击）不造成双开、不永久占用，与正常单击逐拍等价；
  - 两门共享一张通行许可，锁住一边后另一边才能获取并消费许可；
  - 均压中途换岗：重复确认与正常单击分别回放，流程继续且许可不串；
  - 交接班与开门请求同拍时，"两门不同时处于开启状态"仍成立；
  - 新建工程与重开的旧工程在协作舱触发相同操作，两门状态灯逐拍一致。
"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from airlock.commands import ABORT, OPEN, TRANSFER
from airlock.model import ACTIVE_PHASES, Phase, Side
from airlock.permits import TransitPermit
from airlock.projects import (build_project, load_project, open_project,
                              reopen_matches, save_project)
from airlock.replay import verify_replay
from airlock.scenarios import SCENARIOS
from airlock.sim import AirlockSim, SimConfig


class TestTransitPermit(unittest.TestCase):
    """共享通行许可的基本占用语义。"""

    def test_single_holder_and_release(self):
        permit = TransitPermit()
        self.assertTrue(permit.is_free)
        self.assertTrue(permit.acquire(Side.FORE))
        self.assertFalse(permit.acquire(Side.AFT))   # 一边锁住，另一边拿不到
        self.assertTrue(permit.held_by(Side.FORE))
        self.assertFalse(permit.release(Side.AFT))   # 非持有方不能释放
        self.assertTrue(permit.release(Side.FORE))
        self.assertTrue(permit.is_free)
        self.assertTrue(permit.acquire(Side.AFT))    # 释放后另一侧才可消费

    def test_permit_tracks_full_cycle(self):
        sim = AirlockSim()
        sim.issue(OPEN, Side.FORE, "P1")
        sim.step()
        self.assertIs(sim.permit.holder, Side.FORE)  # 均压启动即占用
        sim.run_until(20)
        # 循环完成回到密封，许可必须释放，否则另一扇门会永久卡死
        self.assertEqual(sim.doors[Side.FORE].phase, Phase.SEALED)
        self.assertTrue(sim.permit.is_free)


class TestDuplicateConfirmation(unittest.TestCase):
    """重复确认造成双开的定位与幂等修正。"""

    def test_duplicate_open_is_idempotent(self):
        sim, notes = SCENARIOS["duplicate_confirmation"][0]()
        self.assertTrue(notes[0].endswith("True"))     # 与单击逐拍哈希一致
        self.assertEqual(sim.violations, [])
        for e in sim.log:
            self.assertFalse(
                e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"])

    def test_repeated_open_never_starts_second_cycle(self):
        sim = AirlockSim()
        for _ in range(3):                              # 三连重复确认
            sim.issue(OPEN, Side.FORE, "P1")
        sim.run(6)
        fore_starts = sum(
            "均压开始" in ev for e in sim.log for ev in e["events"]
            if ev.startswith("fore"))
        self.assertEqual(fore_starts, 1)                # 只启动一条均压流程
        self.assertEqual(sim.violations, [])

    def test_permit_blocks_other_door_until_released(self):
        sim = AirlockSim()
        sim.issue(OPEN, Side.FORE, "P1")
        sim.run_until(2)                                 # 前舱门均压中、持许可
        sim.issue(OPEN, Side.AFT, "P2")                 # 后舱门请求只能排队
        sim.step()
        self.assertEqual(sim.doors[Side.AFT].phase, Phase.REQUESTED)
        self.assertIs(sim.permit.holder, Side.FORE)
        # 一直到前舱门循环完成释放许可，后舱门才启动均压
        sim.run_until(21)
        self.assertEqual(sim.doors[Side.AFT].phase, Phase.EQUALIZING)
        self.assertIs(sim.permit.holder, Side.AFT)
        sim.run_until(36)
        self.assertTrue(sim.permit.is_free)
        self.assertEqual(sim.violations, [])


class TestHandoffMidEqualization(unittest.TestCase):
    """均压中途交换操作员，分别回放重复确认与正常单击。"""

    def _handoff_midway(self, duplicate: bool) -> AirlockSim:
        sim = AirlockSim()
        sim.issue(OPEN, Side.FORE, "P1")
        sim.run_until(3)                                 # EQUALIZING 中途换岗
        self.assertEqual(sim.doors[Side.FORE].phase, Phase.EQUALIZING)
        sim.issue(TRANSFER, Side.FORE, "P1", args=("P2",))
        sim.issue(OPEN, Side.FORE, "P2")                # 新操作员单击
        if duplicate:
            sim.issue(OPEN, Side.FORE, "P2")            # 再来一次重复确认
        sim.run(20)
        return sim

    def test_handoff_keeps_cycle_and_permit(self):
        for duplicate in (False, True):
            sim = self._handoff_midway(duplicate)
            self.assertEqual(sim.violations, [], f"duplicate={duplicate}")
            # 换岗不打断流程，门仍完成开启并最终释放许可
            self.assertIn(Phase.OPEN,
                          {e["doors"]["fore"]["phase"] for e in sim.log})
            self.assertTrue(sim.permit.is_free)

    def test_single_vs_duplicate_equivalent_after_handoff(self):
        single = self._handoff_midway(False)
        doubled = self._handoff_midway(True)
        self.assertEqual([e["hash"] for e in single.log],
                         [e["hash"] for e in doubled.log])
        ok, diverge = verify_replay(doubled)
        self.assertTrue(ok, f"回放分叉于 t{diverge}")


class TestSameTickHandoffRequest(unittest.TestCase):
    """最易漏条件：交接班与开门请求同拍。"""

    def test_never_both_open_when_handoff_matches_request_tick(self):
        sim, notes = SCENARIOS["same_tick_handoff_and_request"][0]()
        for e in sim.log:
            self.assertFalse(
                e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"],
                f"t{e['tick']} 两门同时开启")
        self.assertIn("无（满足联锁）", notes[-1])
        # 许可任一时刻最多一侧持有，活动门必持许可
        for e in sim.log:
            active_holders = [
                s for s in ("fore", "aft")
                if Phase(e["doors"][s]["phase"]) in ACTIVE_PHASES]
            if active_holders:
                self.assertEqual(e["permit_holder"], active_holders[0])
                self.assertEqual(len(active_holders), 1)


class TestProjectPersistence(unittest.TestCase):
    """新建工程与重开的旧工程触发相同操作。"""

    def test_save_then_reopen_matches_tick_by_tick(self):
        for name in SCENARIOS:
            sim, _ = SCENARIOS[name][0]()
            with tempfile.TemporaryDirectory() as d:
                path = Path(d) / f"{name}.json"
                save_project(path, build_project(sim, title=name))
                rebuilt = open_project(path)
                self.assertEqual(
                    [e["hash"] for e in sim.log],
                    [e["hash"] for e in rebuilt.log],
                    f"{name}: 重开工程状态分叉")
                # 两门状态灯逐拍一致
                self.assertEqual(
                    [(e["doors"]["fore"]["light"],
                      e["doors"]["aft"]["light"]) for e in sim.log],
                    [(e["doors"]["fore"]["light"],
                      e["doors"]["aft"]["light"]) for e in rebuilt.log])
                ok, diverge = reopen_matches(sim, path)
                self.assertTrue(ok, f"{name}: 重开核对分叉 t{diverge}")

    def test_project_inputs_are_editable_and_replayable(self):
        sim, _ = SCENARIOS["duplicate_confirmation"][0]()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "proj.json"
            save_project(path, build_project(sim, title="duplicate_confirmation"))
            data = json.loads(path.read_text(encoding="utf-8"))
            # 可编辑输入：操作步骤与参数都是普通 JSON 字段
            self.assertIn("commands", data)
            self.assertTrue(all(
                {"tick", "delay", "kind", "door", "issuer"} <= set(row)
                for row in data["commands"]))
            # 手工删掉一条重复 open 后，工程仍可重开且不双开
            data["commands"].pop(1)
            path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            edited = open_project(path)
            self.assertEqual(edited.violations, [])
            for e in edited.log:
                self.assertFalse(
                    e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"])

    def test_reopen_rejects_unknown_fields(self):
        sim, _ = SCENARIOS["vestibule_demo"][0]()
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "bad.json"
            project = build_project(sim)
            project["config"]["bogus"] = 1
            save_project(path, project)
            with self.assertRaises(ValueError):
                open_project(path)


class TestInterlockFailureBranches(unittest.TestCase):
    """舱门联锁出错分支：拒绝路径不得污染占用状态或造成永久卡门。"""

    def test_unauthorized_open_does_not_touch_permit(self):
        sim = AirlockSim()
        sim.issue(OPEN, Side.FORE, "P2")   # 前舱门授权是 P1
        sim.step()
        self.assertEqual(sim.doors[Side.FORE].phase, Phase.SEALED)
        self.assertTrue(sim.permit.is_free)
        self.assertIn("非本门授权者", ";".join(sim.log[0]["events"]))

    def test_abort_releases_permit_and_allows_other_door(self):
        sim = AirlockSim()
        sim.issue(OPEN, Side.AFT, "P2")
        sim.run_until(2)                    # EQUALIZING，持许可
        self.assertIs(sim.permit.holder, Side.AFT)
        sim.issue(ABORT, Side.AFT, "P2")
        sim.issue(OPEN, Side.FORE, "P1")   # 同拍请求另一扇门
        sim.run(6)
        self.assertEqual(sim.doors[Side.AFT].phase, Phase.SEALED)
        # 中止复位释放许可后，前舱门才能启动，绝不双开
        self.assertIs(sim.permit.holder, Side.FORE)
        for e in sim.log:
            self.assertFalse(
                e["doors"]["fore"]["open"] and e["doors"]["aft"]["open"])
        self.assertEqual(sim.violations, [])

    def test_request_kept_when_permit_held_then_consumed_after_release(self):
        sim = AirlockSim()
        sim.issue(OPEN, Side.FORE, "P1")
        sim.run_until(4)
        sim.issue(OPEN, Side.AFT, "P2")    # 许可被前舱门持有，只能 REQUESTED
        sim.run_until(18)
        self.assertEqual(sim.doors[Side.AFT].phase, Phase.REQUESTED)
        self.assertIs(sim.permit.holder, Side.FORE)
        sim.run_until(21)                  # 前舱密封释放，后舱消费许可
        self.assertEqual(sim.doors[Side.AFT].phase, Phase.EQUALIZING)
        self.assertIs(sim.permit.holder, Side.AFT)
        self.assertEqual(sim.violations, [])

    def test_commander_abort_then_cycle_completes(self):
        sim = AirlockSim(SimConfig(commander="P9"))
        sim.issue(OPEN, Side.FORE, "P1")
        sim.run_until(2)
        sim.issue(ABORT, Side.FORE, "P9")  # 指挥员可中止任一门
        sim.run(5)
        self.assertTrue(sim.permit.is_free)
        self.assertEqual(sim.doors[Side.FORE].phase, Phase.SEALED)
        sim.issue(OPEN, Side.FORE, "P1")   # 复位后可重新走完整循环
        sim.run(20)
        self.assertIn(Phase.OPEN,
                      {e["doors"]["fore"]["phase"] for e in sim.log})
        self.assertEqual(sim.violations, [])


if __name__ == "__main__":
    unittest.main()
