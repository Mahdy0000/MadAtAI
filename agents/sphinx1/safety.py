"""Safety layer: the last thing between an agent's decision and the motors.

Limits live in the `[safety]` section of config.toml. `SafetyGuard` wraps any `Robot` (the simulator
or the real ESP32-CAM robot), and every drive command passes through it:

- wheel speeds are clamped to `max_pwm`, so a bad model reply or a bug cannot send full power
- one command runs for at most `max_step_s`, so a stuck loop cannot hold the motors on
- driving forward is refused while the ultrasonic sensor reports something closer than
  `emergency_cm`: the guard stops the motors and reports the veto instead of driving
- the distance reading is cached for `sensor_max_age_s`, so the guard adds at most one extra
  sensor read per step, and a sensor that cannot be read does not block a legal command

The guard never decides where to go. It can only refuse or limit what the agents asked for, and it
writes every veto to the bus (sender `safety`) so the transcript and the live page show it.

The robot's own firmware keeps an independent failsafe (motors stop if commands stop arriving),
so the guard is the second layer, not the only one. See docs/HARDWARE.md.
"""
from __future__ import annotations

import time
from dataclasses import dataclass

from .bus import Bus
from .config import SafetyCfg
from .robot import NO_ECHO, Robot


@dataclass
class Veto:
    reason: str
    asked: tuple[int, int]
    used: tuple[int, int]
    distance_cm: float


class SafetyGuard(Robot):
    """Robot wrapper that clamps and refuses unsafe motor commands. See the module docstring."""

    def __init__(self, robot: Robot, cfg: SafetyCfg, bus: Bus | None = None):
        self.robot, self.cfg, self.bus = robot, cfg, bus
        self.vetoes: list[Veto] = []
        self.notes: list[str] = []
        self._distance = NO_ECHO
        self._distance_ts = 0.0

    # ---- sensors pass straight through
    def get_frame(self):
        return self.robot.get_frame()

    def distance_cm(self) -> float:
        d = self.robot.distance_cm()
        self._distance, self._distance_ts = d, time.monotonic()
        return d

    def stop(self) -> None:
        self.robot.stop()

    # ---- the only way a motor command reaches the robot
    def drive(self, left: int, right: int, duration_s: float) -> None:
        left, right = int(left), int(right)
        m = self.cfg.max_pwm
        used = (max(-m, min(m, left)), max(-m, min(m, right)))
        if used != (left, right):
            self._note(f"speed {left},{right} clamped to {used[0]},{used[1]} (max_pwm {m})")
        if duration_s > self.cfg.max_step_s:
            self._note(f"drive time {duration_s:.2f}s clamped to {self.cfg.max_step_s:.2f}s")
            duration_s = self.cfg.max_step_s
        if used[0] + used[1] > 0:
            d = self._fresh_distance()
            if d < self.cfg.emergency_cm:
                self._veto(f"obstacle at {d:.0f} cm, closer than {self.cfg.emergency_cm:.0f} cm: forward refused",
                           (left, right), (0, 0), d)
                self.robot.stop()
                return
        self.robot.drive(used[0], used[1], duration_s)

    # ---- helpers
    def _fresh_distance(self) -> float:
        """Last reading if it is recent enough, otherwise one fresh read. An unreadable sensor returns NO_ECHO."""
        if time.monotonic() - self._distance_ts <= self.cfg.sensor_max_age_s:
            return self._distance
        try:
            return self.distance_cm()
        except Exception:  # sensor or link failure: do not invent an obstacle, the firmware failsafe still applies
            self._note("could not read the distance sensor; forward allowed")
            return NO_ECHO

    def _veto(self, reason: str, asked: tuple[int, int], used: tuple[int, int], d: float) -> None:
        self.vetoes.append(Veto(reason, asked, used, d))
        if self.bus:
            self.bus.send("safety", "navigator", "safety_veto", reason=reason, asked=f"{asked[0]},{asked[1]}", distance=f"{d:.0f}")

    def _note(self, text: str) -> None:
        self.notes.append(text)
        if self.bus:
            self.bus.send("safety", "all", "note", text=text)
