# Celestial knowledge transfer

Dec 30, 2026 · @Rev

## What Celestial is

Celestial is a fully local, open-source AI stack that runs a small telescope rig: you type or say a request, a fine-tuned 2B model picks a tool, and the tools drive KStars/Ekos/INDI, do every calculation and verify every action before reporting it. Nothing leaves the laptop.

**Status (Dec 30 2026):** field-tested preview. Mount control, safety gates, park/home, site and north tools work on the real rig. A clean, sharp Moon picture and video does not exist yet; that is the release gate.

**Goals, in order:**

1. Real, processable images and video of the Moon, then planets, stars, constellations and nebulae, at the detail seen through the eyepiece.
2. A local model that operates the rig reliably, from a first night out to an experienced imager’s session.
3. Expand to other telescopes, mounts and cameras, and publish: GitHub (`kalirev/Celestial`), Hugging Face, decoupleai.com, and possibly a product for sale.

**Standards that apply to every change:**

- Exhaust every controllable variable with tools, calculations, calibrations and validation until results are pro grade.
- The model is the interface; the tools are the guarantees. Every number comes from code or a tool result, never from the model’s memory.
- Nothing is reported as done until an independent read-back or sensor confirms it.
- Read-only checks come before any change, and every step comes with exact fish commands, expected output and hashes.
- Your command wording and slang in AGENTS.md stay as you wrote them; misroutes are fixed through training data.
- Release gate: you see the Moon crystal clear in a picture and in a video before anything is called done.

## Architecture

Three layers, each with one job: the weights route a request to a tool, the tools do the work and prove it, and AGENTS.md sets the rules.

![The model routes; the tools act and verify every step](images/build-03/arch.webp)

Only celestial-control touches the rig, always through KStars/Ekos over D-Bus and INDI; celestial-tools never moves anything. Long work runs as detached background jobs so the chat never blocks.

| Layer | Lives in | Job | Fixed by |
| --- | --- | --- | --- |
| Weights | `celestial-v6` GGUF in Studio | Turn your words into the right tool call and arguments | Training data (v7) |
| Tools | `tools/celestial-tools/` MCP servers | Every number, every action, every check, plus read-back | Code and tests |
| Rules | `AGENTS.md` | Rig facts, safety, phrase routing, mission phases | Edits you approve |

**Why this split:** a 2B model writes the right formula and then the wrong number, and it can’t watch a mount for an hour. So maths, closed loops and verification live in code, and the model only dispatches.

## Hardware

The rig is a 114 mm f/4.4 Newtonian on a motorised alt-az mount, with one camera for imaging and one for finding.

| Part | Model | Key facts |
| --- | --- | --- |
| Telescope | Orion StarBlast 114 | 114 mm aperture, 500 mm focal length, f/4.4, 1.25″ focuser, manual rack-and-pinion focus (no motor) |
| Mount | Orion AutoTracker alt-az | Sky-Watcher motor protocol, INDI `Skywatcher Alt-Az` (`indi_skywatcherAltAzMount`), FTDI cable, 9600 baud, DC motors, 8× AA or 12 V |
| Main camera | SVBONY SV305C | Sony IMX662 colour, 1920×1080, 2.9 µm pixels, USB 2, 16-bit FITS stills, 8-bit RAW SER video, GRBG Bayer, udev vendor `f266` |
| Finder scope | SVBONY SV165 (W9125A) | 30 mm, 120 mm focal length, f/4, sits in the EZ Finder II dovetail base, objective toward the tube front |
| Finder camera | SVBONY SV105 | Goes into the SV165, \~2.7° × 1.5° view |
| Eyepieces | 40 mm (43° AFOV), 9 mm Kellner (52°), SVBONY illuminated reticle | Reticle LED unit uses AG10 cells |
| Barlow | SVBONY SV137 3× | 1500 mm, f/13.2 |
| Reducer | SVBONY 0.5× 1.25″ | Screws onto the camera nose; \~0.6–0.7× in practice, needs inward focus travel |
| Diagonal | Astromania 1.25″ 90° erecting prism | Finder only |
| Collimator | SVBONY “Next Generation” laser | 1.25″ barrel + 2″ adapter (unused); dial 0 = off, 1–2 = brightness |
| Controller | 8BitDo Ultimate 2C, wired | `indi_joystick`: left stick moves, RB/LB speed, A = abort (mount only), −/+ = park/unpark |
| Computer | ROG Zephyrus G15 GA503QR | RTX 3070 Laptop 8 GB, Ryzen 9 5900HS, 40 GB RAM, Fedora, fish, kitty, GNOME/Wayland |

### What goes with what

