"""船员协作舱：带前室的双闸舱联锁仿真。

用法：
  python -m airlock                     运行样例一（vestibule_demo）
  python -m airlock scenarios           列出全部场景
  python -m airlock run <场景> [--policy honor|revoke]
  python -m airlock replay <场景>       回放并逐拍核对状态哈希
  python -m airlock verify-sample       核验状态灯标注样例并回查原值
  python -m airlock play                进入可玩关卡
  python -m unittest discover -s tests  运行回归用例
"""
from __future__ import annotations

import argparse
import sys

from .replay import verify_replay
from .report import print_log
from .sampledata import DEFAULT_SAMPLE, verify_sample
from .scenarios import SCENARIOS


def _run_scenario(name: str, policy: str | None) -> int:
    fn, desc = SCENARIOS[name]
    kwargs = {"policy": policy} if policy and name == "auth_exchange_late_open" else {}
    sim, notes = fn(**kwargs)
    print(f"== 场景 {name}: {desc} ==")
    for n in notes:
        print(f"  * {n}")
    print()
    print_log(sim)
    return 1 if sim.violations else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="airlock", description=__doc__)
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("scenarios", help="列出全部场景")

    p_run = sub.add_parser("run", help="运行场景")
    p_run.add_argument("name", choices=sorted(SCENARIOS))
    p_run.add_argument("--policy", choices=("honor", "revoke"), default=None,
                       help="在途旧令晚到策略（仅 auth_exchange_late_open）")

    p_replay = sub.add_parser("replay", help="回放场景并核对")
    p_replay.add_argument("name", choices=sorted(SCENARIOS))

    p_verify = sub.add_parser("verify-sample", help="核验状态灯标注样例，回查原值")
    p_verify.add_argument("path", nargs="?", default=str(DEFAULT_SAMPLE))

    sub.add_parser("play", help="进入可玩关卡")

    args = parser.parse_args(argv)

    if args.cmd == "scenarios":
        for name, (_, desc) in SCENARIOS.items():
            print(f"  {name:<28} {desc}")
        return 0
    if args.cmd == "run":
        return _run_scenario(args.name, args.policy)
    if args.cmd == "replay":
        fn, desc = SCENARIOS[args.name]
        sim, _ = fn()
        ok, diverge = verify_replay(sim)
        if ok:
            print(f"场景 {args.name}: 回放 {len(sim.log)} 拍，逐拍哈希一致。")
            return 0
        print(f"场景 {args.name}: 回放分叉于 t{diverge}！")
        return 1
    if args.cmd == "verify-sample":
        ok, lines = verify_sample(args.path)
        print("\n".join(lines))
        print("样例核验：" + ("全部一致（原值可回查）" if ok else "存在不符项"))
        return 0 if ok else 1
    if args.cmd == "play":
        from .play import play
        play()
        return 0

    # 默认：直接启动样例一
    return _run_scenario("vestibule_demo", None)


if __name__ == "__main__":
    sys.exit(main())
