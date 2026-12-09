"""Measure the simulator instead of guessing: run the same task over many layouts and report the reach rate.

    python -m sphinx1.sweep                 # seeds 1..40, the number in the README
    python -m sphinx1.sweep --seeds 200     # a wider sample

Each layout is a different room: the robot starts somewhere random facing somewhere random, with the
target and four obstacles placed by the seed. A run that does not reach the target in `run.max_steps`
counts as a miss. This says nothing about the real robot.
"""
from __future__ import annotations

import argparse
import sys

from .config import load_config
from .runner import run


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="sphinx1.sweep", description="Simulator reach rate over many layouts.")
    p.add_argument("--seeds", type=int, default=40, help="number of layouts to try (seeds 1..N)")
    p.add_argument("--task", default="find the red bottle", help="task to run on every layout")
    p.add_argument("--config", default="config.toml", help="path to config.toml (default: ./config.toml)")
    a = p.parse_args(argv)

    cfg = load_config(a.config)
    ok, missed = 0, []
    for seed in range(1, a.seeds + 1):
        res = run(a.task, cfg, seed=seed, verbose=False, note=lambda _t: None)
        if res.success:
            ok += 1
        else:
            missed.append((seed, res.steps, res.reason))
        print(f"  seed {seed:>3}: {'reached' if res.success else 'missed '} after {res.steps:>3} steps", flush=True)

    print(f"\nreached the target in {ok} of {a.seeds} layouts ({100 * ok / max(a.seeds, 1):.0f}%).")
    if missed:
        print("missed: " + ", ".join(f"seed {s} ({reason})" for s, _steps, reason in missed))
    print("This is the simulator only. It says nothing about the real robot.")
    return 0 if ok == a.seeds else 1


if __name__ == "__main__":
    sys.exit(main())