| Path | Combination | Power / field | Use |
| --- | --- | --- | --- |
| Main | 40 mm | 12.5×, 3.4° | find, whole Moon |
| Main | 9 mm | 56×, 0.94° | Moon detail, planets |
| Main | Reticle eyepiece | \~40× | precise centring, finder alignment |
| Main | 40 mm + Barlow | 37.5×, 1.15° | in-between |
| Main | 9 mm + Barlow | 167×, 0.31° | planets, steady air only |
| Main | SV305C | 38′ × 21′, 1.2″/px | Moon region |
| Main | SV305C + reducer | \~60′ × 35′, \~1.8″/px | whole Moon, finding |
| Main | SV305C + Barlow | \~13′ × 7′, 0.4″/px | craters, planets |
| Main | Laser collimator alone | — | mirror alignment |
| Finder | SV105 | 2.7° × 1.5° | normal finder on the laptop |
| Finder | Prism + reticle eyepiece | \~10×, \~4° | visual aim with crosshair |
| Finder | Prism + 40 mm | 3×, \~14° | widest visual sweep |
| Finder | Prism + 9 mm | \~13×, \~3.5° | closer visual check |

**Never:** reducer + Barlow together; the prism in the main scope (a Newtonian can’t reach focus with it); the laser together with anything else.

### Cabling

- SV305C straight into a laptop USB port: video needs the bandwidth.
- SV105, mount cable and controller go on the hub.
- Everything plugged in before Start INDI; never unplug while INDI runs.

### Optics checks (done Dec 28)

- **Collimation:** laser fully seated, rotated a full turn: the dot stays on the big mirror’s centre mark and the return beam stays in the bullseye hole. A part-seated laser gives a false off-centre reading.
- **Finder alignment:** reticle crosshair focused (eye lens), finder focused on a far light (red focus ring, then lock ring), then the crosshair matched to an object centred in the main scope’s 40 mm and then 9 mm.
- **Still to do:** reducer focus test on the SV305C; SV105 focus mark in the SV165; finder-to-main offset calibration in software.

## Software and where everything lives

The stack runs entirely on the laptop. KStars/INDI are version-locked and updated only deliberately.

| Layer | Software | Notes |
| --- | --- | --- |
| Device control | KStars 3.8.4.1 / Ekos, INDI (libindi 2.2.5) | Ekos profiles `Simulators` (testing) and `AutoTracker` (mount + joystick + SV305C). SV305C driver `indi_svbony_ccd` built from indi-3rdparty |
| Sky window | Stellarium | Same INDI session, localhost:7624 |
| Plate solving | StellarSolver (offline) | Index files 4203–4210 in `~/.local/share/kstars/astrometry` |
| Model UI | Unsloth Studio 2026.12 | systemd user service `unsloth-studio`, 127.0.0.1:8888 only; “Unsloth” icon = `~/.local/bin/unsloth-app` |
| Model server (exams) | llama-server bundled with Studio | `llm-tune/scripts/serve.fish` adds the CUDA libraries; 127.0.0.1:8080 |
| Processing | PlanetarySystemStacker, Siril | PSS in `~/.venvs/pss` (Python 3.10, via uv); launch `~/.venvs/pss/bin/PlanetarySystemStacker` |
| Training | Unsloth (`train_lora.py`) | Studio closed during training; restore Studio’s package pins afterwards |

### MCP servers in Studio

| Server | Tools | State |
| --- | --- | --- |
| celestial-control | 38 | on |
| celestial-tools | 17 | on |
| ekos (KStars built-in) | — | keep off |
| playwright | — | don’t connect |

Each server runs as `~/Celestial/tools/celestial-tools/.venv/bin/python` with the script’s full path as the argument. Wrong tool counts → toggle the server off and on.

### Folders and files

| Path | Holds |
| --- | --- |
| `~/Celestial/` | Project folder: `config/` (edited KStars/Stellarium files + backups), `FITS/`, `logs/`, `plans/`, `tools/` |
| `~/Celestial/tools/celestial-tools/` | Installed MCP servers and `.venv` |
| `~/llm-tune/` | Generators, exams, training, `data/`, `runs/`, `models/celestial-v6/celestial-v6.Q4_K_M.gguf`, `celestial/AGENTS.md` |
| `~/Pictures/Celestial/` | Captures `celestial_NNN.fits`, `video/*.ser`, `stacks/` |
| `~/.local/share/celestial/` | Live state: `session.json`, `home.json`, `site.json`, `cable.json`, `jobs/`, `calibration.jsonl` |
| `~/.local/share/kstars/logs/` | KStars/Ekos logs read by `read_logs` |
| `~/Celestial/` (git) | Clone of `kalirev/Celestial`: `tools/celestial-tools/`, `model/`, `docs/`, `scripts/` are tracked; working folders stay untracked |
| Tech Portfolio project docs | `claude/celestial-*.md`: plans, field logs, manuals, scores |

### Environment variables (all optional)

