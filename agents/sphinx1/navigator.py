"""Navigator agent: turns the vision report and the ultrasonic reading into motor commands.

It does not act on its own. Each tick it sends the planner a *proposal*; it then drives
whatever the planner approved (its own proposal) or substituted (veto + replacement).

Three behaviours keep the search from getting stuck. All three came out of the simulator
sweep (`python -m sphinx1.sweep`), which is what caught the old version circling a corner
for 300 steps:

- moving to a new spot drives straight, and when something is in front it backs off first
  and then turns until the way is clear. Backing up matters: with one forward-facing sensor
  the robot can be touching an obstacle the sensor cannot see, and reversing is the only
  move that always frees it.
- when the robot is driving at a target that is not getting any bigger over a window of
  steps, it is pushing against something (a wheel against a wall, an obstacle off to the
  side of the sensor). It sidesteps: turn away, drive past, look again.
- the same sidestep answers the older stall test: wheels turning for several steps while a
  finite distance reading stays put.
"""
from __future__ import annotations

from .bus import Bus
from .config import NavigatorCfg
from .robot import NO_ECHO, Robot, RobotError


class NavigatorAgent:
    name = "navigator"

    # Getting unstuck (see the module docstring). Tuned on the simulator sweep: with these
    # values the 40 documented layouts all reach the target, and 399 of 400 do.
    BLOCKED_BACK = 2        # steps of backing up when the way ahead is blocked while exploring
    BLOCKED_TURN = 5        # steps of turning after that
    SIDESTEP_TURNS = 3      # steps of turning away when stuck
    SIDESTEP_DRIVE = 3      # steps of driving past, then look again
    GROWTH_WINDOW = 10      # approach steps compared before deciding the target is not getting closer
    GROWTH_MIN = 1.02       # the target must look at least 2% bigger over that window

    def __init__(self, bus: Bus, robot: Robot, cfg: NavigatorCfg, step_s: float):
        self.bus, self.robot, self.cfg, self.step_s = bus, robot, cfg, step_s
        self.obs = {"seen": False, "bearing": 0.0, "size": 0.0, "confidence": 0.0}
        self.spin_dir = 1          # +1 spin right, -1 spin left
        self.avoid_dir = 1
        self.distance = NO_ECHO
        self.proposal: dict = {}
        self.last_action = ""
        self.recent: list[tuple[str, float]] = []   # (action, distance) of the last few steps, for stall detection
        self._escape: list[tuple[int, int, str]] = []   # the sidestep steps still to drive
        self._sizes: list[float] = []                   # how big the target looked, for "not closing in"
        self._back_left = 0                             # explore: steps of backing up still to drive
        self._turn_left = 0                             # explore: steps of turning still to drive
        self._sensor_note = False                       # said once, so a dead sensor does not flood the bus
        bus.register(self.name)

    # -- phase 1: read sensors, propose
    def propose(self) -> dict:
        for m in self.bus.receive(self.name, "observation"):
            self.obs = m.data
        c, o = self.cfg, self.obs
        self.distance = d = self._read_distance()
        if o["seen"]:
            self.spin_dir = 1 if o["bearing"] >= 0 else -1
        if self._escape:
            return self._propose_escape()
        centered = o["seen"] and abs(o["bearing"]) <= c.center_tolerance
        not_closing = self._not_closing_in(centered)
        if self._stalled() or not_closing:
            self._start_sidestep("the target is not getting any bigger" if not_closing
                                 else "wheels turning but the distance is not changing")
            return self._propose_escape()

        if centered and d <= c.arrive_cm:
            p = {"action": "arrived", "left": 0, "right": 0, "why": f"target centered at {d:.0f} cm"}
        elif d < c.stop_cm and not centered:
            if self.last_action != "avoid":
                self.avoid_dir = -self.avoid_dir   # pick a new turn direction per obstacle, keep it while avoiding
            if d < c.stop_cm * 0.6:
                p = {"action": "avoid", "left": -c.speed, "right": -c.speed, "why": f"obstacle at {d:.0f} cm, backing up"}
            else:
                t = c.turn_speed * self.avoid_dir
                p = {"action": "avoid", "left": t, "right": -t, "why": f"obstacle at {d:.0f} cm, turning away"}
        elif o["seen"] and not centered:
            # pivot in place toward the target; speed proportional to the error, but never too weak to move the wheels
            t = int(max(60, min(c.turn_speed, abs(o["bearing"]) * 110)))
            t = t if o["bearing"] > 0 else -t
            p = {"action": "turn", "left": t, "right": -t, "why": f"centering target (bearing {o['bearing']:+.2f})"}
        elif o["seen"]:
            slow = 0.5 if d < 60 else 1.0
            turn = o["bearing"] * c.speed * 0.4
            p = {"action": "approach", "left": int(c.speed * slow + turn), "right": int(c.speed * slow - turn),
                 "why": f"driving at target, bearing {o['bearing']:+.2f}"}
        else:
            t = c.turn_speed * self.spin_dir
            p = {"action": "spin", "left": t, "right": -t, "why": "target not in view, scanning"}
        self.proposal = p
        self.bus.send(self.name, "planner", "proposal", **p)
        return p

    def _read_distance(self) -> float:
        """One sensor reading. A sensor that cannot be read is not an obstacle and not a reason to end
        the run: the robot carries on as if nothing is in range (the safety guard does the same, and the
        firmware failsafe still applies)."""
        try:
            return self.robot.distance_cm()
        except (RobotError, OSError) as e:
            if not self._sensor_note:
                self._sensor_note = True
                self.bus.send(self.name, "all", "note",
                              text=f"could not read the distance sensor ({e}); driving as if nothing is in range")
            return NO_ECHO

    def _not_closing_in(self, centered: bool) -> bool:
        """True when the target has been centered and driven at for GROWTH_WINDOW steps without
        looking any bigger: the robot is pushing against something the forward sensor cannot see.

        The window survives the steps where the robot is turning to re-center the target (it is still
        the same approach), and is dropped when the target is lost.
        """
        if not self.obs["seen"]:
            self._sizes.clear()
            return False
        if not centered or self.last_action != "approach":
            return False
        self._sizes.append(self.obs["size"])
        del self._sizes[:-self.GROWTH_WINDOW]
        if len(self._sizes) < self.GROWTH_WINDOW:
            return False
        return self._sizes[-1] < self._sizes[0] * self.GROWTH_MIN

    def _start_sidestep(self, why: str) -> None:
        """Queue turn-then-drive-past steps. The planner approves them like any other avoid move."""
        self.recent.clear()      # so the stall tests start again from zero once the sidestep is over
        self._sizes.clear()
        t = self.cfg.turn_speed * self.avoid_dir
        self._escape = ([(t, -t, f"{why}: sidestepping (turning away)")] * self.SIDESTEP_TURNS
                        + [(self.cfg.speed, self.cfg.speed, f"{why}: sidestepping (driving past)")] * self.SIDESTEP_DRIVE)

    def _propose_escape(self) -> dict:
        left, right, why = self._escape.pop(0)
        p = {"action": "avoid", "left": left, "right": right, "why": why}
        self.proposal = p
        self.bus.send(self.name, "planner", "proposal", **p)
        return p

    def _stalled(self, n: int = 6) -> bool:
        """Driving forward for n steps while a finite distance reading stays within 1.5 cm."""
        last = self.recent[-n:]
        if len(last) < n or any(a not in ("approach", "explore") for a, _ in last):
            return False
        ds = [d for _, d in last]
        return all(d != NO_ECHO for d in ds) and max(ds) - min(ds) < 1.5

    # -- phase 2: act on the planner's answer
    def act(self) -> dict:
        cmd = self.proposal
        for m in self.bus.receive(self.name):
            if m.kind == "veto":
                rep = m.data.get("replacement", "hold")
                if rep == "explore":
                    cmd = self._explore()
                else:
                    cmd = {"action": "hold", "left": 0, "right": 0, "why": "planner: hold and look again"}
        self.robot.drive(cmd["left"], cmd["right"], self.step_s)
        self.last_action = cmd["action"]
        self.recent.append((cmd["action"], self.distance))
        del self.recent[:-12]
        return cmd

    def _explore(self) -> dict:
        """Drive to a new spot: straight ahead, and back off then turn when something is in front."""
        c = self.cfg
        if self._back_left > 0:
            self._back_left -= 1
            return {"action": "avoid", "left": -c.speed, "right": -c.speed, "why": "exploring: backing off"}
        if self._turn_left > 0:
            self._turn_left -= 1
            t = c.turn_speed * self.avoid_dir
            return {"action": "avoid", "left": t, "right": -t, "why": "exploring: turning until the way ahead is clear"}
        if self.distance < c.stop_cm:
            self._back_left, self._turn_left = self.BLOCKED_BACK, self.BLOCKED_TURN
            return {"action": "avoid", "left": -c.speed, "right": -c.speed,
                    "why": f"obstacle at {self.distance:.0f} cm while exploring: backing off to turn"}
        return {"action": "explore", "left": c.speed, "right": c.speed, "why": "planner: explore forward"}
