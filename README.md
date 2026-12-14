# Celestial

> Am I searching or exploring? Or am I just drifting in time and space?

A used **Orion StarBlast 114** on its **AutoTracker** tabletop mount, turned into a laptop-driven, gamepad-controlled, AI-connected GoTo telescope. Native Linux, hardwired, no phone apps. The only extra hardware is a ~$20 USB serial cable.

![KStars in Night Vision with the AutoTracker crosshair](docs/images/20-kstars-night-vision.png)

## What works today

- **GoTo from the laptop.** KStars/Ekos drives the mount through INDI over a USB→RJ12 cable plugged into the hand-controller port.
- **Raw protocol confirmed.** The AutoTracker answers the Sky-Watcher motor command set:

  ![:e1 → =020DA1](docs/images/10-serial-e1-reply.png)

- **Gamepad control.** An 8BitDo Ultimate 2C drives the mount through `indi_joystick`: left stick to slew, RB/LB for speed, A to abort, −/+ to park and unpark.
- **AI hook.** The Ekos MCP server built into KStars 3.8.4 is connected to an AI agent, which can read rig status (slews through MCP still being verified).
- **Offline-first.** Sky map, catalogs, mount control and saved plans all work with zero signal, for dark-site nights at Joshua Tree.

## Hardware

| | |
|---|---|
| Optical tube | Orion StarBlast 114mm Newtonian, 500mm FL, f/4.4, 1.25" focuser |
| Mount | Orion StarBlast AutoTracker (Synta-built, Sky-Watcher alt-az family), DC motors, 865,050 microsteps/rev |
| Ports | HC (6-pin RJ12, 3.3V TTL single-wire serial), DC12V, SNAP |
| Link | FTDI FT232R USB → RJ12 6P6C ("AZ-GTi EQMOD") cable |
| Eyepieces | 40mm, 9mm, 3x Barlow |
| Controller | 8BitDo Ultimate 2C Wireless |
| Host | Fedora 45 laptop |

<p>
<img src="docs/images/01-tube-label.jpg" width="32%">
<img src="docs/images/03-mount-ports-panel.jpg" width="32%">
<img src="docs/images/04-keypad.jpg" width="32%">
</p>

## Software stack

```
8BitDo controller ─┐
KStars / Ekos ─────┤
Stellarium ────────┼──► INDI server ──► FTDI cable ──► AutoTracker
AI agent (MCP) ────┤
skyctl (planned) ──┘
```

`libindi` (`indi_skywatcherAltAzMount`, `indi_joystick`) · KStars 3.8.4 + Ekos · Stellarium · all native RPMs.

## Repo layout

```
config/      edited data files (symlinked into ~/.local/share/kstars)
docs/        plan, setup, field ops, controls, build logs, sources
plans/       observing lists (planned)
tools/       skyctl, preflight, launchers (planned)
```

`config/satellites.dat` fixes stock KStars satellite updates: the bundled file points at a CelesTrak group that no longer exists (`last-30-days`, 404) and uses http. Copy it over the stock file, or symlink it:

```sh
ln -sf ~/Celestial/config/satellites.dat ~/.local/share/kstars/satellites.dat
```

## Docs

| Doc | What's in it |
|---|---|
| [Plan](docs/plan.md) | Goals, architecture, reuse-vs-build gap analysis, roadmap, optics and upgrade options |
| [KStars setup](docs/kstars-config.md) | Every setting, FOV circles, profiles, pre-trip checklist |
| [Field ops](docs/field-ops.md) | Which tool for which job, failure ladder, offline AI |
| [Controls](docs/controls.md) | Laptop, gamepad and Stellarium controls, speeds, tracking, session run order |
| [Build log #1](docs/build-log-01.md) | First two days: timeline, every problem hit and how it was fixed |
| [Build log #2](docs/build-log-02.md) | Building a field-ready rig: SV305C driver from source, full configuration, and the Joshua Tree night root-caused from the Ekos logs |
| [Sources](docs/sources.md) | References used |

## Roadmap

- [x] Mount talks to Linux over USB serial
- [x] Ekos profile, gamepad mapping, park position
- [ ] First outdoor alignment and GoTo run; measure slew speed and backlash
- [ ] `skyctl` CLI: `status`, `goto jupiter`, `tonight`, `stop`
- [ ] SkyScanner: live space-activity feeds → scored for this scope and sky → auto-point
- [ ] Observing agent: plans the night, slews, verifies, narrates
- [x] Camera on Linux: SV305C with a hand-built INDI driver, fully configured (v0.2.0)
- [ ] Daytime camera focus mark; one plate-solved, framed star at home
- [ ] Camera phase: plate solving, learned backlash model for a cheap mount