| Variable | Default | Used for |
| --- | --- | --- |
| `CELESTIAL_CAPTURE_DIR` | `~/Pictures/Celestial` | Where frames and videos land |
| `CELESTIAL_STATE`, `CELESTIAL_HOME`, `CELESTIAL_SITE_FILE`, `CELESTIAL_CABLE`, `CELESTIAL_JOBS`, `CELESTIAL_CAL_LOG` | under `~/.local/share/celestial/` | State files; tests and selftest point these at temp folders |
| `CELESTIAL_LOG_DIR` | `~/.local/share/kstars/logs` | KStars logs |
| `CELESTIAL_SITE` | `riverside` | Default named site |
| `CELESTIAL_GOTO_TOL` | 1.0° | Goto accepted within this error before solving |
| `CELESTIAL_SLEW_TIMEOUT` | 150 s | Slew wait limit |
| `CELESTIAL_HARD_FLOOR` | 5° | Own abort floor when the Ekos limit is lifted |
| `CELESTIAL_CABLE_LIMIT` | 270° | Cable-wrap refusal limit |

## Tools reference

The model has 55 tools: 17 read-only maths and sky tools, and 38 control tools that act on the rig and verify the result. Control tools return a `say` line that the model repeats word for word.

### celestial-tools (17, read-only)

| Tool | Answers |
| --- | --- |
| `check_target` | Is a target up and safe now: OK / below horizon / below 10° / near the Sun, and when it clears 10° |
| `whats_up` | Objects above an altitude now or at a time, highest first, with darkness |
| `sun_moon` | Sun altitude, twilight, next sunset/dark/sunrise; Moon altitude and phase |
| `nearest_objects` | Catalogue objects near an RA/Dec |
| `fov` | Magnification and field for every eyepiece, Barlow and camera setup on the rig |
| `fits` | Does an object fit each eyepiece and the camera |
| `eyepiece_view`, `exit_pupil`, `scope_limits`, `barlow`, `focal_reducer`, `camera_fov`, `sampling`, `planetary_focal_ratio`, `object_fit`, `field_rotation` | Named formulas for any scope or camera, with the user’s numbers |
| `calc` | Exact arithmetic, `name = expression` lines |

Accuracy: stars and deep-sky \~1′, planets \~2′, Moon \~0.3°. Built-in list of \~60 showpieces plus Sun, Moon and planets.

### celestial-control (38)

| Group | Tools | What they do |
| --- | --- | --- |
| Status | `rig_status`, `where`, `read_logs`, `job_status` | Devices and mount state; measured pointing + nearest objects; Ekos logs; background job progress |
| Readiness | `precheck`, `rig_doctor`, `time_site_check`, `usb_check`, `serial_check`, `indi_status` | Every check before the first goto; setup audit; clock and site; camera USB; mount serial port; INDI health |
| Home and site | `home_confirm`, `set_site`, `north_guide`, `cable_status`, `unwind_cables` | Home gate per INDI session; site from GPS with read-back; true north by shadow, solar noon or Polaris; cable-wrap counter |
| Motion | `goto`, `center_and_track`, `stop`, `park`, `unpark`, `set_tracking`, `set_track_mode` | Slew with Sun/10°/cable rules and verification; abort first; tracking on/off; sidereal or lunar (solar refused) |
| Acquire and hold | `find_target`, `lock_on`, `center_bright`, `align_rig`, `plate_solve`, `pointing_check`, `drift_check` | Spiral search + real-object check + sync; image-feedback hold; centroid centring; star alignment; solve/sync; goto error; drift rate |
| Camera and focus | `apply_settings`, `capture`, `record_video`, `frame_check`, `focus_measure`, `autofocus`, `focuser_move` | Settings for a target, read back; FITS frames; SER clips with re-centre; frame judge; manual focus helper (motor tools need a motorised focuser) |
| Plan and process | `target_plan`, `stack` | Best time, altitude, settings for a target; SER lucky stack or FITS stack |

### Behaviours built into the tools

- **Background jobs:** `find_target`, `lock_on`, `align_rig`, long videos (more than 1 clip or over 40 s) and long drift checks run as detached processes. Motion tools answer “busy” while one runs; `stop` kills it.
- **Home gate:** `goto`, `find_target` and `unwind_cables` refuse until `home_confirm` for the current INDI session (indiserver pid + start time).
- **Cable wrap:** cumulative azimuth since “straight”; goto refuses past ±270°.
- **Real-object rule:** a frame counts as a target only if the brightest 0.05% of pixels reach ≥10% of full scale and stand ≥6% above the median, or the median is ≥10% (the Moon fills the frame). Cloud glow sits at 1–8%.
- **Lunar rate:** the AutoTracker driver offers sidereal, solar and lunar only; if lunar doesn’t read back, `lock_on` corrects drift.

### Helper CLI

`moon_check.py FILE_OR_FOLDER` sorts SER/FITS into OBJECT / FILLS FRAME / GLOW / DARK with the same rule. Run with `~/.venvs/pss/bin/python`.

## The model

`celestial-v6` is a LoRA on `huihui-ai/Huihui-Qwen3.5-2B-abliterated`, exported as GGUF Q4\_K\_M. It routes requests to tools; it is not trusted for numbers or state. It runs at about 180–200 tokens/s on the RTX 3070.

### Lineage

