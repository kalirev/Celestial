# Celestial

> Am I searching or exploring? Or am I just drifting in time and space?

A used **Orion StarBlast 114** on its **AutoTracker** tabletop mount, turned into a laptop-driven, gamepad-controlled, AI-operated GoTo telescope. Native Linux, hardwired, offline-first. A fine-tuned **2B local model** turns plain requests ("park", "slew to Vega", "find the Moon and lock on") into tool calls; the tools drive KStars/Ekos/INDI, do every calculation and verify every action before reporting it.

![KStars in Night Vision with the AutoTracker crosshair](docs/images/20-kstars-night-vision.png)

**Status:** field-tested preview. The release gate is a crystal-clear Moon in a picture and in a video. See [where it stands](docs/progress-2026-12.md).

## What works today

- **GoTo from the laptop.** KStars/Ekos drives the mount through INDI over a USB→RJ12 cable plugged into the hand-controller port.
- **Raw protocol confirmed.** The AutoTracker answers the Sky-Watcher motor command set:

  ![:e1 → =020DA1](docs/images/10-serial-e1-reply.png)

- **Gamepad control.** An 8BitDo Ultimate 2C drives the mount through `indi_joystick`: left stick to slew, RB/LB for speed, A to abort, −/+ to park and unpark.
- **Camera on Linux.** SVBONY SV305C with a hand-built INDI driver, every setting written and read back.
- **A local model that drives the rig.** `celestial-v6` (LoRA on a 2B Qwen3.5, GGUF Q4_K_M) in Unsloth Studio: 238/239 on a rig-control exam, zero invented numbers, ~190 tokens/s on an RTX 3070 Laptop.
- **55 MCP tools.** `celestial-tools` (17, read-only sky and equipment maths) and `celestial-control` (38: goto, park, stop, capture, video, focus help, settings with read-back, target search, lock-on, background jobs, cable-wrap counter, home gate, site from GPS, true north).
- **Safety in code.** Never near the Sun, nothing below 10°, abort first on "stop", sync only from a measurement.
- **Offline-first.** Sky map, catalogs, mount control, model and plans all work with zero signal, for dark-site nights at Joshua Tree.

## Hardware

| | |
|---|---|
| Optical tube | Orion StarBlast 114mm Newtonian, 500mm FL, f/4.4, 1.25" focuser |
| Mount | Orion StarBlast AutoTracker (Synta-built, Sky-Watcher alt-az family), DC motors, 865,050 microsteps/rev |
| Ports | HC (6-pin RJ12, 3.3V TTL single-wire serial), DC12V, SNAP |
| Link | FTDI FT232R USB → RJ12 6P6C ("AZ-GTi EQMOD") cable |
| Main camera | SVBONY SV305C (IMX662, 1920×1080, 2.9 µm, USB 2) |
| Finder | SVBONY SV165 30mm guide scope + SV105 camera; Astromania erecting prism + SVBONY illuminated reticle eyepiece |
| Optics | 40mm, 9mm, 3x Barlow, 0.5x focal reducer, SVBONY laser collimator |
| Controller | 8BitDo Ultimate 2C Wireless |
| Host | Fedora laptop, RTX 3070 Laptop 8 GB |

<p>
<img src="docs/images/01-tube-label.jpg" width="32%">
<img src="docs/images/03-mount-ports-panel.jpg" width="32%">
<img src="docs/images/04-keypad.jpg" width="32%">
</p>

## Software stack

![The model routes; the tools act and verify every step](docs/images/build-03/arch.webp)

`libindi` (`indi_skywatcherAltAzMount`, `indi_svbony_ccd`, `indi_joystick`) · KStars 3.8.4 + Ekos · Stellarium · Unsloth Studio · PlanetarySystemStacker · Siril. KStars and libindi are version-locked.

## Repo layout

```
config/                edited data files (symlinked into ~/.local/share/kstars)
docs/                  plan, setup, field ops, controls, build logs, roadmap, knowledge transfer
tools/celestial-tools/ the MCP servers, helpers and simulator tests
model/                 data generators, exams, LoRA training, the system prompt (AGENTS.md), rig card
scripts/               redact-check.fish (run before every push)
```

