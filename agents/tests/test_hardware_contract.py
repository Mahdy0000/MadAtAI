"""The hardware boundary, tested without hardware.

`docs/HARDWARE.md` says what the robot must answer on HTTP. This test stands a fake robot up on
localhost that answers exactly that contract, then drives the real `HTTPRobot` client against it.
It proves the laptop side of the seam works, and it fails if someone changes the client without
changing the contract document (or the other way round).
"""
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from sphinx1.robot import NO_ECHO, HTTPRobot, RobotError

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 200 + b"\xff\xd9"


class FakeFirmware(BaseHTTPRequestHandler):
    """Answers /status, /jpg, /distance, /drive and /stop the way firmware/sphinx1_cam does."""

    distance = 42.5
    jpeg = JPEG
    distance_reply = None       # override to send something that is not a number
    jpg_reply = None            # override to send something that is not a JPEG
    commands: list[tuple[int, int]] = []

    def log_message(self, *a):
        pass

    def _send(self, code, body: bytes, ctype="text/plain"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        path = urlparse(self.path).path
        if path == "/status":
            body = json.dumps({"ip": "192.168.1.50", "rssi": -55, "uptime_s": 12, "distance_cm": self.distance})
            self._send(200, body.encode(), "application/json")
        elif path == "/jpg":
            self._send(200, self.jpg_reply if self.jpg_reply is not None else self.jpeg, "image/jpeg")
        elif path == "/distance":
            body = self.distance_reply if self.distance_reply is not None else str(self.distance)
            self._send(200, body.encode())
        elif path == "/drive":
            q = parse_qs(urlparse(self.path).query)
            self.commands.append((int(q["l"][0]), int(q["r"][0])))
            self._send(200, b"ok")
        elif path == "/stop":
            self.commands.append((0, 0))
            self._send(200, b"stopped")
        else:
            self._send(404, b"not found")


class ContractTests(unittest.TestCase):
    def setUp(self):
        FakeFirmware.commands = []
        FakeFirmware.distance_reply = None
        FakeFirmware.jpg_reply = None
        self.srv = HTTPServer(("127.0.0.1", 0), FakeFirmware)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.robot = HTTPRobot(f"http://127.0.0.1:{self.srv.server_port}")

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_ping_reads_status_json(self):
        status = self.robot.ping()
        self.assertEqual(status["distance_cm"], 42.5)
        self.assertIn("ip", status)

    def test_camera_frame_is_a_jpeg(self):
        frame = self.robot.get_frame()
        self.assertTrue(frame.jpeg.startswith(b"\xff\xd8"))
        self.assertEqual(frame.meta, {})   # no ground truth on real hardware

    def test_distance_is_centimetres(self):
        self.assertAlmostEqual(self.robot.distance_cm(), 42.5)

    def test_no_echo_becomes_infinity(self):
        FakeFirmware.distance_reply = "-1"
        self.assertEqual(self.robot.distance_cm(), NO_ECHO)

    def test_drive_sends_both_wheels_then_stops(self):
        self.robot.drive(120, -80, 0.01)
        self.assertEqual(FakeFirmware.commands, [(120, -80), (0, 0)])

    def test_stop_sends_zero_speed(self):
        self.robot.stop()
        self.assertEqual(FakeFirmware.commands, [(0, 0)])


class ContractFailureTests(unittest.TestCase):
    """What the laptop says when the robot answers something it cannot use."""

    def setUp(self):
        FakeFirmware.distance_reply = None
        FakeFirmware.jpg_reply = None
        self.srv = HTTPServer(("127.0.0.1", 0), FakeFirmware)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.robot = HTTPRobot(f"http://127.0.0.1:{self.srv.server_port}", timeout=2)

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_not_a_jpeg_is_reported(self):
        FakeFirmware.jpg_reply = b"<html>login</html>"
        with self.assertRaises(RobotError) as cm:
            self.robot.get_frame()
        self.assertIn("did not return a JPEG", str(cm.exception))

    def test_not_a_number_is_reported(self):
        FakeFirmware.distance_reply = "nan? what"
        with self.assertRaises(RobotError) as cm:
            self.robot.distance_cm()
        self.assertIn("expected a number", str(cm.exception))

    def test_no_robot_at_that_address_says_so(self):
        dead = HTTPRobot("http://127.0.0.1:9", timeout=1)
        with self.assertRaises(RobotError) as cm:
            dead.ping()
        message = str(cm.exception)
        self.assertIn("cannot reach the robot", message)
        self.assertIn("same Wi-Fi", message)

    def test_status_that_is_not_json_is_reported(self):
        class NotJson(FakeFirmware):
            def do_GET(self):
                self.send_response(200)
                self.send_header("Content-Length", "5")
                self.end_headers()
                self.wfile.write(b"hello")

        srv = HTTPServer(("127.0.0.1", 0), NotJson)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            robot = HTTPRobot(f"http://127.0.0.1:{srv.server_port}", timeout=2)
            with self.assertRaises(RobotError) as cm:
                robot.ping()
            self.assertIn("did not return JSON", str(cm.exception))
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()


class FlakyFirmware(BaseHTTPRequestHandler):
    """Drops the first `failures` connections, then answers like the real firmware."""

    failures = 1
    seen = 0

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).seen += 1
        if type(self).seen <= type(self).failures:
            self.close_connection = True
            return
        body = b"42.5"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class SlowFirmware(BaseHTTPRequestHandler):
    """Answers, but far too late."""

    def log_message(self, *a):
        pass

    def do_GET(self):
        time.sleep(0.4)
        body = b"42.5"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except OSError:
            pass