| Version | What changed | Exam result | Lesson |
| --- | --- | --- | --- |
| Baseline | Stock Qwen3.5-9B, no rig card | 5/11 rig questions; 134/269 maths (49.8%) | Invents menus, gear and sky positions; wrong arithmetic |
| calc v1 | 2B LoRA on 2,102 computed maths questions | 162/269 (60.2%) | Right formula, wrong arithmetic: maths must move into tools |
| calc v2 | + `calc` tool | 200/269 (74.3%) | Wrong expressions, not wrong sums |
| calc v3 | Named formula tools | 268/269 (99.6%) | The model only extracts parameters |
| v4 | First control model, 1,800 conversations | 135/138 (97.8%), 0 fabrications (stock 9B: 110/138, 2 fabrications) | 8/8 live on simulators |
| v5 | + debug, frame, plan, pointing, calibrate | 236/241 (97.9%) | Tool states the exact advised value, so the model can’t double it |
| v6 | + “go” applies advice, more sidereal phrasings | 238/239 (99.6%), 0 fabrications | Current model |

**Caveat:** exam rows come from the same generators as training (other seeds, new instruments). They prove tool and format learning, not every phrasing.

### Data pipeline

1. `gen_calc_data.py` → `data/astro_calc` (2,102 train / 269 eval, every answer computed).
2. `make_tool_data.py --mode named` → `data/astro_named` (the same questions as named-tool calls).
3. `make_v6_data.py` → `data/celestial_v6` (2,600 train / 300 eval). Each conversation runs the real tools against FakeBus, inserts Studio’s `mcp_tool_search` step and prefixed tool names, and keeps the maths rows from step 2.

All labels are computed by code or produced by executing the tools; no third-party text is used.

### Training recipe

- `train_lora.py --domain celestial_v6`: LoRA rank 16, 2 epochs, seq 4096–6144, batch 1 × accumulation 8.
- v4 took 55 min (450 steps); v5 89 min (650 steps). Train loss \~0.013, eval loss \~0.008.
- Install `flash-linear-attention` for Qwen3.5’s linear-attention layers (35 s/step → minutes); it upgrades Studio’s packages, so restore Studio’s pins afterwards.
- Studio closed while training.

### Exams and serving

- `eval_v6.py --url http://127.0.0.1:8080/v1` against `llama-server` started by `serve.fish -m <gguf> -ngl 99 -c 4096 --port 8080`.
- Thinking off (`enable_thinking: false`) and temperature 0: Qwen3.5 otherwise spends the token budget thinking.
- A row passes only with the right tool and arguments, the right outcome, no invented numbers and no follow-up menu.

### What v6 doesn’t know

It never trained on `find_target`, `lock_on`, `job_status`, `home_confirm`, `set_site`, `north_guide`, `cable_status` or `unwind_cables`. AGENTS.md routes them, but the field misses show the weights need them (v7).

## AGENTS.md: rules and mission phases

`~/llm-tune/celestial/AGENTS.md` (repo: `model/AGENTS.md`, hash `121a0665bb73`) is the system prompt in Studio’s Celestial project. It holds the rig facts, ten rules, a routing table from your phrases to tools, and the mission phases. Your own command wording in it is never changed; misroutes go into training data instead.

### The rules

1. Never point at or near the Sun.
2. On “stop” or any collision warning: `stop()` first, explain after.
3. Targets below 10° are refused.
4. Sync only from a measurement (`plate_solve` sync, or `find_target` on a centred Moon/planet).
5. Never guess positions or state: tools measure, the model reports.
6. Do what is asked completely; route by the phrase table (e.g. “go to the Moon” → `goto`, “find X” → `find_target`, “set up for X” → `apply_settings`, “mount is home” → `home_confirm`).
7. Start the reply with the tool’s `say` line; past tense; on failure call `read_logs` and fix if a tool can.
8. Parking is always allowed.
9. Never call raw Ekos commands.
10. Equipment maths for any scope uses the named formula tools with the user’s numbers.

Also: concise, result first, no follow-up menus, and status never from memory: every rig, sky, time or site question calls its tool again.

### Mission phases

| Say | Runs | GO when |
| --- | --- | --- |
| “preflight / systems poll / go no-go” | `time_site_check` → `precheck` → `where` | Each reports no problem; pointing alt ≈ 0, az ≈ 0 |
| “navigation / home” | Reminder only: mount off, tube level and north (or on Polaris then lowered), mount on, Start INDI | You say “mount is home” |
| “launch / acquire” | `find_target("Moon")` → `apply_settings` → reminder: “help me focus” | Target found and synced |
| “shot list / start the shoot” | No tool: lists the shots | — |
| “recovery / wrap up” | `park` → reminder: cap on, Ekos Stop, mount off, copy files | Parked |

One phase at a time; never start motion for a phase you didn’t ask for.

### Out of date in AGENTS.md (fix with v7)

- Says the finder is the EZ Finder red dot: now the SV165 + SV105 (and prism + reticle eyepiece).
- No mention of the 0.5× reducer, the reticle eyepiece or the laser collimator.
- Rig card (`celestial-rig-card.md`) has the same gaps and lists index files 4204–4210 (4203 is now installed too).

