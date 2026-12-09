# The hardware seam: what the robot must provide

The software side of MadAtAI is finished. This document is the boundary between it and the robot: exactly
what the laptop expects from the hardware, and what an integrator has to build and check. If a robot meets
this contract, the agents drive it without any change to the Python code.

Everything below is implemented twice in the repo: once for real (`HTTPRobot` in `agents/sphinx1/robot.py`)
and once as a fake (`SimRobot` in the same file). The fake is what the tests and the demo run on.

## 1. Where the seam is in the code

| Piece | File | What it does |
| --- | --- | --- |
| `Robot` interface | `agents/sphinx1/robot.py` | Four methods: `get_frame()`, `distance_cm()`, `drive(left, right, duration_s)`, `stop()` |
| `SimRobot` | `agents/sphinx1/robot.py` | The fake: a 2D simulator with an ultrasonic sensor and a camera with a field of view |
| `HTTPRobot` | `agents/sphinx1/robot.py` | The real robot: a client for the five endpoints below |
| `make_robot()` | `agents/sphinx1/runner.py` | The only place a config value becomes a robot (`robot.kind = "sim"` or `"http"`) |
| `SafetyGuard` | `agents/sphinx1/safety.py` | Wraps whichever robot is in use and can only refuse or limit commands |

The agents never see `HTTPRobot` or `SimRobot`; they see `Robot`. That is why the same planner, vision,
navigator and safety code runs against both.

## 2. What the laptop needs from the robot (HTTP, port 80)

| Endpoint | Returns | Rules |
| --- | --- | --- |
| `GET /status` | JSON: `{"ip": str, "rssi": int, "uptime_s": int, "distance_cm": float}` | Used once before a run (`HTTPRobot.ping`) so a wrong address is caught before the wheels move. Any extra keys are fine |
| `GET /jpg` | One JPEG frame, `Content-Type: image/jpeg` | Must start with the JPEG header (`FF D8`). QVGA 320x240 or VGA 640x480 both work. The laptop rejects anything that is not a JPEG with a readable error |
| `GET /distance` | Plain text number of centimetres, e.g. `42.5` | **`-1` means no echo** (nothing in range). Anything closer than 400 cm is useful; the navigator uses `stop_cm` (18 cm) and the guard uses `emergency_cm` (10 cm) |
| `GET /drive?l=<int>&r=<int>` | Anything; the body is ignored | Wheel speeds, `-255..255`, positive = forward. The laptop sends a command every `robot.step_s` (default 0.25 s) and calls `/stop` after each one |
| `GET /stop` | Anything | Both motors to zero, immediately |
| `GET /stream` | MJPEG | Optional. Not used by the agents; it is there so you can aim the camera from a browser |

Values that are wrong in a way the laptop can detect are reported, not guessed: a non-JPEG frame, a
non-numeric distance, a `/status` that is not JSON, an HTTP error and an unreachable address each produce
one clear line naming the URL and what to check.

A read that fails at the network level is retried twice (after 0.1 s and 0.25 s) before the laptop gives
up, because one dropped packet over Wi-Fi should cost a retry, not the run. Every endpoint is idempotent
(set the speeds, stop, read a frame), so a retry cannot double a command. If the robot is really gone, the
run ends with one line - `robot error: cannot reach the robot at ...` - and the live page shows `failed`
instead of staying on `running`. A single unreadable distance reading does not end anything: the navigator
drives on as if nothing is in range and says so once.

## 3. Timing budget

| Thing | Value | Why |
| --- | --- | --- |
| One drive command | `robot.step_s`, default 0.25 s | Long enough to move, short enough to react |
| Robot failsafe | `CMD_TIMEOUT_MS`, 600 ms in `config.h` | If commands stop arriving (Wi-Fi gone, laptop asleep, process killed), the robot stops itself |
| Sensor read | under about 50 ms | The HC-SR04 times out after 25 ms, so a missing echo costs no more than that |
| Camera frame | under about 300 ms | One frame per step; slower frames slow the loop but do not break it |
| Guard: longest command | `safety.max_step_s`, default 0.5 s | A bug cannot hold the motors on for longer than this |

The failsafe in the firmware is deliberately shorter than nothing else in the system: it is the last line of
defence and it does not depend on the laptop being healthy.

## 4. Two independent safety layers

