# MadAtAI

> Mad at AI? Build one that actually does something. A $40 robot with a team of AI agents for a brain.

**Sphinx-1** is the robot's codename. **MadAtAI** is the project: our entry for the **Agentic AI** track at the AI Summit 2026 hackathon (Arab Open University, Dec 28-29, 2026).

You give it a task in Arabic or English ("find the red bottle", "هات لي الزجاجة الحمرا"). A team of agents on a laptop understands it, looks through the robot's camera, argues about the next move, and drives the robot until it reaches the object and stops next to it. The robot is about $40 of parts: a camera, two motors, an ultrasonic sensor. The intelligence runs on the laptop.

**Where the project stands:** the software is finished and tested, in simulation and against a fake robot over the same HTTP API the real one uses. What is left is hardware: wiring, flashing, and the bring-up checklist. See [What is left](#what-is-left).

---

## Run it now (2 minutes, no hardware)

You need **Python 3.10 or newer**. On 3.11+ there is nothing else to install. On 3.10 the only dependency is `tomli`, and `setup.sh` / `setup.ps1` install it for you.

```bash
git clone https://github.com/Mahdy0000/MadAtAI.git
cd MadAtAI/agents
```

**Windows (PowerShell)**

```powershell
.\setup.ps1
.\.venv\Scripts\python.exe -m sphinx1 --task "find the red bottle"
```

**Linux / macOS**

```bash
./setup.sh
. .venv/bin/activate
python -m sphinx1 --task "find the red bottle"
```

**No virtualenv, no pip?** It also runs straight from the folder, as long as `tomli` is importable on 3.10 (3.11+ needs nothing):

```bash
cd agents
python -m sphinx1 --task "find the red bottle"
```

You should see the agents talking to each other and the run end with:

```
SUCCESS: target reached after 89 steps. Target: red bottle
```

The step count changes with the layout. Nothing here touches hardware or the network.

## What the four agents do

| Agent | File | Job | Can it stop the robot? |
| --- | --- | --- | --- |
| **Planner** | `agents/sphinx1/planner.py` | Turns the task (Arabic or English) into a target and a plan, then approves or vetoes every move the navigator proposes | Yes: it vetoes, and it decides when the task is done |
| **Vision** | `agents/sphinx1/vision.py` | Finds the target in each frame and reports `seen`, `bearing` (-1 left to +1 right), `size`, `confidence` | No |
| **Navigator** | `agents/sphinx1/navigator.py` | Turns the observation and the ultrasonic distance into a motor command: spin, turn, approach, avoid, arrive | No: it only proposes |
| **Safety** | `agents/sphinx1/safety.py` | Sits between the agents and the motors. Clamps speeds, limits how long a command may run, refuses to drive forward into something closer than `emergency_cm` | Yes: it refuses the command and stops the motors |

One tick of the loop, in order:

1. **Vision** reads a frame and sends an `observation` to the navigator and the planner.
2. **Navigator** reads that observation plus the ultrasonic distance and sends a `proposal` (`spin`, `turn`, `approach`, `avoid`, `arrived`).
3. **Planner** answers `approve`, or `veto` with a replacement (`hold` or `explore`). It vetoes an `arrived` proposal until it repeats twice, and it forces `explore` after too many turns without finding the target.
4. **Safety guard** checks the approved command against its limits, then it reaches the motors.
5. Repeat until the planner declares the task done or the steps run out.

How the search works: the planner alternates **scanning** (spin in place until the target appears) and **moving to a new spot** (veto the spin so the navigator drives on). The navigator drives straight, backs off and turns when something is in front, and if the target stops looking any bigger while it is driving at it, it sidesteps instead of pushing. Those three rules are what took the simulator from 35 of 40 layouts to all 40.

Every message goes over an in-process message bus, and the transcript you see in the terminal is that bus. In the live demo there is a fifth voice: a **council** where Planner, Vision, Navigator and Safety each talk on their own model, in short rounds, streamed to a web page. The council explains and challenges decisions; it never sends motor commands.

## Commands

Run all of these from the `agents/` folder, with the virtualenv active (`./setup.sh` or `.\setup.ps1` created it).

| What you want | Command |
| --- | --- |
| Run a task in the simulator | `python -m sphinx1 --task "find the red bottle"` |
| Arabic task | `python -m sphinx1 --task "هات لي الزجاجة الحمرا"` |
| A different room layout | `python -m sphinx1 --task "find the red bottle" --seed 7` |
| Just the result, no transcript | `python -m sphinx1 --task "find the red bottle" --quiet` |
| The tests | `python -m unittest discover -s tests -t .` |
| The 40-layout simulator sweep | `python -m sphinx1.sweep` |
| Live page, scripted voices (no model needed) | `python -m sphinx1.demo --web` |
| Live page, four real local models | `python -m sphinx1.demo --council ollama --web` |
| Live demo in the terminal only | `python -m sphinx1.demo --task "find the red bottle"` |
| Real models, no page | `python -m sphinx1 --task "find the red bottle" --llm ollama --model qwen2.5vl:3b` |
| Real robot (see [docs/HARDWARE.md](docs/HARDWARE.md)) | `python -m sphinx1 --robot http --url http://<robot-ip> --vision vlm --llm ollama --model qwen2.5vl:3b --task "find the red bottle"` |

The live page is at **http://localhost:8765**. Type a task in the box (Arabic or English) and press Run. `docs/DEMO.md` has the judges' script and a dry-run checklist.

## Real local models with Ollama

Out of the box every agent runs on a **mock backend**: a rule-based parser and scripted lines, no model, no network, no GPU. That is why the demo runs anywhere, and it is the fallback for everything below.

To use real local models:

1. Install [Ollama](https://ollama.com) and open it (or run `ollama serve`).
2. Pull the models you want:
   ```bash
   ollama pull qwen2.5:3b       # planner
   ollama pull qwen2.5vl:3b     # vision (a vision model: it reads camera frames)
   ollama pull llama3.2:3b      # navigator
   ollama pull gemma2:2b        # safety
   ```
   That is about 9 GB in total and fits together in 12 GB of VRAM. For the single-model CLI path, `qwen2.5vl:3b` or `qwen2.5vl:7b` is enough.
3. Run the demo with `--council ollama`, or the CLI with `--llm ollama --model <model>`.

Model names live in `agents/config.toml` under `[council]` and `[llm]`, or on the command line (`--planner-model`, `--vision-model`, `--navigator-model`, `--safety-model`, `--model`). Any OpenAI-compatible server works too: `--council openai --base-url http://localhost:1234/v1` (LM Studio, vLLM).

**When a model is missing, nothing crashes.** Before a run the backend is checked once:

- Ollama not running, or the model not pulled: the run continues on the mock backend and prints one line saying exactly what to start or pull.
- A council model goes down mid-run: that agent says a scripted line marked `fallback line (model unavailable)` and the demo keeps going.
- A vision call fails mid-run: that frame counts as "not seen", one note is printed, and the robot keeps looking.

Keep the four council models loaded at once so turns do not wait for swaps: `setx OLLAMA_MAX_LOADED_MODELS 4` on Windows, then restart Ollama.

## What is tested, and what is not

| Part | Status |
| --- | --- |
| Agent loop, simulator, tests | **Works.** 78 tests, all passing. CI runs them on Python 3.12 on every push to `main` (`.github/workflows/tests.yml`). |
| Simulator reach rate | **Measured.** All 40 documented layouts (`--seed 1..40`) reach the target within 300 steps; the median run needs 69. On a wider sample, 388 of 400. `python -m sphinx1.sweep` re-measures it. |
| Arabic and English task parsing | **Works** with the rule-based parser (tested). With a real model, untested on a wide range of phrasing. |
| Safety guard | **Works and tested**: speed clamp, drive-time clamp, forward refused next to an obstacle, backing up allowed, unreadable sensor does not block. |
| Real-robot path over HTTP | **Works and tested** against a fake robot that speaks the documented firmware API, with a fake model in place of the real one (`tests/test_end_to_end_fake_robot.py`). |
| Ollama / OpenAI backends | **Tested** against a local fake server, including streaming and the missing-model fallback. Not yet run against your own models on your GPU. |
| Live page | **Works**: four columns, tokens stream in, status line, one run at a time. Tested over HTTP. |
| ESP32-CAM firmware | **Written, never compiled or flashed.** Not verified on hardware. |
| VLM vision on real camera frames | **Written, never run on real frames.** The frames themselves are untested; the plumbing around them is tested. |
| Wiring and pin map | Drawn from the board pinout, not yet built. |

What the robot does when it gets there: it **finds the object and drives up to it**, then stops. There is no gripper or arm in the parts list, so it does not pick anything up.

## What is left

Everything below needs the physical robot. None of it changes the Python code.

| Left to do | Where it is written down |
| --- | --- |
| Build the chassis, wire the motors, sensor and camera | [docs/BOM.md](docs/BOM.md), [docs/WIRING.md](docs/WIRING.md) |
| Flash the ESP32-CAM and note its IP | [firmware/README.md](firmware/README.md) |
| Run the wheels-up failsafe test before the robot goes on the floor | [firmware/README.md](firmware/README.md) |
| Bring the robot up in the order the checklist gives | [docs/HARDWARE.md](docs/HARDWARE.md) |
| Tune turn speeds and camera field of view on the real chassis | `[navigator]` in `agents/config.toml` |
| Try a few local vision models on real frames and keep the one that works | `--vision vlm --llm ollama --model <model>` |

## The hardware seam

Everything that touches motors, sensors or the camera is behind one interface, `Robot`, in **`agents/sphinx1/robot.py`**. The agents, the council, the live page and the tests only ever see that interface and cannot tell the simulator from the real robot.

- **The fake implementation** is `SimRobot` in the same file: a 2D simulator with a ray-cast ultrasonic sensor and a camera with a field of view. The demo and every test run on it.
- **The real implementation** is `HTTPRobot`: a thin client for the ESP32-CAM firmware.
- **The one switch** is `robot.kind` in `agents/config.toml` (`sim` or `http`), read by `make_robot()` in `agents/sphinx1/runner.py`.
- **The contract** a hardware integrator has to meet is written down in **[docs/HARDWARE.md](docs/HARDWARE.md)**: five HTTP endpoints, units, ranges, timing, and the checklist to bring a new robot up.

Different hardware does not need changes to the agents: write another `Robot` subclass and add it to `make_robot()`.

## Project layout

| Path | What |
| --- | --- |
| `agents/` | The laptop-side brain, Python package `sphinx1`. Setup and commands are above. |
| `agents/config.toml` | Every setting, documented inline: robot, LLM, vision, navigator, safety, planner, run, council |
| `agents/sphinx1/robot.py` | **The hardware seam.** `Robot` interface, the HTTP robot client, the simulator |
| `agents/sphinx1/safety.py` | The safety guard between the agents and the motors |
| `agents/sphinx1/planner.py`, `vision.py`, `navigator.py` | The three working agents |
| `agents/sphinx1/council.py`, `streaming.py`, `demo.py`, `webui.py` | The four-voice live demo and its web page |
| `agents/sphinx1/bus.py`, `runner.py`, `config.py`, `__main__.py` | Message bus, wiring, config, CLI |
| `agents/sphinx1/sweep.py` | The 40-layout simulator sweep |
| `agents/tests/` | 78 tests: agents, council, safety, hardware contract, CLI, end to end on a fake robot, and what happens when things go wrong |
| `firmware/sphinx1_cam/` | ESP32-CAM Arduino sketch and `config.h` (Wi-Fi, pins, failsafe) |
| `firmware/README.md` | Exact flashing steps and the hardware bring-up checklist |
| `docs/HARDWARE.md` | The robot contract: what the laptop needs, what an integrator must provide |
| `docs/DEMO.md` | Live demo: setup, dry run, judges' script |
| `docs/BOM.md`, `docs/WIRING.md` | Parts list, wiring diagram, pin map |

## When something breaks

| What you see | What it means | What to do |
| --- | --- | --- |
| `SUCCESS` but the target is never found (always `max steps reached`) | The robot got wedged somewhere the forward sensor could not see and never found its way out: about 3 of every 100 layouts | Try another `--seed`, or `--max-steps 400` for the slowest ones. A known limit of one forward sensor, not a crash |
| `note: Ollama is not reachable at ...` | Ollama is not running | Open the Ollama app or run `ollama serve`, then run again |
| `note: ... the model X is not installed` | That model is not pulled | `ollama pull X` |
| `fallback line (model unavailable)` in the live page | A council model is down or missing | `ollama list` shows what you have. The demo continues without it |
| `note: could not read the distance sensor (...)` | One sensor read failed; the robot drives on as if nothing is in range | Check the wiring if it repeats every step. The run is not stopped by one bad read |
| The run ends with `FAILED: robot error: cannot reach the robot ...` | The robot or the Wi-Fi went away mid-run | The page says `failed`, not `running`. Check power, same Wi-Fi, address. Every read is retried twice first, so one dropped packet does not end a run |
| `error: vision.backend='vlm' looks at real camera frames...` | `--vision vlm` was used with the simulator | Add `--robot http --url ...`, or use `--vision sim` |
| `error: cannot reach the robot at ...` | The laptop cannot see the robot | Same Wi-Fi? Right IP (it prints on the robot's serial monitor)? Robot powered? |
| `error: no config file at ...` | `--config` points at a file that is not there | Use the default `config.toml`, run from `agents/` |
| `ModuleNotFoundError: No module named 'tomli'` | Python 3.10 without the one dependency | `pip install -r requirements.txt`, or use `./setup.sh` |
| `./setup.sh: Permission denied` | The file lost its execute bit | `bash setup.sh` |
| Page at `localhost:8765` shows "a run is already going" | One run at a time | Wait for it to finish, then press Run again |
| Page shows "lost the demo server" | The demo process stopped | Restart `python -m sphinx1.demo --web` and reload the page |
| Port 8765 already in use | Another demo is running | `python -m sphinx1.demo --web --port 8766` |
| A model reply is slow | The models are swapping in and out of VRAM | `OLLAMA_MAX_LOADED_MODELS=4`, or use smaller models (`qwen2.5:1.5b`) |

## License

MIT. See [LICENSE](LICENSE).