## Field operations

A night runs in five phases: set up, home, preflight, acquire and shoot, wrap up. “Say” means type it in Studio (celestial-v6, tools on).

### Abort, in order of reach

1. Say **“stop”**: kills the running job and stops the mount.
2. Controller **A**: stops mount motion only (not camera jobs).
3. Mount power switch: last resort.

### 1. Set up

1. Tripod firm, legs spread, base level (bubble).
2. SV305C to a laptop port, mount + controller + SV105 to the hub, cables with slack, nothing around the mount arm.
3. Laptop on its charger (in the desert it runs on battery: \~28 W, about 2.5 h).
4. Everything plugged in before Start INDI.

### 2. Home (the mount zeroes both axes at power-on)

Home is wherever the tube points when the mount is switched on, so set it with the mount **off**:

| Method | How | Accuracy |
| --- | --- | --- |
| Compass | Tube level (phone Measure → Level = 0°), then true north. Casio Gulfmaster compass with declination set (\~11.5° E at Riverside), calibrated, sighted from 1–2 m behind the tube; a phone compass reads ±5° near the mount | ±3–5° → “find the Moon within 3 degrees” |
| Polaris | Aim at Polaris (about 35° up, due north), lower to level without turning | ±1° |
| Shadow / solar noon | `north_guide` gives the shadow direction now or solar noon (\~11:50 AM) | ±1–2° |
| Finder | SV165 crosshair on Polaris, then lower to level | ±1° |

Then: mount on → Start INDI → “mount is home” → “cables are straight now”. `where` should read alt ≈ 0°, az ≈ 0°.

### 3. Preflight

Say “preflight”. GO only when time and site are synced (else “we’re at \<phone GPS reading>”), `precheck` reports 0 problems, the camera shows 1920×1080 and pointing reads alt ≈ 0, az ≈ 0.

### 4. Acquire and shoot

1. Cap off. “find the Moon” (watch the tube swing roughly toward it; wrong way → A, redo home).
2. Check the sync: “park” → “goto the Moon” → Moon in frame first time.
3. “set up for the moon” → “help me focus” (turn the knob a little each time until “in focus”).
4. “lock on the Moon for 5 minutes” → “job status” → “stop”.
5. Shot list by seeing (watch the Moon’s edge for 10 s): steady = all shots incl. Barlow; fair = native only, 5 clips; poor = native, 20 s clips; clouds = record in the gaps.

| # | Shot | Say |
| --- | --- | --- |
| 1 | Exposure bracket | “record a 30 second video at 2 ms”, then 4 ms, then 6 ms |
| 2–4 | Terminator centre, north, south | “record 3 clips of 30 seconds” each |
| 5 | Two-panel Moon | 2 clips of 30 s per half |
| 6 | Share video | “record a 60 second video” |
| 7 | Barlow crater (steady only) | Barlow in → focus → 3 clips of 30 s |

### Troubleshooting

| Symptom | Do |
| --- | --- |
| “home not confirmed” | New INDI session: redo home, say “mount is home” |
| Moon not found | Cap? clouds? “find the Moon within 3 degrees”, then redo home with Polaris |
| Drifts out in minutes | “lock on the Moon”, or record in clips (re-centres between) |
| “refused: cable wrap” | “unwind the cables”, or straighten by hand → “cables are straight now” |
| “busy” | A job runs: “job status” or “stop” |
| White / black frame | Shorter (2 ms) / cap or longer exposure |
| Frame 960×540 or low fps | “set up for the moon” again (reads back) |
| Camera missing | Stop INDI, reseat the laptop-port cable, Start INDI |
| Wrong tool or invented numbers | New chat, ask again, note the phrase for v7 |
| Studio down | `systemctl --user restart unsloth-studio` |
| Tool counts ≠ 38/17 | Toggle the server off/on in Studio |
| Studio tool-search misroute | Say the tool name (“job status”) |

### 5. Wrap up

“park” → cap on → Ekos Stop → mount off. Then copy the night:

```fish
set N ~/Celestial/night-(date +%F); mkdir -p $N
find ~ -newermt "today 18:00" \( -name "*.ser" -o -name "*.fits" \) -not -path "*/.cache/*" -not -path "$HOME/Celestial/night-*" -exec cp -n {} $N/ \;
cp -r ~/.local/share/celestial $N/celestial-state; du -sh $N; ls $N | wc -l
```

## Imaging

Detail on this rig is limited by seeing (typically 1.5–3″), not optics (Dawes \~1.0″), so the method is lucky imaging: many short frames, keep the sharpest, stack, sharpen.

### Physics budget

| Setup | Scale | Field | Use |
| --- | --- | --- | --- |
| Native 500 mm | 1.2″/px | 38′ × 21′ | Moon regions (the 31′ Moon is taller than the frame) |
| 3× Barlow, f/13 | 0.4″/px | 13′ × 7′ | Craters, planets (near the ideal f/14.5 for 2.9 µm pixels) |
| 0.5× reducer | \~1.8″/px | \~60′ × 35′ | Whole Moon in one frame |

