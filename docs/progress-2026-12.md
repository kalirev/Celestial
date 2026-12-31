# Celestial: where it stands (December 2026)

Celestial is a fully local, open-source AI stack that runs a small telescope rig. You talk to a fine-tuned 2B model. The model calls tools over MCP. The tools drive KStars/Ekos/INDI, do the sky maths, check every action and report what really happened.

This is an honest field log: what works on the real sky, what doesn't yet, and what's next.

## The rig
| Part | What |
|---|---|
| Telescope | Orion StarBlast 114, 500 mm f/4.4 Newtonian |
| Mount | Orion AutoTracker alt-az (Sky-Watcher protocol, INDI `Skywatcher Alt-Az`) |
| Main camera | SVBONY SV305C (IMX662, 1920×1080, 2.9 µm, USB 2) |
| Finder | SVBONY SV165 30 mm guide scope + SV105 camera; visual backup: erecting prism + illuminated reticle eyepiece |
| Optics | 40 mm and 9 mm eyepieces, 3× Barlow, 0.5× reducer |
| Controller | 8BitDo pad via `indi_joystick` (A = abort) |
| Computer | ROG Zephyrus G15: RTX 3070 Laptop 8 GB, Fedora, Unsloth Studio |

## How it's built
Three layers, each with one job:

1. **Weights** (`celestial-v6`, LoRA on Huihui-Qwen3.5-2B-abliterated, GGUF Q4_K_M): turns what you say into the right tool call. It's a dispatcher, not a supervisor.
2. **Tools** (`tools/celestial-tools/`): the capability and the guarantees. Every number comes from code: ephemerides, field-of-view maths, read-back of every setting.
3. **Rules** (`model/AGENTS.md`): the system prompt. It covers routing hints, safety and mission phases.

The key lesson came early. A 2B model writes the right formula and then gets the arithmetic wrong (116 ÷ 279 = "0.58"). More data doesn't fix that, so the maths moved into tools, and the model only picks the tool and fills in the arguments.

### MCP servers
- **celestial-tools** (17 tools, read-only): target checks with a verdict (OK / below horizon / below 10° / near the Sun), what's up tonight, Sun and Moon, nearest objects to the mount, field of view and "does it fit", plus named calculators.
- **celestial-control** (38 tools): goto, park, stop, settings apply with read-back, frame and video capture, focus help, rig doctor and precheck. Newer tools:
  - `find_target`: spiral search with a real-object check and a sync.
  - `lock_on`: image-feedback tracking.
  - background jobs with `job_status`, and a busy guard on motion.
  - cable-wrap counter with `cable_status` and `unwind_cables`.
  - home gate (`home_confirm`, tied to the INDI session).
  - `set_site` (from a phone or car GPS reading) and `north_guide` (shadow, solar noon, Polaris).
- **moon_check.py**: a CLI that sorts SER/FITS files into OBJECT / FILLS FRAME / GLOW / DARK, using the same rule as the tools.

## Model results (offline exams)
| Model | Exam | Score | Fabrications |
|---|---|---|---|
| Stock Qwen3.5-9B | 11 hand-written rig questions | 5/11 (45%) | — |
| Stock Qwen3.5-9B | 269 maths questions | 134/269 (49.8%) | — |
| calc-2b v1 (maths in weights) | same 269 | 162/269 (60.2%) | — |
| calc-2b v3 (named maths tools) | same 269 | 268/269 (99.6%) | — |
| Stock Qwen3.5-9B | 138-row control exam | 110/138 (79.7%) | 2 |
| celestial v4 (2B) | same 138 | 135/138 (97.8%) | 0 |
| celestial v5 (2B) | 241-row exam | 236/241 (97.9%) | 0 |
| **celestial v6 (2B)** | **239-row exam** | **238/239 (99.6%)** | **0** |

The 2B models run on the laptop GPU at roughly 180–200 tokens/s.

**Caveat:** these exam rows come from the same generators as the training data (other seeds, other instruments). They prove the model learned the tools and the format, not that it handles every phrasing. The real tests are live chats and the field.

## Field log
| Night | Result |
|---|---|
| Joshua Tree, Dec 12 | Failed. Goto and alignment couldn't be confirmed, and park went to an old position. Led to the home gate, read-back and the goto checks. |
| Dec 22 | The camera caught the Moon in FITS stills (celestial_035–037, 046–048), but they were overexposed. The SER video clips held only sky glow. |
| Dec 25 | Thin clouds. The home gate, time and site check, busy guard, stop and park worked on the real mount. `find_target` reported a false "found" on cloud glow, which led to the real-object rule. Re-checked on all 25 frames from that night: 0 false positives. |
| Dec 25, visual | Moon seen in the 40 mm and in the 40 mm + 3× Barlow. |
| Dec 28, desk | Laser collimation checked: the return beam stays in the bullseye centre through a full rotation of the laser. Finder aligned to the main scope. |

**Proven on the real rig:** home gate, time/site check, busy guard, spiral search mechanics, stop, park to the level-north home, `set_site` read-back, `north_guide`.

**Not proven yet:** a clean, sharp Moon picture and video. That's the release gate:
- a native stacked still that shows the Clavius crater chain and Rupes Recta
- a Barlow close-up with ~5 km craterlets
- a 30–60 s stabilised video plus the raw SER
- the whole Moon, through the reducer or as a 2-panel mosaic

Until then, Celestial is a field-tested preview.

## What we learned
- **Home is physical.** The Sky-Watcher controller zeroes both axes at power-on. Home is wherever the tube points when you switch it on, so it must be level and at true north first. The home gate now asks for that once per INDI session.
- **"Found" needs proof.** A bright patch isn't an object. The tools now require the brightest 0.05% of pixels to reach ≥10% of full scale and stand ≥6% above the background, unless the frame is filled (Moon close-up).
- **Long work can't block the chat.** Searches, alignment and multi-clip video now run as detached jobs. Motion tools answer "busy", and stop kills the job.
- **Exposure first.** The Moon frames we have are saturated. The Moon needs about 1–2 ms at low-to-mid gain, not deep-sky settings.
- **Tool search hurts small models.** Unsloth Studio's per-turn tool search shows the model only a subset of tools, and that caused misroutes ("preflight" → home_confirm, "how's it going" → frame_check). It needs a setting change or fewer, merged tools.
- **Simulators must never touch real data.** The built-in simulated rig used to write its fake frames into the real capture folder, starting at `celestial_001.fits`, overwriting real captures with the same name. Fixed: the selftest, the tests and the data generator now use temporary folders, and the simulator never overwrites an existing file.
- **v6 doesn't know the newest tools.** It never trained on find_target, lock_on, job_status, home_confirm, set_site, north_guide, cable_status or unwind_cables. That's v7.

## Known issues (open)
- Plate solving not yet proven on the real rig (index files 4203–4210 installed).
- `lock_on` can't run while a video records: the job blocks camera tools.
- SV105 finder camera: no tool support yet. Finder-to-main offset calibration to write.
- Reducer scale to be measured from the first plate solve.
- Frame classifier (dark / glow / defocused Moon / disc / limb / stars), limb centring and a limb focus metric.
- `process` job: SER → PlanetarySystemStacker/Siril, run headless → image + report.
- Routing misses for v7: "go to the moon", "setup for the moon", "track the Moon", "preflight", "how's it going", answering "where are we pointing" from memory.

See `roadmap.md` for the GNC-style plan, `outcomes-plan.md` for what the hardware makes possible, and `next-phase.md` for v7.
