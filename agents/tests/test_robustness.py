"""What happens when things go wrong: a robot that goes away, a target the robot pushes at
without closing in, a search that used to drive in circles, and a demo page that must never
say "running" for a run that is already dead.

Every case here is one the demo cannot afford to crash on, so it is tested instead of hoped for.
"""
import contextlib
import io
import json
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sphinx1.demo as demo
from sphinx1.bus import Bus
from sphinx1.config import Config, NavigatorCfg, PlannerCfg
from sphinx1.demo import run_demo
from sphinx1.llm import MockLLM
from sphinx1.navigator import NavigatorAgent
from sphinx1.planner import PlannerAgent
from sphinx1.robot import Frame, Robot, RobotError
from sphinx1.runner import run
from sphinx1.webui import Hub, serve


class Rec:
    """Sink that keeps every event the demo emits."""

    def __init__(self):
        self.ev = []

    def round(self, t, n): self.ev.append(("round", t))
    def start(self, a, m): self.ev.append(("start", a, m))
    def token(self, a, t): self.ev.append(("token", a, t))
    def end(self, a, t, fb): self.ev.append(("end", a, t, fb))
    def note(self, t): self.ev.append(("note", t))
    def event(self, t): self.ev.append(("event", t))
    def finished(self, ok): self.ev.append(("finished", ok))


class PlannerSearchCycleTests(unittest.TestCase):
    """The search has to alternate scanning and moving. It used to move forever."""

    def setUp(self):
        self.bus = Bus()
        self.p = PlannerAgent(self.bus, MockLLM(), PlannerCfg(max_search_turns=2, explore_steps=2))

    def propose(self, action, **data):
        self.bus.send("navigator", "planner", "proposal", action=action, left=0, right=0, why="test", **data)
        return self.p.review()

    def test_scan_and_move_alternate(self):
        rulings = ["approved" if self.propose("spin").get("approved") else "move" for _ in range(8)]
        self.assertEqual(rulings, ["approved", "approved", "move",
                                   "move", "move",
                                   "approved", "approved", "move"])

    def test_moving_says_why(self):
        for _ in range(3):
            verdict = self.propose("spin")
        self.assertFalse(verdict.get("approved"))
        self.assertEqual(verdict.get("replacement"), "explore")

    def test_seeing_the_target_resets_the_scan_counter(self):
        self.propose("spin")
        self.propose("spin")
        self.propose("approach")
        self.assertEqual(self.p.state.search_turns, 0)

    def test_arrival_is_not_declared_on_one_proposal(self):
        self.bus.send("vision", "planner", "observation", seen=True, bearing=0.0, size=0.2, confidence=0.9)
        first = self.propose("arrived")
        second = self.propose("arrived")
        self.assertFalse(first.get("approved"))
        self.assertTrue(second.get("approved"))
        self.assertTrue(self.p.state.done)


class FakeNavRobot(Robot):
    def __init__(self, distance=100.0):
        self.commands = []
        self.distance = distance
        self.stops = 0
        self.frames = 0

    def get_frame(self):
        self.frames += 1
        return Frame(None, {"visible": False, "bearing": 0.0, "size": 0.0})

    def distance_cm(self):
        return self.distance

    def drive(self, left, right, duration_s):
        self.commands.append((left, right))

    def stop(self):
        self.stops += 1


def nav_with(robot, **cfg):
    bus = Bus()
    return NavigatorAgent(bus, robot, NavigatorCfg(**cfg), 0.25), bus


class NavigatorSearchTests(unittest.TestCase):
    def test_exploring_drives_straight_when_the_way_is_clear(self):
        n, bus = nav_with(FakeNavRobot(distance=100.0))
        bus.send("planner", "navigator", "veto", replacement="explore")
        cmd = n.act()
        self.assertEqual((cmd["action"], cmd["left"], cmd["right"]), ("explore", n.cfg.speed, n.cfg.speed))

    def test_exploring_backs_off_then_turns_when_blocked(self):
        n, bus = nav_with(FakeNavRobot(distance=12.0))
        cmds = []
        for _ in range(1 + n.BLOCKED_BACK + 1):
            n.propose()                                      # reads the sensor, as the real loop does
            bus.send("planner", "navigator", "veto", replacement="explore")
            cmds.append(n.act())
        self.assertTrue(all(c["left"] < 0 and c["right"] < 0 for c in cmds[:n.BLOCKED_BACK + 1]))
        turn = cmds[-1]                              # then it turns instead of grinding forward
        self.assertEqual(turn["left"], -turn["right"])
        self.assertNotEqual(turn["left"], 0)

    def test_a_target_that_stops_growing_gets_a_sidestep(self):
        """Wheels slipping against something: the sensor still closes in a little, the target never grows."""
        robot = FakeNavRobot(distance=60.0)
        n, bus = nav_with(robot)
        actions = []
        for _ in range(20):
            robot.distance -= 1.0
            bus.send("vision", "navigator", "observation", seen=True, bearing=0.0, size=0.2, confidence=0.9)
            n.propose()
            actions.append(n.act()["action"])
        self.assertIn("approach", actions)
        self.assertIn("avoid", actions)              # it stopped pushing and stepped aside
        self.assertLess(actions.index("avoid"), 15)

    def test_a_target_that_keeps_growing_is_approached_without_sidesteps(self):
        robot = FakeNavRobot(distance=60.0)
        n, bus = nav_with(robot)
        actions = []
        for i in range(20):
            robot.distance -= 1.0
            bus.send("vision", "navigator", "observation", seen=True, bearing=0.0,
                     size=0.2 + 0.01 * i, confidence=0.9)
            n.propose()
            actions.append(n.act()["action"])
        self.assertEqual(set(actions), {"approach"})

    def test_an_unreadable_sensor_does_not_stop_the_robot(self):
        class Broken(FakeNavRobot):
            def distance_cm(self):
                raise RobotError("cannot reach the robot at http://robot/distance (timed out)")

        n, bus = nav_with(Broken())
        bus.send("vision", "navigator", "observation", seen=True, bearing=0.0, size=0.2, confidence=0.9)
        self.assertIsInstance(n.propose(), dict)     # it proposes anyway


