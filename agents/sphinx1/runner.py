"""Wire the agents to a robot and run the loop.

This module is the one place that knows both halves of the system: the agents (bus, planner, vision,
navigator) and the hardware seam (`Robot`, see robot.py). `build_team` is the only constructor the
CLI and the demo use, so the simulator and the real robot are wired exactly the same way, and the
safety guard always sits between the navigator and the motors.
"""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable

from .bus import Bus, Message
from .config import Config
from .llm import LLM, MockLLM, resolve_llm
from .navigator import NavigatorAgent
from .planner import PlannerAgent
from .robot import HTTPRobot, Robot, RobotError, SimRobot
from .safety import SafetyGuard
from .vision import VisionAgent, make_detector


@dataclass
class RunResult:
    success: bool
    steps: int
    goal: dict
    reason: str
    safety_vetoes: int = 0


@dataclass
class Team:
    """Everything one run needs, already wired: agents talk on `bus`, motors go through `robot`."""
    bus: Bus
    robot: SafetyGuard
    planner: PlannerAgent
    vision: VisionAgent
    navigator: NavigatorAgent
    llm: LLM


def make_robot(cfg: Config, seed: int = 1) -> Robot:
    """The hardware seam: the only place that turns a config value into a concrete robot."""
    if cfg.robot.kind == "sim":
        return SimRobot(seed=seed)
    if cfg.robot.kind == "http":
        return HTTPRobot(cfg.robot.url)
    raise ValueError(f"unknown robot kind {cfg.robot.kind!r}; choose 'sim' or 'http'")


def validate_config(cfg: Config) -> list[str]:
    """Problems that make this configuration impossible to run, in the user's words. Empty = good to go."""
    problems: list[str] = []
    if cfg.robot.kind not in ("sim", "http"):
        problems.append(f"robot.kind={cfg.robot.kind!r} is not a robot: choose 'sim' or 'http'")
    if cfg.vision.backend not in ("sim", "vlm"):
        problems.append(f"vision.backend={cfg.vision.backend!r} is not a vision backend: choose 'sim' or 'vlm'")
    if cfg.vision.backend == "vlm" and cfg.robot.kind != "http":
        problems.append(
            "vision.backend='vlm' looks at real camera frames, and the simulator has none. "
            "Use --robot http --url http://<robot-ip> for the VLM backend, or --vision sim to run in the simulator"
        )
    if cfg.llm.provider not in ("mock", "ollama", "openai"):
        problems.append(f"llm.provider={cfg.llm.provider!r} is not an LLM backend: choose 'mock', 'ollama' or 'openai'")
    if cfg.council.provider not in ("mock", "ollama", "openai"):
        problems.append(f"council.provider={cfg.council.provider!r} is not an LLM backend: choose 'mock', 'ollama' or 'openai'")
    return problems


def _stderr_note(text: str) -> None:
    print(f"note: {text}", file=sys.stderr, flush=True)


def build_team(cfg: Config, bus: Bus, seed: int = 1, note: Callable[[str], None] | None = None,
               robot: Robot | None = None) -> Team:
    """Wire agents, detector, safety guard and robot. Raises ValueError with a readable message when the
    configuration cannot work, and RobotError when --robot http cannot reach the robot."""
    note = note or _stderr_note
    problems = validate_config(cfg)
    if problems:
        raise ValueError("; ".join(problems))

    robot = robot if robot is not None else make_robot(cfg, seed)
    if isinstance(robot, HTTPRobot):
        status = robot.ping()
        note(f"robot at {robot.base} answered /status: distance {status.get('distance_cm', '?')} cm, "
             f"signal {status.get('rssi', '?')} dBm")

    llm, llm_notes = resolve_llm(cfg.llm)
    for n in llm_notes:
        note(n)
    if cfg.vision.backend == "vlm" and isinstance(llm, MockLLM):
        raise ValueError(
            "vision.backend='vlm' needs a working vision model, but the model backend fell back to the offline mock, "
            "which would see nothing in every frame. Start Ollama and pull the model, or use --vision sim"
        )

    guarded = SafetyGuard(robot, cfg.safety, bus)
    return Team(
        bus=bus,
        robot=guarded,
        planner=PlannerAgent(bus, llm, cfg.planner),
        vision=VisionAgent(bus, make_detector(cfg.vision, llm), cfg.vision),
        navigator=NavigatorAgent(bus, guarded, cfg.navigator, cfg.robot.step_s),
        llm=llm,
    )


def format_message(m: Message) -> str:
    data = ", ".join(f"{k}={v:.2f}" if isinstance(v, float) else f"{k}={v}" for k, v in m.data.items() if k != "task")
    return f"  [{m.sender:>9} -> {m.to:<9}] {m.kind:<11} {data}"


def run(task: str, cfg: Config, robot: Robot | None = None, seed: int = 1, verbose: bool = True,
        note: Callable[[str], None] | None = None) -> RunResult:
    """One full run: parse the task, then loop until the target is reached or the steps run out."""
    bus = Bus(on_message=(lambda m: print(format_message(m))) if verbose else None)
    team = build_team(cfg, bus, seed=seed, note=note, robot=robot)

    goal = team.planner.decompose(task)
    steps, reason = 0, "max steps reached"
    try:
        for steps in range(1, cfg.run.max_steps + 1):
            team.vision.step(team.robot.get_frame())
            team.navigator.propose()
            team.planner.review()
            team.navigator.act()
            if team.planner.state.done:
                reason = "target reached"
                break
    except (RobotError, OSError) as e:  # the link to the robot died mid-run: say so, do not pretend it worked
        reason = f"robot error: {e}"
        (note or _stderr_note)(reason)
    finally:
        try:
            team.robot.stop()
        except (OSError, RobotError) as e:  # network gone: the firmware failsafe stops the motors by itself
            (note or _stderr_note)(f"could not send stop ({e}); the robot's own failsafe stops it within 0.6 s")
    return RunResult(team.planner.state.done, steps, goal, reason, len(team.robot.vetoes))