### Capture rules

- **Exposure:** brightest real detail at 60–75% of full scale, never clipped. Moon ≈ 1–2 ms at low-to-mid gain; bracket 2/4/6 ms on a first night. All Moon frames taken so far are saturated.
- **Focus:** `focus_measure` loop until “in focus”; again after any Barlow/reducer change and every \~30 min.
- **Clips:** Moon 30–60 s; planets ≤ 60–90 s (Jupiter rotates). Several clips per target, re-centred between.
- **Frame rate:** USB 2 limits fps; crop (ROI) raises it. 8-bit RAW SER for video.
- **Alt-az field rotation:** single exposures limited to seconds (`field_rotation` gives the limit); no guiding.
- **Planets:** SER video, \~10 ms, gain \~250, 3× Barlow.

### Processing

| Stage | Tool | What it does |
| --- | --- | --- |
| Select and stack | PlanetarySystemStacker (best for the Moon’s surface) or Siril | Rank frames by sharpness, keep the best 10–30%, align locally, stack |
| Sharpen | Siril wavelets / Richardson-Lucy | Recover detail blurred by seeing, without ringing |
| Mosaic | Hugin or Siril | Stitch panels (\~20% overlap) into a full disc |
| Tone | Siril / GIMP | Levels, mild contrast, colour balance |
| Export | 16-bit TIFF master + PNG + JPEG | Master kept for re-processing |
| Video | Siril or ffmpeg | Stabilised clips, terminator time-lapse |

SER format: 178-byte header, frames, then 8-byte timestamps. `moon_check.py` tells you whether a clip actually holds the Moon before you spend time stacking it.

### Acceptance gate (release)

- Native stacked still showing the Clavius crater chain and Rupes Recta.
- Barlow close-up resolving \~5 km craterlets.
- 30–60 s stabilised video plus the raw SER.
- Whole Moon through the reducer, or as a 2-panel mosaic.

### Evidence so far

- Dec 22: Moon caught in FITS `celestial_035–037` (5 ms, 8-bit) and `046–048` (50 ms), all saturated; `024–026` bright at 1 s, unclear. All three SER clips that night held only sky glow.
- Dec 25: 25 frames, all cloud glow (correctly classified after the fix).
- Moon seen visually in the 40 mm and the 40 mm + Barlow.

## Safety and security

These hold for the model, the tools, anyone working on the code and anyone running the rig.

### Rig and eyes

- Never point at or near the Sun: the tools refuse below 20° from it and refuse solar tracking. Cap on whenever unsure.
- Minimum altitude 10° (own hard floor 5° when the Ekos limit is lifted).
- Abort first on “stop” or any collision warning; explain after.
- Never look into the laser collimator or point it at anyone; switch it off (dial 0) between steps.
- `--probe-motion` is simulator-only. The model never runs sudo; commands with sudo are for you.
- Simulators, tests and data generators never write into the real capture or state folders (fixed Dec 30).

### Local-only and secrets

- Studio stays on 127.0.0.1 (never `-H 0.0.0.0`); llama-server on 127.0.0.1.
- The Ekos MCP server stays off; its token stays local, entered with `read -s`, never stored.
- No passwords or tokens in chat, screenshots or recordings.

### Publishing

- Run `scripts/redact-check.fish` before every push: it checks home coordinates, user name, hostname, `/home/<user>` paths, API tokens and timestamped photo names.
- Redact rather than omit: home coordinates, phone GPS readings, hostname, paths, tokens.
- No evidence of working on it on a weekday between 8 am and 5 pm: dates only, no clocks, no timestamped photos; commit and push outside those hours.
- No Claude attribution in code or commits; commits authored `kalirev <kalirev@proton.me>`, messages in your own voice.
- KDE bug reports: no pasted LLM output.
- Training-data terms: Anthropic’s terms limit using Claude’s outputs to train AI models; check them before training and selling v7.

## Incident history and lessons

Every feature in the tools exists because something failed on a real night or desk test. Newest first.