class DyingRobot(Robot):
    """Answers a few frames, then the link is gone."""

    def __init__(self, after=3):
        self.frames = 0
        self.after = after
        self.stops = 0

    def get_frame(self):
        self.frames += 1
        if self.frames > self.after:
            raise RobotError("cannot reach the robot at http://robot/jpg (timed out)")
        return Frame(None, {"visible": False, "bearing": 0.0, "size": 0.0})

    def distance_cm(self):
        return 100.0

    def drive(self, left, right, duration_s):
        pass

    def stop(self):
        self.stops += 1


class RobotFailureTests(unittest.TestCase):
    def test_a_run_that_loses_the_robot_ends_with_a_reason_not_a_traceback(self):
        cfg = Config()
        cfg.run.max_steps = 50
        robot = DyingRobot(after=3)
        notes: list[str] = []
        res = run("find the red bottle", cfg, robot=robot, verbose=False, note=notes.append)
        self.assertTrue(any("robot error" in n for n in notes))
        self.assertFalse(res.success)
        self.assertIn("robot error", res.reason)
        self.assertGreaterEqual(robot.stops, 1)      # it still tried to stop the motors

    def test_the_demo_says_finished_when_the_robot_goes_away(self):
        cfg = Config()
        cfg.council.token_delay_s = 0
        cfg.council.step_delay_s = 0
        cfg.run.max_steps = 50
        dying = DyingRobot(after=3)
        real = demo.build_team

        def with_dying_robot(cfg, bus, seed=1, note=None, robot=None):
            return real(cfg, bus, seed=seed, note=note, robot=dying)

        demo.build_team = with_dying_robot
        rec = Rec()
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                res = run_demo("find the red bottle", cfg, [rec], seed=1)
        finally:
            demo.build_team = real
        self.assertFalse(res.success)
        self.assertIn("robot error", res.reason)
        self.assertIn(("finished", False), rec.ev)                    # the page was told
        self.assertTrue(any(e[0] == "note" and "robot error" in e[1] for e in rec.ev))

    def test_the_demo_fetches_one_camera_frame_per_step(self):
        cfg = Config()
        cfg.council.token_delay_s = 0
        cfg.council.step_delay_s = 0
        counting = DyingRobot(after=10 ** 6)
        cfg.run.max_steps = 60
        real = demo.build_team

        def with_counting_robot(cfg, bus, seed=1, note=None, robot=None):
            return real(cfg, bus, seed=seed, note=note, robot=counting)

        demo.build_team = with_counting_robot
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                res = run_demo("find the red bottle", cfg, [Rec()], seed=1)
        finally:
            demo.build_team = real
        self.assertEqual(counting.frames, res.steps)


class WebUiTests(unittest.TestCase):
    def post(self, port, body):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/run", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status

    def test_a_run_that_raises_finishes_the_page_and_frees_the_server(self):
        hub = Hub()

        def boom(task, seed):
            raise RuntimeError("model server died")

        srv = serve(hub, 0, boom)
        port = srv.server_address[1]
        try:
            self.assertEqual(self.post(port, {"task": "find the red bottle"}), 202)
            for _ in range(100):
                if any(e["type"] == "finished" for e in hub.events):
                    break
                time.sleep(0.02)
            finished = [e for e in hub.events if e["type"] == "finished"]
            self.assertEqual(len(finished), 1)
            self.assertIn("failed", finished[0]["text"])
            self.assertTrue(any("model server died" in e.get("text", "") for e in hub.events))
            self.assertEqual(self.post(port, {"task": "again"}), 202)   # not stuck on "running"
        finally:
            srv.shutdown()
            srv.server_close()

    def test_an_empty_task_is_refused_without_starting_a_run(self):
        hub = Hub()
        srv = serve(hub, 0, lambda task, seed: None)
        port = srv.server_address[1]
        try:
            with self.assertRaises(urllib.error.HTTPError) as cm:
                self.post(port, {"task": "  "})
            self.assertEqual(cm.exception.code, 400)
        finally:
            srv.shutdown()
            srv.server_close()


class SweepTests(unittest.TestCase):
    """The number in the README, measured instead of claimed."""

    def test_every_documented_layout_reaches_the_target(self):
        cfg = Config()
        missed = [seed for seed in range(1, 41)
                  if not run("find the red bottle", cfg, seed=seed, verbose=False).success]
        self.assertEqual(missed, [])

    def test_the_arabic_task_works_in_the_simulator(self):
        cfg = Config()
        missed = [seed for seed in range(1, 11)
                  if not run("هات لي الزجاجة الحمرا", cfg, seed=seed, verbose=False).success]
        self.assertEqual(missed, [])


if __name__ == "__main__":
    unittest.main()
