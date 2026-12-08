# Plan

An event-driven, self-correcting telescope brain for a used tabletop mount, built natively on Linux.

## Goals

1. **Point anywhere instantly** from a CLI (`skyctl goto jupiter`) or a planetarium app (KStars, Stellarium).
2. **Know what's happening in the sky tonight**: ISS and satellite passes, Jupiter moon events, comets, novae, occultations. Point at them automatically when they're visible and within the scope's reach.
3. **Correct itself** with plate solving and a pointing model.
4. **Talk.** An AI agent plans the night, drives the scope and explains what's in the eyepiece.

**Strategy:** use every existing tool to its limit first (Track A), build only what's genuinely missing (Track B), run both in parallel.

**Sites:** home in Riverside for testing, the Moon and planets. **Joshua Tree on new-moon nights** for deep sky (~34.0°N, 116.2°W, ~3,900 ft; limiting magnitude ~12.5–13 with this scope).

**Principle:** hardwired, native, no phone. The laptop is the only controller.

## Eyepieces on this scope

| Setup | Power | Field | Exit pupil | Best use |
|---|---|---|---|---|
| 40mm | 12.5x | 3.1° | 9.1mm (wastes light; acts like ~88mm aperture) | Sweeping, finding, big clusters, Milky Way |
| 40mm + 3x | 37.5x | ~1° | 3.0mm | Best deep-sky combo |
| 9mm | 56x | 0.9° | 2.0mm | Planetary nebulae, compact clusters, the Moon |
| 9mm + 3x | 167x | 0.3° | 0.7mm | Planets and doubles, steady nights only |

Useful max is ~150–200x. Plastic gearing means backlash: without plate solving, targets land in the 40mm field reliably and in the 9mm field usually.

## Concepts

- **GoTo:** encoder dead reckoning after a 2–4 star alignment.
- **Plate solving:** photograph the field, match the stars to a catalog, get the exact pointing to arcseconds, then sync. Needs a camera.
- **Pointing model:** a correction for mechanical errors, fitted from commanded-vs-actual measurements.

## Track A: what already exists