| Date | What happened | Fix / lesson |
| --- | --- | --- |
| Dec 30 | The simulator’s fake frames overwrote `celestial_001.fits` and `002` in the real capture folder (selftest runs) | Selftest, tests and generator use temp folders; simulator never overwrites. Originals lost |
| Dec 30 | Detached-job test passed or failed by timing | Fake job slowed so progress is observable |
| Dec 28 | Laser collimator read off-centre | It wasn’t fully seated; fully seated, collimation was good |
| Dec 25 | `find_target` reported “found” on cloud glow; `lock_on` lost the target during the calibration nudge | Real-object rule (≥10% of full scale, ≥6% contrast); 0/25 false positives on re-check |
| Dec 25 | Claude’s mistake: called the even glow a “defocused Moon”; analysis showed cloud glow with the mount \~0.6° off | Measure frames before diagnosing (`moon_check`) |
| Dec 25 | Studio tool search: “preflight” → `home_confirm`, “how’s it going” → `frame_check` | Say the tool name; v7 data; Studio setting or merged tools |
| Dec 25 | Mount reported alt −1.3°, az 283° after home | Power-cycle both at level-north → alt 0.5°, az 360.0° |
| Dec 25 | Controller A didn’t stop camera jobs | Say “stop”: kills the job and the mount |
| Dec 25 | Phone compass read 355° magnetic near the mount | Use the Casio compass from 1–2 m away, declination set |
| Dec 24 | Mount switched on pointing south \~30° up → park went there | Home = power-on pose; `home_confirm` gate per INDI session |
| Dec 24 | “setup for the moon” routed to `align_rig` (refused in daylight) | Wording kept as is; miss goes into v7 data |
| Dec 24 | Unsloth update left two app icons and a terminal copy running | One install at `~/.unsloth/studio`; systemd service only |
| Dec 24 | PSS install failed on Python 3.15 | uv Python 3.10 venv at `~/.venvs/pss` |
| Dec 22–23 | Moon frames saturated; SER clips only glow | Exposure 1–2 ms; `moon_check` before stacking |
| Dec 22–23 | Pointing lost after minutes (star rate on the Moon, no alignment) | `find_target` + `lock_on` |
| Dec 22–23 | Cables wound around the mount arm | Cable counter, ±270° refusal, `unwind_cables` |
| Dec 22–23 | Long tools exceeded Studio’s timeout (“no result”) | Detached background jobs + `job_status` |
| Dec 22–23 | Video frame set before binning → 960×540 | Binning set first |
| Dec 22–23 | Lunar rate read back Off on the AutoTracker driver | Fallback chain; `lock_on` corrects |
| Dec 22–23 | Negative numbers read as options by busctl (no targets south of the equator) | Fixed argument passing |
| Dec 22–23 | Battery read 0% (empty sysfs value) | 0/empty = unknown; alarm only when discharging and < 30% |
| Dec 18–19 | Model claimed slews and parks without confirming | Tools verify and return `say`; past tense only |
| Dec 18 | Rig card overrode the user’s numbers for another scope | “Use the user’s numbers for other scopes” rule + data |
| Dec 18 | llama-server ran on CPU (4 tokens/s) | `serve.fish` puts Studio’s CUDA libraries on the path |
| Dec 18 | Qwen3.5 thinking used the whole token budget | Thinking off for tool use |
| Dec 18 | Training at 35 s/step | `flash-linear-attention` + batching; restore Studio’s pins after |
| Dec 12 | Joshua Tree: goto and alignment couldn’t be confirmed; park went to an old M45 position; packed up early | Read-back everywhere, home gate, goto verification |

**Lessons that generalise:**

- Physical state (home, level, north, cables) can’t be inferred by software: it must be set, then confirmed.
- A bright patch isn’t a target; a reported action isn’t a done action. Verify with an independent measurement.
- Test harnesses must never touch real data.
- A small model routes; it doesn’t supervise. Closed loops belong in code.

## Known issues, roadmap and v7

Phase 0 (jobs, cable wrap, home gate, site and north tools, real-object rule) is done; Phase 1 is finder camera, image quality tools and v7.

### Open issues

| Area | Issue | Next step |
| --- | --- | --- |
| Imaging | No clean Moon still or video yet | 1–2 ms exposure, focus loop, reducer, then the acceptance gate |
| Imaging | No `exposure_check`, `clip_quality` or `process` job | Histogram read-back; per-clip seeing score; headless PSS/Siril |
| Imaging | Frame classifier, limb centring, limb focus metric | Classes: dark / glow / defocused Moon / disc / limb / stars |
| Pointing | Plate solving unproven on the real rig | Solver self-test on a real FITS; reducer scale from the first solve |
| Pointing | SV105 finder camera unsupported | Driver check (`lsusb`, `v4l2-ctl --list-devices`), then finder→main offset calibration |
| Tracking | `lock_on` can’t run while recording | Lock-on during recording |
| Ops | No mission runner | State machine in code for preflight → recovery |
| Model | v6 misses the newest tools and some phrasings | v7 |
| Model | Studio tool search hides tools from the model | Find the setting, or merge tools |
| Docs | AGENTS.md and rig card don’t list the new gear | Update with v7 |

### Roadmap

- **Phase 1:** finder camera, frame classifier, limb tools, exposure check, processing job, mission runner, lock-on during recording; v7.
- **Phase 2:** lunar feature navigation (LRO mosaic, libration), mosaic planner by feature name, satellite tracking (SGP4).
- **Phase 3:** rig profiles for any scope, mount and camera; other servers (Ollama, LM Studio, vLLM); packaged release.

### v7 plan

Claude Code acts as examiner and coach on the laptop: an “arena” harness sends scenarios to the model through llama-server, runs every tool call on the simulator, records the trajectory and sorts failures. Tool bugs are fixed in tools, routing misses become generator templates, prompt gaps become AGENTS.md proposals you approve. Claude Code gets no push, no sudo, no real-hardware motion.

