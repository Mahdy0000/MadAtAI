"""End to end on a fake robot: the whole real-robot path, with no hardware and no model.

This stands up one local server that plays both parts of the outside world:

- the robot, answering the firmware API from docs/HARDWARE.md (/status, /jpg, /distance, /drive, /stop)
- an OpenAI-compatible model endpoint, answering the planner's goal prompt and the vision agent's
  detection prompt

Then it runs the real stack against them: `HTTPRobot` -> `SafetyGuard` -> vision (VLM backend) ->
navigator -> planner. The fake robot moves closer every time the wheels are told to go forward, so a
passing test means the whole chain works over HTTP: task parsing, camera frames, model calls, motor
commands, arrival confirmation. If this passes, the only thing missing for the real robot is the
wiring and the hardware bring-up checklist.
"""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from sphinx1.config import Config
from sphinx1.runner import run

JPEG = b"\xff\xd8\xff\xe0" + b"0" * 500 + b"\xff\xd9"


class FakeWorld(BaseHTTPRequestHandler):
    distance_cm = 100.0
    forward_steps = 0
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
            self._send(200, json.dumps({"ip": "10.0.0.9", "rssi": -60, "uptime_s": 3,
                                        "distance_cm": self.distance_cm}).encode(), "application/json")
        elif path == "/jpg":
            self._send(200, JPEG, "image/jpeg")
        elif path == "/distance":
            self._send(200, f"{self.distance_cm:.1f}".encode())
        elif path == "/drive":
            q = parse_qs(urlparse(self.path).query)
            left, right = int(q["l"][0]), int(q["r"][0])
            self.commands.append((left, right))
            if left > 0 and right > 0:            # driving forward: the robot gets closer to the target
                FakeWorld.forward_steps += 1
                FakeWorld.distance_cm = max(15.0, FakeWorld.distance_cm - 3.0)
            self._send(200, b"ok")
        elif path == "/stop":
            self.commands.append((0, 0))
            self._send(200, b"stopped")
        else:
            self._send(404, b"not found")

    def do_POST(self):
        if urlparse(self.path).path != "/v1/chat/completions":
            self._send(404, b"not found")
            return
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        system = body["messages"][0]["content"]
        if "x_center" in system:                   # the vision agent asking where the target is
            answer = {"found": True, "x_center": 0.5, "width": 0.3, "confidence": 0.9}
        else:                                      # the planner asking what the task means
            answer = {"language": "en", "target_en": "red bottle", "target_original": "red bottle",
                      "subgoals": ["search", "approach", "stop"]}
        payload = {"choices": [{"message": {"content": json.dumps(answer)}}]}
        self._send(200, json.dumps(payload).encode(), "application/json")


class EndToEndTests(unittest.TestCase):
    def setUp(self):
        FakeWorld.distance_cm = 100.0
        FakeWorld.forward_steps = 0
        FakeWorld.commands = []
        self.srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeWorld)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_full_run_against_a_fake_robot_and_a_fake_model(self):
        cfg = Config()
        cfg.robot.kind = "http"
        cfg.robot.url = self.base
        cfg.vision.backend = "vlm"
        cfg.llm.provider = "openai"
        cfg.llm.base_url = self.base + "/v1"
        cfg.llm.model = "fake-vlm"
        notes: list[str] = []

        res = run("find the red bottle", cfg, verbose=False, note=notes.append)

        self.assertTrue(res.success, f"{res.reason} (notes: {notes})")
        self.assertGreater(FakeWorld.forward_steps, 0)          # the wheels were told to go forward
        self.assertLessEqual(FakeWorld.distance_cm, cfg.navigator.arrive_cm + 3.0)
        self.assertEqual(FakeWorld.commands[-1], (0, 0))        # and the run ended with the motors stopped
        self.assertEqual(res.safety_vetoes, 0)
        self.assertTrue(any("robot at" in n for n in notes))    # the laptop checked the robot before driving


if __name__ == "__main__":
    unittest.main()
