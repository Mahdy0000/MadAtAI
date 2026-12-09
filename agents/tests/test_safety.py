import unittest

from sphinx1.bus import Bus
from sphinx1.config import SafetyCfg
from sphinx1.robot import NO_ECHO, Frame, Robot
from sphinx1.safety import SafetyGuard


class FakeRobot(Robot):
    """Records what actually reached the motors."""

    def __init__(self, distance: float = 100.0, broken_sensor: bool = False):
        self.commands: list[tuple[int, int, float]] = []
        self.distance = distance
        self.broken_sensor = broken_sensor
        self.stops = 0
        self.frames = 0

    def get_frame(self):
        self.frames += 1
        return Frame(None, {"visible": False, "bearing": 0.0, "size": 0.0})

    def distance_cm(self):
        if self.broken_sensor:
            raise OSError("sensor not answering")
        return self.distance

    def drive(self, left, right, duration_s):
        self.commands.append((left, right, duration_s))

    def stop(self):
        self.stops += 1


def guard(robot, **kw):
    cfg = SafetyCfg(**{"sensor_max_age_s": 0.0, **kw})
    return SafetyGuard(robot, cfg, Bus())


class ClampTests(unittest.TestCase):
    def test_speed_is_clamped_to_max_pwm(self):
        r = FakeRobot()
        g = guard(r, max_pwm=200)
        g.drive(255, 255, 0.25)
        self.assertEqual(r.commands, [(200, 200, 0.25)])
        self.assertEqual(g.vetoes, [])
        self.assertTrue(any("clamped" in n for n in g.notes))

    def test_negative_speed_is_clamped_too(self):
        r = FakeRobot()
        guard(r, max_pwm=120).drive(-255, -255, 0.2)
        self.assertEqual(r.commands, [(-120, -120, 0.2)])

    def test_drive_time_is_clamped(self):
        r = FakeRobot()
        guard(r, max_step_s=0.5).drive(0, 0, 5.0)
        self.assertEqual(r.commands, [(0, 0, 0.5)])

    def test_normal_command_passes_through_untouched(self):
        r = FakeRobot()
        g = guard(r)
        g.drive(150, 100, 0.25)
        self.assertEqual(r.commands, [(150, 100, 0.25)])
        self.assertEqual(g.vetoes, [])
        self.assertEqual(g.notes, [])


class EmergencyStopTests(unittest.TestCase):
    def test_forward_is_refused_next_to_an_obstacle(self):
        r = FakeRobot(distance=5.0)
        g = guard(r, emergency_cm=10.0)
        g.drive(150, 150, 0.25)
        self.assertEqual(r.commands, [])          # nothing reached the motors
        self.assertEqual(r.stops, 1)              # and it stopped instead
        self.assertEqual(len(g.vetoes), 1)
        self.assertIn("forward refused", g.vetoes[0].reason)

    def test_the_veto_is_reported_on_the_bus(self):
        bus = Bus()
        bus.register("safety")
        g = SafetyGuard(FakeRobot(distance=6.0), SafetyCfg(emergency_cm=10.0, sensor_max_age_s=0.0), bus)
        g.drive(150, 150, 0.25)
        kinds = [m.kind for m in bus.history]
        self.assertIn("safety_veto", kinds)

    def test_backing_up_next_to_an_obstacle_is_allowed(self):
        r = FakeRobot(distance=5.0)
        guard(r).drive(-150, -150, 0.25)
        self.assertEqual(r.commands, [(-150, -150, 0.25)])

    def test_turning_in_place_next_to_an_obstacle_is_allowed(self):
        r = FakeRobot(distance=5.0)
        guard(r).drive(100, -100, 0.25)
        self.assertEqual(r.commands, [(100, -100, 0.25)])

    def test_far_from_everything_forward_is_allowed(self):
        r = FakeRobot(distance=80.0)
        guard(r, emergency_cm=10.0).drive(150, 150, 0.25)
        self.assertEqual(r.commands, [(150, 150, 0.25)])

    def test_unreadable_sensor_does_not_block_a_legal_command(self):
        r = FakeRobot(broken_sensor=True)
        g = guard(r)
        g.drive(150, 150, 0.25)
        self.assertEqual(r.commands, [(150, 150, 0.25)])
        self.assertTrue(any("could not read the distance" in n for n in g.notes))

    def test_recent_distance_reading_is_reused(self):
        r = FakeRobot(distance=100.0)
        g = guard(r, sensor_max_age_s=5.0)
        g.distance_cm()                     # navigator reads the sensor once
        r.distance = 5.0                    # and the robot moves closer before the command
        g.drive(150, 150, 0.25)
        self.assertEqual(r.commands, [(150, 150, 0.25)])   # cached reading, no second read
        g.drive(150, 150, 0.25)                            # still cached: still allowed
        self.assertEqual(len(g.vetoes), 0)


class PassThroughTests(unittest.TestCase):
    def test_sensors_go_straight_to_the_robot(self):
        r = FakeRobot()
        g = guard(r)
        self.assertEqual(g.distance_cm(), 100.0)
        g.get_frame()
        g.stop()
        self.assertEqual((r.frames, r.stops), (1, 1))

    def test_no_echo_is_not_treated_as_an_obstacle(self):
        r = FakeRobot(distance=NO_ECHO)
        guard(r, emergency_cm=10.0).drive(150, 150, 0.25)
        self.assertEqual(r.commands, [(150, 150, 0.25)])


if __name__ == "__main__":
    unittest.main()
