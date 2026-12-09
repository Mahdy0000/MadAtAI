import contextlib
import io
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from sphinx1.__main__ import main
from sphinx1.bus import Bus
from sphinx1.config import Config, LLMCfg
from sphinx1.demo import ConsoleSink, run_demo
from sphinx1.llm import MockLLM, OllamaLLM, resolve_llm
from sphinx1.robot import SimRobot
from sphinx1.runner import build_team, run, validate_config
from sphinx1.webui import Hub

SINK_EVENTS = ("round", "start", "token", "end", "note", "event", "finished")


class FakeOllama(BaseHTTPRequestHandler):
    """Only what resolve_llm asks for: GET /api/tags."""

    models: list[str] = []

    def log_message(self, *a):
        pass

    def do_GET(self):
        body = json.dumps({"models": [{"name": m} for m in self.models]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def cli(*argv) -> tuple[int, str, str]:
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(argv))
    return code, out.getvalue(), err.getvalue()


class CommandLineTests(unittest.TestCase):
    def test_simulator_run_exits_zero(self):
        code, out, _ = cli("--task", "find the red bottle", "--quiet", "--seed", "1")
        self.assertEqual(code, 0)
        self.assertIn("SUCCESS", out)

    def test_vlm_with_the_simulator_explains_itself(self):
        code, _, err = cli("--task", "find the red bottle", "--vision", "vlm")
        self.assertEqual(code, 2)
        self.assertIn("real camera frames", err)

    def test_unreachable_robot_explains_itself(self):
        code, _, err = cli("--task", "find the red bottle", "--robot", "http", "--url", "http://127.0.0.1:9")
        self.assertEqual(code, 2)
        self.assertIn("cannot reach the robot", err)

    def test_missing_config_file_is_an_error(self):
        code, _, err = cli("--task", "x", "--config", "no-such-file.toml")
        self.assertEqual(code, 2)
        self.assertIn("no config file", err)


class ValidateConfigTests(unittest.TestCase):
    def test_default_config_is_fine(self):
        self.assertEqual(validate_config(Config()), [])

    def test_vlm_needs_the_real_robot(self):
        cfg = Config()
        cfg.vision.backend = "vlm"
        self.assertTrue(any("real camera frames" in p for p in validate_config(cfg)))

    def test_vlm_on_the_real_robot_is_fine(self):
        cfg = Config()
        cfg.vision.backend = "vlm"
        cfg.robot.kind = "http"
        self.assertEqual(validate_config(cfg), [])

    def test_unknown_values_are_named(self):
        cfg = Config()
        cfg.robot.kind = "wheeled"
        cfg.vision.backend = "magic"
        problems = validate_config(cfg)
        self.assertTrue(any("wheeled" in p for p in problems))
        self.assertTrue(any("magic" in p for p in problems))


class BuildTeamTests(unittest.TestCase):
    def test_vlm_without_a_model_refuses_to_start(self):
        from tests.test_safety import FakeRobot

        cfg = Config()
        cfg.robot.kind = "http"          # the VLM backend belongs on the real robot
        cfg.vision.backend = "vlm"
        cfg.llm.provider = "mock"        # ... but with no model it would see nothing in every frame
        with self.assertRaises(ValueError) as cm:
            build_team(cfg, Bus(), robot=FakeRobot())
        self.assertIn("needs a working vision model", str(cm.exception))

    def test_the_team_always_has_the_safety_guard_on_the_motors(self):
        team = build_team(Config(), Bus(), robot=SimRobot(seed=1))
        from sphinx1.safety import SafetyGuard
        self.assertIsInstance(team.robot, SafetyGuard)
        self.assertIs(team.navigator.robot, team.robot)


class ResolveLLMTests(unittest.TestCase):
    def setUp(self):
        FakeOllama.models = []
        self.srv = HTTPServer(("127.0.0.1", 0), FakeOllama)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()
        self.base = f"http://127.0.0.1:{self.srv.server_port}"

    def tearDown(self):
        self.srv.shutdown()
        self.srv.server_close()

    def test_mock_needs_no_server(self):
        llm, notes = resolve_llm(LLMCfg(provider="mock"))
        self.assertIsInstance(llm, MockLLM)
        self.assertEqual(notes, [])

    def test_ollama_down_falls_back_to_mock_and_says_so(self):
        llm, notes = resolve_llm(LLMCfg(provider="ollama", base_url="http://127.0.0.1:9", model="qwen2.5vl:3b"))
        self.assertIsInstance(llm, MockLLM)
        self.assertTrue(any("not reachable" in n for n in notes))

    def test_model_not_pulled_falls_back_to_mock_and_names_the_pull_command(self):
        FakeOllama.models = ["llama3.2:3b"]
        llm, notes = resolve_llm(LLMCfg(provider="ollama", base_url=self.base, model="qwen2.5vl:3b"))
        self.assertIsInstance(llm, MockLLM)
        self.assertTrue(any("ollama pull qwen2.5vl:3b" in n for n in notes))

    def test_model_present_uses_ollama(self):
        FakeOllama.models = ["qwen2.5vl:3b"]
        llm, notes = resolve_llm(LLMCfg(provider="ollama", base_url=self.base, model="qwen2.5vl:3b"))
        self.assertIsInstance(llm, OllamaLLM)
        self.assertTrue(any("using Ollama" in n for n in notes))


class SinkTests(unittest.TestCase):
    """Every sink must implement every event the demo emits, or a run ends in an AttributeError."""

    def test_console_sink_implements_every_event(self):
        sink = ConsoleSink()
        for name in SINK_EVENTS:
            self.assertTrue(callable(getattr(sink, name, None)), f"ConsoleSink.{name} is missing")

    def test_web_hub_implements_every_event(self):
        hub = Hub()
        for name in SINK_EVENTS:
            self.assertTrue(callable(getattr(hub, name, None)), f"Hub.{name} is missing")

    def test_a_run_with_the_console_sink_finishes_cleanly(self):
        cfg = Config()
        cfg.council.token_delay_s = 0
        cfg.council.step_delay_s = 0
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            res = run_demo("find the red bottle", cfg, [ConsoleSink()], seed=1)
        self.assertTrue(res.success, res.reason)
        self.assertIn("finished: success", out.getvalue())


class GuardedRunTests(unittest.TestCase):
    def test_the_guarded_simulator_still_finds_the_target(self):
        res = run("find the red bottle", Config(), seed=1, verbose=False)
        self.assertTrue(res.success, res.reason)
        self.assertEqual(res.safety_vetoes, 0)


if __name__ == "__main__":
    unittest.main()
