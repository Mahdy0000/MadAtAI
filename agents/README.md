# agents/

The laptop-side brain, Python package `sphinx1`. Setup and run commands are in the [top-level README](../README.md).

Only the Python standard library is used (plus `tomli` on Python 3.10). Nothing here talks to the network
except the LLM backends, and nothing touches hardware except through `robot.py`.

| Module | Role |
| --- | --- |
| `bus.py` | message bus the agents use to talk (every message is logged) |
| `planner.py` | task to goal (LLM, with a rule-based Arabic/English fallback); approves or vetoes navigator proposals |
| `vision.py` | `Detector` interface, simulator and VLM backends, the vision agent |
| `navigator.py` | observation + ultrasonic distance to motor commands, obstacle avoidance, stall detection |
| `safety.py` | `SafetyGuard`: clamps speeds and drive time, refuses to drive forward into an obstacle, reports every veto |
| `llm.py` | `LLM` interface: Ollama, OpenAI-compatible, mock; `resolve_llm` checks the backend once before a run and falls back to the mock with a clear note |
| `robot.py` | **the hardware seam**: `Robot` interface, `HTTPRobot` for the ESP32-CAM, `SimRobot` (2D simulator) |
| `runner.py` | `build_team` (the one place agents, guard and robot are wired) and the run loop |
| `council.py`, `streaming.py` | the four-voice live discussion, streamed token by token |
| `demo.py`, `webui.py` | the live demo entry point and its browser page on port 8765 |
| `sweep.py` | simulator reach rate over many layouts |
| `config.toml`, `config.py` | settings and the dataclasses behind them |
| `tests/` | the test suite: `python -m unittest discover -s tests -t .` |

The contract the robot has to meet is in [../docs/HARDWARE.md](../docs/HARDWARE.md).
