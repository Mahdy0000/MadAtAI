"""Config loading: TOML file -> dataclasses, with defaults for every field."""
from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path

try:
    import tomllib  # Python 3.11+
except ModuleNotFoundError:  # Python 3.10
    import tomli as tomllib


@dataclass
class RobotCfg:
    kind: str = "sim"
    url: str = "http://192.168.4.1"
    step_s: float = 0.25


@dataclass
class LLMCfg:
    provider: str = "mock"
    model: str = "qwen2.5vl:7b"
    base_url: str = ""
    api_key_env: str = "OPENAI_API_KEY"
    timeout_s: float = 60


@dataclass
class VisionCfg:
    backend: str = "sim"
    min_confidence: float = 0.5


@dataclass
class NavigatorCfg:
    speed: int = 150
    turn_speed: int = 100
    stop_cm: float = 18
    arrive_cm: float = 22
    center_tolerance: float = 0.4


@dataclass
class PlannerCfg:
    max_search_turns: int = 12
    explore_steps: int = 20      # steps of moving to a new spot between two scans
    confirm_arrivals: int = 2


@dataclass
class SafetyCfg:
    """Hard limits enforced between the agents and the motors. See sphinx1/safety.py."""
    max_pwm: int = 200            # highest wheel speed the guard lets through (firmware MAX_PWM is 255)
    emergency_cm: float = 10.0    # forward is refused when the ultrasonic sensor reads closer than this
    max_step_s: float = 0.5       # longest one drive command may run (firmware failsafe is 0.6 s)
    sensor_max_age_s: float = 0.3 # reuse the last distance reading for this long before reading again


@dataclass
class RunCfg:
    max_steps: int = 300


@dataclass
class CouncilCfg:
    """The four talking agents, each backed by its own model. provider 'mock' = scripted lines, no model needed."""
    provider: str = "mock"            # "mock", "ollama" or "openai"
    base_url: str = ""
    api_key_env: str = "OPENAI_API_KEY"
    planner_model: str = "qwen2.5:3b"
    vision_model: str = "qwen2.5vl:3b"
    navigator_model: str = "llama3.2:3b"
    safety_model: str = "gemma2:2b"
    max_words: int = 28               # keep each turn short so the debate stays watchable
    max_rounds: int = 10              # discussion rounds per run
    min_gap_steps: int = 12           # minimum robot steps between two rounds
    every_steps: int = 40             # also talk at least this often
    timeout_s: float = 90
    token_delay_s: float = 0.03       # pacing for scripted (offline) lines
    step_delay_s: float = 0.12        # slow the simulator a little so the audience can follow


@dataclass
class Config:
    robot: RobotCfg = field(default_factory=RobotCfg)
    llm: LLMCfg = field(default_factory=LLMCfg)
    vision: VisionCfg = field(default_factory=VisionCfg)
    navigator: NavigatorCfg = field(default_factory=NavigatorCfg)
    safety: SafetyCfg = field(default_factory=SafetyCfg)
    planner: PlannerCfg = field(default_factory=PlannerCfg)
    run: RunCfg = field(default_factory=RunCfg)
    council: CouncilCfg = field(default_factory=CouncilCfg)


def load_config(path: str | Path | None = None) -> Config:
    """Load a TOML config. Missing file or missing keys fall back to defaults."""
    cfg = Config()
    if path is None or not Path(path).exists():
        return cfg
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    for section in fields(cfg):
        values = raw.get(section.name, {})
        target = getattr(cfg, section.name)
        for key, val in values.items():
            if not hasattr(target, key):
                raise ValueError(f"unknown config key [{section.name}] {key}")
            setattr(target, key, val)
    return cfg
