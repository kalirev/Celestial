# Celestial: hardware, outcomes and how we get there (Dec 30 2026)

Every outcome below comes from hardware already owned; nothing on this list needs another purchase. Each has a method, the tools still to build, and a measurable gate. Dates are 2027 sky events (UTC).

## What the hardware unlocks
| Part | Unlocks | Status |
|---|---|---|
| SV305C main camera | Moon regions, planets (with Barlow), bright deep-sky by stacking | Working; exposure and focus to prove on the Moon |
| 3× Barlow | 0.4″/px at f/13: craters, planets | Owned |
| 0.5× reducer | ~60′ × 35′: the whole Moon in one frame, easier finding | Arrived; focus travel to test |
| SV165 30 mm finder | Aiming near the zenith, where the red dot fails | Mounted, aligned |
| SV105 finder camera | ~2.7° view on the laptop: camera search and solve, then hand-off to the main camera | Arrived; driver and offset calibration to build |
| Erecting prism + reticle eyepiece | Visual aim with a crosshair (backup to the SV105) | Aligned to the main scope |
| Laser collimator | Mirror alignment after every car trip | Collimation checked: good |
| AutoTracker + FTDI cable, 8BitDo pad | GoTo, tracking, abort | Proven; home gate, cable counter |
| RTX 3070 laptop | Local model, processing, training | Proven |

## Outcomes
| # | Outcome | Method | To build | Gate (done when) | When |
|---|---|---|---|---|---|
| 1 | **Moon, release gate** | Native SER clips at 1–2 ms → PlanetarySystemStacker → wavelets; reducer for the whole disc | `exposure_check`, `clip_quality`, `process` job | Clavius chain and Rupes Recta resolved; ~5 km craterlets with the Barlow; 30–60 s stabilised video + raw SER; whole disc | Next clear nights with the Moon up |
| 2 | **Hands-free finding** | SV105 frame → plate solve (wide field) → finder-to-main offset → goto → main camera confirms | SV105 support, offset calibration, frame classifier | 10/10 bright targets land in the main frame first time | Before Jupiter |
| 3 | **Moon by name** | Plate solve or limb fit → lunar feature map for tonight's libration → "go to Tycho" | Lunar feature navigation (Phase 2), mosaic planner | Named feature centred within 2′ | After 1 and 2 |
| 4 | **Jupiter at opposition** | 3× Barlow, ROI crop for fps, 60–90 s clips (rotation), stack + derotate | ROI presets, fps check, `process` for planets | Two belts and the Galilean moons sharp; Great Red Spot when it faces us | Feb 11, 2027 (in Leo) |
| 5 | **Mars at opposition** | Same planetary pipeline | Same | Disc with a polar cap or dark marking | Feb 19, 2027; only ~14″, so a stretch goal |
| 6 | **Bright deep sky** | Plate-solved goto, short subs (2–10 s, alt-az field rotation), stack many in Siril; reducer for big targets | `field_rotation` limit in the capture plan, DSO stacking job | M42 core, M45, M13 and M31's core stacked from ≥ 100 subs | Winter (M42, M45) and spring (M13) |
| 7 | **Saturn at opposition** | Planetary pipeline | — | Rings and Titan | Oct 18, 2027 (in Pisces) |
| 8 | **Satellites / ISS** | SGP4 from TLEs, mount speed test, finder camera tracking | Satellite pass planner, tracking loop | One ISS pass in frame for ≥ 5 s | Phase 2 |
| 9 | **One-command sessions** | Mission runner (state machine): preflight → home → acquire → focus → record → verify → park | Mission runner; lock-on during recording | A whole Moon session from one request, every step verified by a tool | Phase 1 |
| 10 | **v7 model + public release** | Claude Code arena on the simulator; v7 on all 55 tools, real misses, other rigs | Arena harness, `make_v7_data.py`, exams | Routing ≥ 98%, real misses 100%, fabrications 0, safety 100%; then GitHub + Hugging Face | After outcome 1 |

**Not reachable with this gear:** whole constellations. The widest view is 3.4° in the 40 mm eyepiece (2.7° on the SV105), and a constellation spans tens of degrees; that needs a camera lens, not a telescope.

## Order of work
1. **Moon gate** (1): exposure and focus tools, the processing job, then a clear night.
2. **Finder camera** (2): SV105 driver check (`lsusb`, `v4l2-ctl --list-devices`), wide-field solve, offset calibration.
3. **Mission runner** (9) and lock-on during recording.
4. **v7** (10): arena first, baseline v6, then train and gate.
5. **Planets** (4, 5) for Feb 2027, then **deep sky** (6), **Moon by name** (3), **satellites** (8), **Saturn** (7).

## Risks
| Risk | Effect | Mitigation |
|---|---|---|
| Clouds and seeing | Lost nights, soft frames | Many short clips per night, seeing score per clip, record in the gaps |
| Reducer needs more inward focus travel than the focuser has | No whole-disc frame | Fall back to a 2-panel native mosaic |
| SV105 not supported by INDI on Fedora | No camera finder | V4L2 capture in code; visual finder as backup |
| Studio tool search hides tools | Misroutes | Find the setting, merge tools, train v7 in tool-search mode |
| Battery in the desert (~28 W, ~2.5 h) | Short sessions | Dim screen, power bank or station |