`config/satellites.dat` fixes stock KStars satellite updates: the bundled file points at a CelesTrak group that no longer exists (`last-30-days`, 404) and uses http. Copy it over the stock file, or symlink it:

```sh
ln -sf ~/Celestial/config/satellites.dat ~/.local/share/kstars/satellites.dat
```

## Tools: install and test (fish)

```fish
cd ~/Celestial/tools/celestial-tools
uv venv .venv; and uv pip install --python .venv mcp
.venv/bin/python celestial_tools.py --selftest | tail -1
.venv/bin/python celestial_control.py --selftest >/dev/null; and echo selftest OK
for t in tests/test_*.py; .venv/bin/python $t | grep -c FAIL; end
```

Add both servers in Unsloth Studio (MCP → Manage MCP servers): the `.venv` Python as the executable, each script's full path as the argument. The tests run on a simulated rig and never touch hardware or real captures.

## Model: rebuild the data, train, exam

```fish
cd ~/Celestial/model
python3 gen_calc_data.py; and python3 make_tool_data.py --mode named; and python3 make_v6_data.py
python train_lora.py --domain celestial_v6
python3 eval_v6.py --url http://127.0.0.1:8080/v1
```

Every label is computed by code or produced by running the real tools on the simulated rig. Training data and model files stay out of git.

## Docs

| Doc | What's in it |
|---|---|
| [Plan](docs/plan.md) | Goals, architecture, reuse-vs-build gap analysis, roadmap, optics and upgrade options |
| [KStars setup](docs/kstars-config.md) | Every setting, FOV circles, profiles, pre-trip checklist |
| [Field ops](docs/field-ops.md) | Which tool for which job, failure ladder, offline AI |
| [Controls](docs/controls.md) | Laptop, gamepad and Stellarium controls, speeds, tracking, session run order |
| [Build log #1](docs/build-log-01.md) | First two days: timeline, every problem hit and how it was fixed |
| [Build log #2](docs/build-log-02.md) | Building a field-ready rig: SV305C driver from source, full configuration, and the Joshua Tree night root-caused from the Ekos logs |
| [Build log #3](docs/build-log-03.md) | Teaching a 2B model to drive the telescope: 49.8% to 99.6% by moving the maths into tools |
| [Build log #4](docs/build-log-04.md) | First real sky: a home that moved, a search that found clouds, and the control rebuild |
| [Build log #5](docs/build-log-05.md) | New optics, a collimation check, a bug that ate two frames, and where it stands |
| [Where it stands](docs/progress-2026-12.md) | What's proven on the real sky, the exam results, known issues |
| [Outcomes plan](docs/outcomes-plan.md) | What the hardware makes possible, how each goal gets proven, and when |
| [Roadmap](docs/roadmap.md) | Closed-loop pointing and tracking, built like spacecraft GNC |
| [Next phase](docs/next-phase.md) | v6 evaluation and v7, with Claude Code as examiner |
| [Knowledge transfer](docs/knowledge-transfer.md) | The whole project in one place: hardware, software, tools, model, field ops, runbooks |
| [Sources](docs/sources.md) | References used |

## Roadmap

- [x] Mount talks to Linux over USB serial
- [x] Ekos profile, gamepad mapping, park position
- [x] Camera on Linux: SV305C with a hand-built INDI driver, fully configured (v0.2.0)
- [x] Local model: celestial-v6 drives the rig through 55 MCP tools (v0.3.0)
- [x] First real-sky nights; home gate, target search, lock-on, background jobs (v0.4.0)
- [x] Finder scope + camera, focal reducer, collimation checked (v0.5.0)
- [ ] The Moon, crystal clear: stacked still, Barlow close-up, stabilised video, whole disc
- [ ] Hands-free finding with the SV105 finder camera
- [ ] One-command sessions (mission runner)
- [ ] v7 model, exam-gated, then Hugging Face
- [ ] Jupiter and Mars at opposition (Feb 2027)
- [ ] Bright deep sky from stacked short subs
- [ ] Moon by feature name; satellites and the ISS