| Capability | Existing tool | Status |
|---|---|---|
| Sky map and planning | KStars (What's Up Tonight, Observation Planner), Stellarium | ✅ |
| Mount driver | INDI `indi_skywatcherAltAzMount` (GoTo, sync, track, park) | ✅ connected |
| GoTo by name | KStars right-click → Goto; Stellarium Ctrl+1 | ✅ |
| Gamepad | INDI `indi_joystick` | ✅ mapped |
| Plate solving | StellarSolver (Ekos Align), ASTAP, astrometry.net | Needs a camera |
| Pointing model | Ekos Mount Modeler | Needs a camera |
| AI agent control | Ekos built-in MCP server; standalone indi-mcp | ✅ status reads; slews pending |
| Satellite tracking | KStars INDI TLE tracking; Gpredict + Hamlib `rotctld` | To test |
| Ephemeris and events | `skyfield`, `astroplan`; CelesTrak, MPC, AAVSO/CBAT, TNS | Public |
| Capture and stacking | Ekos Capture + live stacking, Siril, FireCapture | Needs a camera |

## Track B: the gaps

| # | Gap | What gets built |
|---|---|---|
| B1 | **SkyScanner**: nothing ingests live space-activity feeds, scores them for this scope, site and sky, and auto-points | Feed ingest → scorer → scheduler → Ekos |
| B2 | **Observing agent**: MCP gives tools, not a brain | Session planning, narration, self-verification, safety gating |
| B3 | **`skyctl` CLI** | Thin Rust CLI over Ekos MCP or INDI |
| B4 | Satellite tracking on a cheap alt-az mount | Measure, then tune or bridge |
| B5 | Backlash and periodic-error learning for plastic gears | Residual logger + compensation (camera phase) |
| B6 | Motor-protocol map of the AutoTracker | Read-only probing, published notes |

Priority: B3 → B1 → B2, then B4, then B5; B6 when convenient.

## Architecture

```
            ┌───────────────────────────────────────────────┐
            │   skyctl CLI │ KStars / Stellarium │ AI agent  │
            └──────┬───────────────┬──────────────────┬─────┘
            ┌──────▼───────────────────────────────────▼─────┐
            │  Celestial brain (Track B): feeds → scorer →  │
            │  scheduler; agent layer (plan / act / verify) │
            └──────┬────────────────────────────────────────┘
            ┌──────▼────────────────────────────────────────┐
            │  Existing stack (Track A): Ekos MCP │ KStars / │
            │  Ekos │ INDI │ StellarSolver / ASTAP │ rotctld │
            └──────┬────────────────────────────────────────┘
                   │ USB serial, 9600 8N1, 3.3V TTL
            ┌──────▼──────────┐      ┌──────────────────┐
            │ AutoTracker     │      │ Camera (later)   │
            └─────────────────┘      └──────────────────┘
```

```
skyctl status | goto jupiter | goto orion | tonight | watch | track iss | stop
```

## Roadmap

**Phase 0: first light**
- [x] Serial access (`dialout`), cable test: `:e1` → `=020DA1`
- [x] KStars configured, catalogs, FOV circles
- [x] AI agent connected to Ekos MCP (simulators)
- [x] Ekos AutoTracker profile, gamepad mapping, park position
- [ ] Outdoor star alignment and GoTo run
- [ ] Measure slew speed (time a 90° slew) and backlash

**Track A**
- [ ] Stellarium on the same INDI session
- [ ] AI on the real mount (read-only token first)
- [ ] Satellite tests: KStars TLE tracking; Gpredict + `rotctld`

**Track B**
- [ ] B3 `skyctl` → B1 SkyScanner v0 → B2 agent tour mode → B6 protocol notes

**Camera phase**
- [ ] Planetary camera; Ekos Align, Mount Modeler, live stacking; B5; agent verifies every slew

## Optics upgrades, in order of impact

All 1.25", all carry over to a future scope except the solar filter.

| # | Upgrade | Why | Rough cost |
|---|---|---|---|
| 1 | Collimation cap or laser | f/4.4 mirrors drift; biggest sharpness gain for the money | $10–30 |
| 2 | UHC / OIII filter | Orion Nebula, Rosette, Lagoon, Veil, especially at a dark site | $60–100 |
| 3 | 24mm 68° wide-field | 21x, ~3.2° field, 5.4mm exit pupil; replaces the 40mm | $60–120 |
| 4 | Zoom eyepiece (7–21 / 8–24mm) | Slew, then zoom without swapping in the dark | $70–150 |
| 5 | 5–6mm planetary eyepiece | 83–100x without the Barlow | $50–100 |
| 6 | Full-aperture white-light solar filter | Sunspots. Never an eyepiece-type solar filter | $30–60 |
| 7 | Planetary camera (used ASI662MC/462MC) | Plate solving, live view, recording | ~$100 used |

## Upgrade the 114 or buy a new scope?

| Option | Approx. price | Light vs now | Fits Celestial? | Verdict |
|---|---|---|---|---|
| Upgrade the 114 (#1–3) | $130–250 | 1x, sharper and wider | ✅ already wired | Do first |
| Sky-Watcher Virtuoso GTi 150P | ~$469–545 | 1.7x | ✅ same Synta protocol and INDI path | Best next scope for this project |
| 8" Dobsonian (Apertura AD8) | ~$700 | 3.2x | ❌ manual push (DIY encoders possible) | Best views per dollar, breaks automation |
| Smart telescope (Seestar) | ~$499–999 | camera only | ⚠️ closed, phone-centric | Skip |

Decide after a few Joshua Tree sessions: if aperture is the limit, upgrade the scope; if it's pointing, buy the camera.

## Guardrails

- Never flash mount firmware; protocol exploration stays read-only.
- Software altitude limits; the tube must never hit the base or arm.
- Block targets within ~15° of the Sun unless a solar-filter flag is set.
- AI gets a read-only token by default; motion needs a control token and confirmation. Gamepad A, laptop Abort and the power switch always stop the mount.
