"""双闸舱联锁仿真：按拍结算，阶段日志可回放。

每拍结算顺序：
  1. 送达到期指令并按序结算（open/cancel/abort/transfer）
  2. 推进物理（均压泵、门闩、门扇、压力恢复）
  3. 校验联锁不变量，推导状态灯，追加阶段日志

联锁规则：
  - 双门按气闸阶段互锁：任一时刻最多一门处于活动均压流程，双门不会同时开启。
  - 均压未开始(REQUESTED)的请求可取消；同拍移交授权会取消该旧请求。
  - 均压一旦启动(ACTIVE)，必须先完成或中止(ABORTING)再受理新命令，
    禁止直接回退门闩造成舱压凭空跳变。
  - 在途旧令晚到时按 late_command_policy 决定按原授权完成(honor)或撤销(revoke)。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .commands import ABORT, CANCEL, KINDS, OPEN, TRANSFER, Command
from .lights import derive_light
from .model import ACTIVE_PHASES, Door, Latch, Phase, Side
from .permits import TransitPermit


@dataclass
class SimConfig:
    fore_pressure: float = 101.3        # 前舱气压 kPa
    aft_pressure: float = 80.0          # 后舱气压 kPa
    vestibule_rest: float = 50.0        # 前室静置压力 kPa
    pump_rate: float = 8.0              # 前室每拍最大泵压变化 kPa
    equalized_threshold: float = 1.5    # 允许解锁的压差阈值 kPa
    transit_ticks: int = 2              # 门保持开启的拍数
    late_command_policy: str = "honor"  # 在途旧令晚到：honor=按原授权完成 / revoke=撤销
    commander: str | None = "P2"        # 指挥员，可中止任一门的均压


class AirlockSim:
    def __init__(self, config: SimConfig | None = None):
        self.cfg = config or SimConfig()
        self.tick = 0
        self.pressures = {
            "fore": self.cfg.fore_pressure,
            "vest": self.cfg.vestibule_rest,
            "aft": self.cfg.aft_pressure,
        }
        self.doors = {
            Side.FORE: Door(Side.FORE, authority="P1"),
            Side.AFT: Door(Side.AFT, authority="P2"),
        }
        self.queue: list[Command] = []     # 在途指令
        self.issued: list[Command] = []    # 全部已发指令（回放用）
        self.log: list[dict] = []          # 阶段日志
        self.violations: list[str] = []    # 联锁违例记录
        # 两门共享的单张通行许可：占用状态显式化，双开的第二道防线
        self.permit = TransitPermit()
        self._seq = 0

    # ---------------------------------------------------------------- 指令
    def issue(self, kind: str, door: Side, issuer: str,
              args: tuple = (), delay: int = 0) -> Command:
        if kind not in KINDS:
            raise ValueError(f"未知指令: {kind}")
        if kind == TRANSFER and not args:
            raise ValueError("transfer 需要 args=(新授权者,)")
        cmd = Command(seq=self._seq, kind=kind, door=door, issuer=issuer,
                      args=tuple(args), issue_tick=self.tick,
                      deliver_tick=self.tick + delay,
                      generation=self.doors[door].auth_generation)
        self._seq += 1
        self.queue.append(cmd)
        self.issued.append(cmd)
        return cmd

    def can_open(self, side: Side, player: str) -> tuple[bool, str]:
        """下一位玩家此刻能否开门（用于检验策略）。"""
        door = self.doors[side]
        if player != door.authority:
            return False, f"非授权者(当前={door.authority})"
        if door.phase is not Phase.SEALED:
            return False, f"门忙({door.phase.value})，须先完成或中止均压"
        other = self.doors[side.other]
        if other.phase in ACTIVE_PHASES:
            return False, f"另一门流程中({other.phase.value})"
        return True, "可以开门"

    # ---------------------------------------------------------------- 推进
    def step(self) -> dict:
        events: list[str] = []
        due = [c for c in self.queue if c.deliver_tick <= self.tick]
        self.queue = [c for c in self.queue if c.deliver_tick > self.tick]
        for cmd in sorted(due, key=lambda c: c.seq):
            events.extend(self._settle(cmd))
        prev_vest = self.pressures["vest"]
        events.extend(self._physics())
        self._check_invariants(prev_vest)
        entry = {
            "tick": self.tick,
            "pressure": {k: round(v, 6) for k, v in self.pressures.items()},
            "doors": {s.value: self._door_view(s) for s in Side},
            "permit_holder": self.permit.holder.value
            if self.permit.holder is not None else None,
            "events": events,
            "queue": [c.summary() for c in sorted(self.queue, key=lambda c: c.seq)],
            "hash": self._state_hash(),
        }
        self.log.append(entry)
        self.tick += 1
        return entry

    def run(self, ticks: int) -> None:
        for _ in range(ticks):
            self.step()

    def run_until(self, tick: int) -> None:
        while self.tick < tick:
            self.step()

    # ---------------------------------------------------------------- 结算
    def _settle(self, cmd: Command) -> list[str]:
        door = self.doors[cmd.door]
        if cmd.kind == OPEN:
            return self._settle_open(cmd, door)
        if cmd.kind == CANCEL:
            return self._settle_cancel(cmd, door)
        if cmd.kind == ABORT:
            return self._settle_abort(cmd, door)
        return self._settle_transfer(cmd, door)

    def _settle_open(self, cmd: Command, door: Door) -> list[str]:
        stale = cmd.generation != door.auth_generation
        # 真正在途晚到：指令在传输途中授权已转手，按 policy 决定完成或撤销；
        # 同拍竞态（delay=0 与移交同拍结算）不算在途，直接按当前授权判定。
        in_flight_late = stale and cmd.deliver_tick > cmd.issue_tick
        note = None
        if in_flight_late and cmd.issuer != door.authority:
            mark = f"在途旧令晚到(gen {cmd.generation}!=当前{door.auth_generation})"
            if self.cfg.late_command_policy == "revoke":
                return [f"{mark}：撤销均压请求 [revoke]"]
            if door.phase is not Phase.SEALED:
                return [f"reject {cmd.summary()}: 旧授权令晚到且门忙"
                        f"({door.phase.value})，须先完成或中止均压"]
            note = f"{mark}：按原授权完成 [honor]"
        elif cmd.issuer != door.authority:
            return [f"reject {cmd.summary()}: 非本门授权者(当前={door.authority})"]

        if door.phase is Phase.SEALED:
            door.phase = Phase.REQUESTED
            door.requester = cmd.issuer
            door.request_generation = door.auth_generation
            accept = f"accept 开门请求 {cmd.door.value} by {cmd.issuer} -> REQUESTED"
            return [note, accept] if note else [accept]
        if door.phase is Phase.REQUESTED:
            return [f"reject {cmd.summary()}: 已有待处理请求"]
        return [f"reject {cmd.summary()}: 门忙({door.phase.value})，须先完成或中止均压"]

    def _settle_cancel(self, cmd: Command, door: Door) -> list[str]:
        if cmd.issuer not in (door.authority, self.cfg.commander):
            return [f"reject {cmd.summary()}: 无权取消"]
        if door.phase is Phase.REQUESTED:
            door.phase = Phase.SEALED
            door.requester = None
            return [f"{cmd.door.value}: 待处理请求已取消（均压尚未开始）"]
        if door.phase is Phase.SEALED:
            return [f"reject {cmd.summary()}: 无请求可取消"]
        return [f"reject {cmd.summary()}: 均压已启动({door.phase.value})，"
                f"须先完成或中止(abort)，不得跳过均压"]

    def _settle_abort(self, cmd: Command, door: Door) -> list[str]:
        if cmd.issuer not in (door.authority, self.cfg.commander):
            return [f"reject {cmd.summary()}: 无权中止"]
        if door.phase in ACTIVE_PHASES:
            door.phase = Phase.ABORTING
            return [f"{cmd.door.value}: 中止均压，进入安全复位(ABORTING)"]
        return [f"reject {cmd.summary()}: 当前阶段({door.phase.value})无需中止"]

    def _settle_transfer(self, cmd: Command, door: Door) -> list[str]:
        new_auth = cmd.args[0]
        if cmd.issuer not in (door.authority, self.cfg.commander):
            return [f"reject {cmd.summary()}: 只有当前授权者/指挥员可移交"]
        old = door.authority
        door.authority = new_auth
        door.auth_generation += 1
        events = [f"{cmd.door.value}: 授权移交 {old} -> {new_auth} "
                  f"(gen {door.auth_generation})"]
        if door.phase is Phase.REQUESTED and \
                door.request_generation < door.auth_generation:
            door.phase = Phase.SEALED
            door.requester = None
            events.append(f"{cmd.door.value}: 同拍转手，取消旧请求（均压尚未开始）")
        elif door.phase in ACTIVE_PHASES:
            events.append(f"{cmd.door.value}: 换岗发生在均压流程中，流程继续，"
                          f"须先完成或中止再受理新命令")
        return events

    # ---------------------------------------------------------------- 物理
    def _cabin(self, side: Side) -> float:
        return self.pressures["fore" if side is Side.FORE else "aft"]

    def _pump_toward(self, target: float) -> None:
        v = self.pressures["vest"]
        delta = target - v
        step = max(-self.cfg.pump_rate, min(self.cfg.pump_rate, delta))
        self.pressures["vest"] = round(v + step, 6)

    def _physics(self) -> list[str]:
        events: list[str] = []
        pump_busy = any(d.phase in ACTIVE_PHASES for d in self.doors.values())
        for side in (Side.FORE, Side.AFT):
            door = self.doors[side]
            ph = door.phase
            if ph is Phase.REQUESTED:
                if not pump_busy:
                    # 占用状态显式化：泵空闲即等价于通行许可空闲，
                    # 均压启动由启动一侧获取这张两门共享许可，从源头杜绝双开。
                    if not self.permit.acquire(side):  # 防御：许可与泵占用应始终一致
                        self.violations.append(
                            f"t{self.tick}: {side.value} 泵空闲但通行许可被占用，"
                            f"拒绝启动均压")
                        continue
                    door.phase = Phase.EQUALIZING
                    pump_busy = True
                    events.append(f"{side.value}: 均压开始，目标 "
                                  f"{self._cabin(side):.1f} kPa（已获取通行许可）")
            elif ph is Phase.EQUALIZING:
                target = self._cabin(side)
                self._pump_toward(target)
                if abs(self.pressures["vest"] - target) <= self.cfg.equalized_threshold:
                    door.phase = Phase.EQUALIZED
                    events.append(f"{side.value}: 均压达标 "
                                  f"vest={self.pressures['vest']:.1f} kPa")
            elif ph is Phase.EQUALIZED:
                door.latch = Latch.RELEASED
                door.phase = Phase.UNLATCHED
                events.append(f"{side.value}: 门闩释放")
            elif ph is Phase.UNLATCHED:
                door.is_open = True
                door.phase = Phase.OPEN
                door.open_ticks_left = self.cfg.transit_ticks
                self.pressures["vest"] = self._cabin(side)
                events.append(f"{side.value}: 门开启，两舱接通 "
                              f"vest={self.pressures['vest']:.1f} kPa")
            elif ph is Phase.OPEN:
                door.open_ticks_left -= 1
                if door.open_ticks_left <= 0:
                    door.is_open = False
                    door.phase = Phase.CLOSING
                    events.append(f"{side.value}: 关门")
            elif ph is Phase.CLOSING:
                door.latch = Latch.ENGAGED
                door.phase = Phase.RECOVERING
                events.append(f"{side.value}: 门闩复位，前室压力恢复")
            elif ph is Phase.RECOVERING:
                self._pump_toward(self.cfg.vestibule_rest)
                if self.pressures["vest"] == self.cfg.vestibule_rest:
                    door.phase = Phase.SEALED
                    self.permit.release(side)
                    events.append(f"{side.value}: 循环完成，恢复密封（已释放通行许可）")
            elif ph is Phase.ABORTING:
                if door.is_open:
                    door.is_open = False
                    events.append(f"{side.value}: 中止-关门")
                elif door.latch is Latch.RELEASED:
                    door.latch = Latch.ENGAGED
                    events.append(f"{side.value}: 中止-门闩复位")
                else:
                    self._pump_toward(self.cfg.vestibule_rest)
                    if self.pressures["vest"] == self.cfg.vestibule_rest:
                        door.phase = Phase.SEALED
                        self.permit.release(side)
                        events.append(f"{side.value}: 中止完成，恢复密封（已释放通行许可）")
        return events

    # ---------------------------------------------------------------- 校验
    def _check_invariants(self, prev_vest: float) -> None:
        fore, aft = self.doors[Side.FORE], self.doors[Side.AFT]
        if fore.is_open and aft.is_open:
            self.violations.append(f"t{self.tick}: 双门同时开启")
        if fore.latch is Latch.RELEASED and aft.latch is Latch.RELEASED:
            self.violations.append(f"t{self.tick}: 双门闩同时释放")
        # 通行许可层面的第二道联锁：许可只能被一侧持有，
        # 任何处于活动均压流程的门都必须持有自己那张许可。
        for side, door in ((Side.FORE, fore), (Side.AFT, aft)):
            if door.phase in ACTIVE_PHASES and not self.permit.held_by(side):
                self.violations.append(
                    f"t{self.tick}: {side.value} 处于活动阶段({door.phase.value})"
                    f"却未持有通行许可（占用状态失配）")
            if door.is_open and not self.permit.held_by(side):
                self.violations.append(
                    f"t{self.tick}: {side.value} 开门但未持有通行许可")
        for side, door in ((Side.FORE, fore), (Side.AFT, aft)):
            if door.is_open:
                if door.latch is not Latch.RELEASED:
                    self.violations.append(f"t{self.tick}: {side.value} 开门但门闩未释放")
                if abs(self.pressures["vest"] - self._cabin(side)) \
                        > self.cfg.equalized_threshold + 1e-6:
                    self.violations.append(f"t{self.tick}: {side.value} 开门时压差超标")
            if door.latch is Latch.RELEASED and door.phase not in (
                    Phase.UNLATCHED, Phase.OPEN, Phase.CLOSING, Phase.ABORTING):
                self.violations.append(
                    f"t{self.tick}: {side.value} 门闩释放于异常阶段 {door.phase.value}")
        jump = abs(self.pressures["vest"] - prev_vest)
        if jump > self.cfg.pump_rate + self.cfg.equalized_threshold + 1e-6:
            self.violations.append(
                f"t{self.tick}: 前室压力跳变 {jump:.2f} kPa（凭空跳变）")

    # ---------------------------------------------------------------- 视图
    def _door_view(self, side: Side) -> dict:
        d = self.doors[side]
        return {
            "phase": d.phase.value,
            "latch": d.latch.value,
            "open": d.is_open,
            "authority": d.authority,
            "generation": d.auth_generation,
            "light": derive_light(d.phase).value,
            "delta_p": round(abs(self.pressures["vest"] - self._cabin(side)), 6),
        }

    def _state_hash(self) -> str:
        parts: list = [self.tick, round(self.pressures["vest"], 6),
                       self.permit.holder.value if self.permit.holder is not None else None]
        for side in (Side.FORE, Side.AFT):
            d = self.doors[side]
            parts += [d.phase.value, d.latch.value, d.is_open,
                      d.authority, d.auth_generation]
        parts += [(c.kind, c.door.value, c.deliver_tick)
                  for c in sorted(self.queue, key=lambda c: c.seq)]
        return hashlib.sha256(repr(parts).encode()).hexdigest()[:16]
