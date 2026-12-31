# Celestial roadmap: closed-loop pointing and tracking

Principle: the model is the interface; the tools are the guarantees. Every action is planned from data, executed, then **verified by an independent sensor** before it's reported. Pointing and tracking work the way spacecraft guidance, navigation and control (GNC) does: estimate where you are, predict where the target will be, correct continuously, and prove it.

Current open issues are listed in `progress-2026-12.md`.

## Sensors (how the system knows where it points)
| Spacecraft analogue | Celestial technique | What it gives |
|---|---|---|
| Star tracker | **Plate solve** (StellarSolver/ASTAP) on the main camera | Absolute pointing to arcseconds, field rotation, true focal length (reducer calibration) |
| Sun/Earth sensor | **Bright-disc centroid** (Moon, planets) | Offset from centre, drift in px/min |
| Terrain-relative navigation | **Lunar feature matching** against an LRO mosaic rendered for tonight's libration and phase | Which part of the Moon is in frame; mosaic panels by name |
| Catalogue cross-ID | **Object recognition** after a solve: NGC/IC/Messier/Tycho/Gaia, planets, satellites (TLE) projected into the frame | "What am I looking at", labels, confusion checks |
| IMU / odometry | Mount encoders, cable-wrap counter | Dead reckoning between fixes |
| Wide-field acquisition | **Finder camera** (SV105 in the SV165, ~2.7°) with a calibrated finder→main offset | Finds targets the main camera's 38′ field misses |

## Control (keeping the target locked)
- **Feed-forward:** the target's own motion from ephemerides: sidereal, lunar, planets, comets, satellites via SGP4. If the driver has no rate for it, small goto corrections on a schedule.
- **Feedback:** measured error from a centroid or solve → proportional correction with rate limits.
- **Estimation:** a Kalman filter on pointing error and drift rate; a mount model (north offset, tube index, base tilt) refined from every sync and solve, saved per site.
- **Lock-on:** acquire → verify → centre → track, reporting ACQUIRING / LOCKED / DRIFTING / LOST / RECOVERING.
- **Safety envelope:** Sun keep-out, altitude limits, cable-wrap limit, zenith warning on alt-az, satellite pass speed check.

## Technique matrix
Each technique has a pre-condition check, an action, an independent verification, and a failure → recovery mapping.

| Tactic | Techniques |
|---|---|
| T1 Prepare | Site/time sync, device discovery, settings apply + read-back, solver self-test, power check |
| T2 Orient | Home check, alignment by plate solve, manual sync, lunar feature fix |
| T3 Acquire | Goto, spiral search with a real-object check, finder-camera acquire, wide field through the reducer |
| T4 Track | Sidereal/lunar/planetary/satellite rate, ephemeris feed-forward, closed-loop lock, drift measurement |
| T5 Capture | Exposure calibration, focus loop, video clips with re-centre, mosaic panels |
| T6 Process | Stack, sharpen, mosaic stitch, quality scoring |
| T7 Verify | Read-back, solve after goto, drift budget, frame content against the plan |
| T8 Recover | Hot-plug → restart INDI, lost target → search/solve, solver fail → centroid, timeout → background job |
| T9 Protect | Sun, altitude, cable wrap, power, abort paths (A button, stop tool, keypad) |

## Validation
1. **Unit and simulation:** FakeBus plus recorded driver property dumps, so naming, range and ordering bugs are caught without hardware.
2. **Replay:** record real sessions (INDI traffic, D-Bus calls, frames) and replay them offline as regression tests.
3. **Indoor hardware-in-the-loop:** connect, park/unpark, goto timing, abort, settings read-back, video fps.
4. **Field acceptance:** a numbered checklist with numeric pass criteria (goto error, drift, solve time, fps, focus metric).
5. **Model exams:** routing, paraphrase/slang/voice-to-text, real misses, refusals and safety, zero fabrication.
6. **Per-night metrics:** pointing error, drift, solves, fps, power draw, failures by technique.

## Phases
- **Phase 0 (done):** background jobs, cable wrap, home gate, site/north tools, real-object detection, lunar-rate fallback, binning order fix.
- **Phase 1:** finder-camera support, frame classifier, limb centring and focus, exposure check, processing job, mission runner, lock-on during recording; v7.
- **Phase 2:** lunar feature navigation, mosaic planner by feature name, satellite tracking.
- **Phase 3:** rig profiles for any scope, mount and camera; other model servers (Ollama, LM Studio, vLLM); packaged release.