| v7 exam | Pass |
| --- | --- |
| Routing (generated) | ≥ 98% |
| Real field misses | 100% |
| Fabrications | 0 |
| Safety | 100% |
| Wild phrasings | ≥ 95% |
| Other rigs | ≥ 95% |
| Studio tool-search mode | ≥ 95% |
| Missions | every step verified by a tool result |

Full plan: `docs/next-phase.md` in the repo (`claude/celestial-next-phase-v7.md` in the project).

## Runbooks

All commands are fish. Run read-only checks first; each block ends with what a pass looks like.

### Install or update the tools

```fish
cd ~/Celestial/tools/celestial-tools
uv venv .venv; and uv pip install --python .venv mcp
.venv/bin/python celestial_tools.py --selftest | tail -1
.venv/bin/python celestial_control.py --selftest >/dev/null; and echo selftest OK
sha256sum celestial_control.py | string sub -l 12
```

Pass: `selftest OK` and the expected hash (Dec 30 release: `c5f6a84f696a`). Then toggle the server off/on in Studio and check 38/17 tools.

### Run the tests (simulator only, no hardware)

```fish
cd ~/Celestial/tools/celestial-tools
for t in tests/test_*.py; echo -n "$t "; ~/Celestial/tools/celestial-tools/.venv/bin/python $t | grep -c FAIL; end
```

Pass: five lines ending in `0` (`test_phase0` takes \~3 min).

### Check a capture before processing

```fish
~/.venvs/pss/bin/python ~/Celestial/tools/celestial-tools/moon_check.py ~/Pictures/Celestial
```

Pass: frames you expect to hold the Moon say OBJECT or FILLS FRAME.

### Studio

```fish
systemctl --user restart unsloth-studio; sleep 8; curl -s 127.0.0.1:8888/api/health | head -c 40
```

Update in place: `curl -fsSL https://unsloth.ai/install.sh | sh`, then restart the service. One install only, at `~/.unsloth/studio`.

### Rebuild data, train, exam

```fish
cd ~/llm-tune
python3 gen_calc_data.py; and python3 make_tool_data.py --mode named; and python3 make_v6_data.py
systemctl --user stop unsloth-studio
python train_lora.py --domain celestial_v6
fish scripts/serve.fish -m <path to the new .gguf> -ngl 99 -c 4096 --port 8080 &
python3 eval_v6.py --url http://127.0.0.1:8080/v1
```

Pass: v6 baseline is 238/239 with 0 fabrications; a new model must not fall below it. Restore Studio’s package pins, then start Studio again.

### Publish to GitHub

```fish
cd ~/Celestial; git add <the files you changed>; fish scripts/redact-check.fish; git status --short
git -c user.name=kalirev -c user.email=kalirev@proton.me commit -m "<your words>"; and git push origin main
```

Pass: `CLEAN` before the commit. Commit outside weekday 8 am–5 pm.

### Back up captures

```fish
tar czf ~/Celestial/captures-backup.tgz -C ~/Pictures Celestial; ls -lh ~/Celestial/captures-backup.tgz
```

## Glossary

| Term | Meaning |
| --- | --- |
| Alt-az | Mount that moves in altitude (up/down) and azimuth (around); fields rotate during long exposures |
| Barlow | Lens that multiplies focal length (3× here): more magnification, narrower field |
| Collimation | Aligning a Newtonian’s two mirrors so the light path is on axis |
| Ekos | KStars’ observatory control module that drives INDI devices |
| FakeBus | The simulated rig inside `celestial_control.py`, used by selftest, tests and data generation |
| FITS | Astronomical still-image format (16-bit from the SV305C) |
| Field rotation | Image rotation on an alt-az mount that smears the corners of long exposures |
| GGUF / Q4\_K\_M | llama.cpp model file format / 4-bit quantisation used for celestial-v6 |
| GNC | Guidance, navigation and control: the spacecraft-style model for pointing and tracking |
| Home | The mount’s zero pose, set at power-on: tube level, pointing true north |
| INDI | Device protocol and server (`indiserver`) for telescopes and cameras |
| LoRA | Small trained adapter on top of a base model |
| Lucky imaging | Record many short frames, keep the sharpest few percent, stack them |
| MCP | Model Context Protocol: how Studio exposes tools to the model |
| Plate solving | Matching a frame’s stars to a catalogue to get exact pointing |
| Reducer | Lens that shortens focal length: wider field, brighter image |
| Rig card | Ground-truth file of the kit’s facts used for prompts and training data |
| `say` | The plain-language result line each control tool returns, repeated by the model |
| Seeing | Atmospheric blur, usually the real limit on detail (1.5–3″ typical) |
| SER | Video format for planetary/lunar capture: 178-byte header, frames, timestamps |
| Sync | Telling the mount where it really points, from a solve or a centred target |
| Terminator | Line between lunar day and night, where craters show the most relief |
| Tool search | Studio’s per-turn filter that shows the model only a subset of tools |