1. **Laptop side, `SafetyGuard`** (`agents/sphinx1/safety.py`), between the agents and the motors:
   - clamps every wheel speed to `safety.max_pwm` (default 200 of 255)
   - clamps every drive command to `safety.max_step_s` (default 0.5 s)
   - refuses to drive forward when the ultrasonic sensor reads closer than `safety.emergency_cm` (10 cm), and stops the motors instead
   - still allows backing up and turning in place next to an obstacle, which is how the robot escapes
   - does not block on a sensor it cannot read, and says so once
   - writes every veto to the bus as a `safety_veto` message, so it shows in the transcript
2. **Robot side, the firmware** (`firmware/sphinx1_cam`):
   - stops the motors when no `/drive` arrives for 600 ms
   - refuses a forward `/drive` when the sensor reads closer than `STOP_CM` (15 cm), and answers `blocked`

The two layers do not share state and do not need each other. If the laptop freezes, the firmware stops the
robot. If a model says something reckless, the guard refuses it before it leaves the laptop.

## 5. What the fake implementation proves

- `agents/tests/test_hardware_contract.py` stands up a fake robot on localhost that answers the endpoints
  above and drives the real `HTTPRobot` against it, including the failure cases.
- `agents/tests/test_end_to_end_fake_robot.py` goes further: a fake robot **and** a fake model, then the real
  stack over HTTP. It parses the task, asks the model, gets a detection, drives forward, watches the distance
  fall, confirms arrival twice, and stops. That test is the reason we can say the software is finished.

If you change `HTTPRobot`, run those two files. If you change the contract, change this document.

## 6. Checklist for the hardware integrator

Print this and tick it off in order. Do not skip ahead.

1. [ ] Parts on the bench: ESP32-CAM, L298N, 2WD chassis, HC-SR04, 2x 18650, buck converter (see `docs/BOM.md`)
2. [ ] Wired per `docs/WIRING.md`, all grounds joined, echo through the 1k/2k divider, ENA/ENB jumpers on
3. [ ] Firmware flashed, `camera ok` and `READY. Robot address: http://...` on the serial monitor, address written down
4. [ ] `http://<robot-ip>/status` in a browser shows JSON with `distance_cm`; `/stream` shows video
5. [ ] **Wheels off the ground:** `http://<robot-ip>/drive?l=150&r=150` spins them, and they stop by themselves within about a second
6. [ ] **Failsafe test** (`firmware/README.md`): with the wheels turning, kill the laptop's Wi-Fi. They must stop within about a second. If they do not, stop and fix it before anything else
7. [ ] Hand in front of the sensor: `/distance` reports a plausible number, and `-1` when nothing is in range
8. [ ] Laptop and robot on the same Wi-Fi, then from `agents/`:
       `python -m sphinx1 --robot http --url http://<robot-ip> --vision sim --task "find the red bottle"`
       This drives with the simulator's idea of vision but the real motors. Use it to check direction and speed
       while nothing else is unknown. Stop it if a wheel is inverted, and fix `LEFT_INVERT` / `RIGHT_INVERT`
9. [ ] Pull a vision model: `ollama pull qwen2.5vl:3b`, then
       `python -m sphinx1 --robot http --url http://<robot-ip> --vision vlm --llm ollama --model qwen2.5vl:3b --task "find the red bottle"`
10. [ ] On the floor, slow: lower `navigator.speed` and `navigator.turn_speed` in `config.toml` for the first runs
11. [ ] Tune `navigator.center_tolerance`, `stop_cm` and `arrive_cm` to the chassis and camera angle
12. [ ] Run the demo page against the robot: `python -m sphinx1.demo --council ollama --web --robot http --url http://<robot-ip> --vision vlm --llm ollama`

## 7. What the software does not need from you

- No changes to `planner.py`, `vision.py`, `navigator.py`, `council.py`, `demo.py`, `webui.py` or `safety.py`
- No new config keys: everything the robot affects is already in `[robot]`, `[navigator]` and `[safety]`
- No model on the robot: inference stays on the laptop

## 8. Different hardware

Write another `Robot` subclass in `agents/sphinx1/robot.py` with the same four methods, add it to
`make_robot()` in `runner.py`, and add a config value for it. Nothing else changes. If your robot speaks a
different protocol, keep the units: centimetres for distance, `-255..255` for wheel speed, seconds for
command duration, `-1` (or `math.inf`) for no echo.
