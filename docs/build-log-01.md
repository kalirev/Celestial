# Build log #1: first light on the laptop

Two days from "how do I use the 9mm?" to a laptop-driven, gamepad-controlled GoTo telescope.

## Timeline

| When | Milestone |
|---|---|
| Oct 24–25 | First Moon session with the 40mm + 3x Barlow, then the 9mm. Worked out the Moon's orientation for Riverside to tell the north limb from the south. |
| Dec 6 | Identified the scope from its tube label (StarBlast 114mm, 500mm FL, f/4.4) and the mount as the AutoTracker, a Synta-built Sky-Watcher alt-az, with HC (RJ12), DC12V and SNAP ports. |
| Dec 6 | Chose a hardwired, native, no-phone setup over the WiFi adapter. Picked an FTDI USB→RJ12 "AZ-GTi EQMOD" cable, and passed on an RS232 cable for APC power strips that would have put ±12V on a 3.3V port. |
| Dec 6 | Installed native `libindi`, KStars/Ekos and Stellarium on Fedora 45. Configured KStars: open catalog profile, Night Vision, eyepiece FOV circles, StarBlast equipment entry. |
| Dec 6 | Found that KStars 3.8.4 ships an Ekos MCP server. Connected an AI agent to it and read rig status against the simulators. |
| Dec 6 | Wrote the plan: use everything that already exists, build only the gaps. |
| Dec 7 | Cable arrived. Raw serial probe: `:e1` → `=020DA1`. The AutoTracker speaks the Sky-Watcher motor protocol. |
| Dec 7 | Ekos AutoTracker profile online (`indi_skywatcherAltAzMount` v1.8). |
| Dec 7 | Added the 8BitDo controller through `indi_joystick`, remapped it, reversed N/S, and set the park position (level, true north). |

![Serial reply](images/10-serial-e1-reply.png)

![Ekos with the AutoTracker online](images/22-ekos-autotracker-online.png)

## Problems and fixes

| Problem | Cause | Fix |
|---|---|---|
| KStars froze and couldn't be closed normally | Catalog download dialog hung on a KDE server 403; Wayland dialog trouble | Killed it by PID; relaunched with `QT_QPA_PLATFORM=xcb`; downloaded catalogs later |
| "Update TLEs" → *Not Found* | Stock `satellites.dat` points at a dead CelesTrak group (`last-30-days`) over http | Copied it into `config/`, deleted the line, switched to https, symlinked it into `~/.local/share/kstars/` |
| AI agent couldn't see Ekos from the project folder | MCP server registered with local scope | Re-registered with user scope |
| MCP slew to M42 failed; mount read 0/0 | New MCP feature; optical train changed mid-session | A direct KStars slew worked, so the issue is in the MCP layer. Re-test pending |
| picocom showed doubled characters and no reply | The HC port is single-wire half duplex, so TX echoes back; hand typing is too slow for the controller | Sent `:e1\r` in one burst with `stty` + `printf` |
| "Ekos requires at least one camera" | Ekos design | CCD Simulator as a placeholder camera |
| Pressing **B** parked the mount | 8BitDo numbering differs from the Xbox default; B was BUTTON_2, which was mapped to Park | Remapped: RB/LB speed, A abort, −/+ park/unpark |
| Controller stopped responding after it slept | Bluetooth reconnect creates a new device handle | Joystick tab Disconnect → Connect; use USB-C during sessions |
| Park position wouldn't save | INDI refuses park changes while parked | Unpark → tracking off → Current → Write Data → Park |
| Heredoc failed in the terminal | fish has no heredocs | `printf` one-liners |

<p>
<img src="images/12-satellites-fix.png" width="100%">
</p>

## Decisions

- **Hardwired over WiFi.** More reliable in the field, and full native control.
- **Ekos is the engine, Stellarium is the window, the controller is the hand at the eyepiece.** Every input goes through one INDI server.
- **Reuse before building.** AI-to-mount plumbing already exists; this project's value is the brain on top.
- **No camera yet.** Upgrade path: collimation tool → UHC filter → 24mm 68° → used planetary camera.
- **Offline-first.** Everything except the AI works with no signal.

## Next

- First outdoor session: level base, 2–3 star alignment, GoTo run, measure slew speed and backlash, set a minimum-altitude limit
- Re-test MCP slews on the real mount; add a read-only token entry
- Stellarium on the same INDI session
- `skyctl preflight` and one-click launchers