class BrokenFirmware(BaseHTTPRequestHandler):
    """Answers every request with HTTP 500."""

    hits = 0

    def log_message(self, *a):
        pass

    def do_GET(self):
        type(self).hits += 1
        self.send_error(500)


class NetworkTroubleTests(unittest.TestCase):
    """A Wi-Fi hiccup must cost a retry, not the run; a robot that is really gone must say so."""

    def serve(self, handler):
        srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        return f"http://127.0.0.1:{srv.server_port}"

    def test_a_dropped_connection_is_retried_and_then_works(self):
        FlakyFirmware.seen, FlakyFirmware.failures = 0, 1
        robot = HTTPRobot(self.serve(FlakyFirmware), timeout=2)
        self.assertAlmostEqual(robot.distance_cm(), 42.5)
        self.assertEqual(FlakyFirmware.seen, 2)          # one failure, one retry

    def test_retries_are_bounded_and_end_in_a_readable_error(self):
        FlakyFirmware.seen, FlakyFirmware.failures = 0, 99
        robot = HTTPRobot(self.serve(FlakyFirmware), timeout=2, retries=1)
        with self.assertRaises(RobotError) as cm:
            robot.distance_cm()
        self.assertIn("cannot reach the robot", str(cm.exception))
        self.assertEqual(FlakyFirmware.seen, 2)          # the first try and one retry, then stop

    def test_a_timeout_is_reported_as_unreachable_not_as_a_crash(self):
        robot = HTTPRobot(self.serve(SlowFirmware), timeout=0.1, retries=0)
        with self.assertRaises(RobotError) as cm:
            robot.distance_cm()
        self.assertIn("cannot reach the robot", str(cm.exception))
        self.assertIn("same Wi-Fi", str(cm.exception))

    def test_an_http_error_names_the_code_and_is_not_retried(self):
        BrokenFirmware.hits = 0
        robot = HTTPRobot(self.serve(BrokenFirmware), timeout=2)
        with self.assertRaises(RobotError) as cm:
            robot.ping()
        self.assertIn("HTTP 500", str(cm.exception))
        self.assertEqual(BrokenFirmware.hits, 1)
