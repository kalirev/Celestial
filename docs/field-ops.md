# Field ops

Which tool for which job, what to fall back to when something breaks, and AI off-grid.

## Who does what

```
 Planning ─────────► Stellarium (visual) + KStars (lists) + AI (session plan)
 Hardware control ─► Ekos (starts INDI, mount, alignment, MCP server)
 Sky window ───────► Stellarium (browsing, framing, showing people)
 Precision work ───► Ekos (sync, plate solve, scheduler, logs)
 Eyepiece hand ────► Gamepad (centering, speed, abort)
 AI ───────────────► Ekos MCP (online) / local LLM (offline)
 Last resort ──────► Mount keypad tracking + red dot + printed charts
```

## When each tool shines

| Scenario | Best tool |
|---|---|
| What will it actually look like? | Stellarium + Oculars plugin |
| Tonight's target list | KStars: What's Up Tonight, Observation Planner, Altitude vs Time |
| Session plan and narration | AI agent, at home |
| Realistic horizon at a site | Stellarium custom landscape |
| Connecting the mount | Ekos |
| Star alignment / sync | Ekos |
| Browsing and click-to-slew | Stellarium on the same INDI session |
| Final centering at the eyepiece | Gamepad |
| Satellite pass preview | Stellarium satellites plugin |
| Satellite mount tracking | KStars/Ekos TLE tracking, or Gpredict + rotctld |
| Printed backup charts | KStars Printing Wizard |

**Rule of thumb:** Ekos is the engine, Stellarium is the window.

## Failure ladder

| If this fails | Fall back to |
|---|---|
| Cloud AI (no signal) | Local LLM on the same MCP server, read-only |
| AI entirely | Pre-made session plan + KStars observing list |
| KStars / Ekos freezes | Stellarium + standalone `indiserver indi_skywatcherAltAzMount indi_joystick` |
| Stellarium crashes | KStars sky map |
| Gamepad dies / sleeps | Laptop controls; Joystick tab Disconnect → Connect |
| INDI / cable / USB | Mount keypad: SET LAT 34, level + north, center, GO to track |
| Laptop dead | Keypad + red dot + printed charts |
| Mount batteries | Spare 8× AA or 12V pack (cold drains them faster) |
| Motors | Release the clutch, push by hand |

## Offline AI

- Ollama with a tool-calling model in the 7–14B range, through an MCP-capable local client, pointed at `http://127.0.0.1:8765/mcp` with the read-only token.
- Noticeably weaker than a cloud model at multi-step tool use: keep it read-only, confirm every slew.
- GPU inference drains the battery; use short bursts.
- Good offline jobs: "what's this object?", "what's next on my list?", "is X above 20° right now?"

## Reliability tooling (first deliverables)

| Tool | Job |
|---|---|
| `skyctl preflight` | `dialout`, cable present, `:e1` reply, time sync, TLE age, catalogs, battery, MCP reachable |
| One-click launchers | Telescope (Ekos), Telescope (Stellarium only), Simulator |
| Config backup | `kstarsrc`, KStars data, INDI configs, Stellarium config (kept out of git) |
| Session log | Targets, notes per night |

## Pre-trip checklist

- [ ] Preflight passes
- [ ] TLEs, comets, asteroids updated
- [ ] Observing list saved; top-10 finder charts printed
- [ ] Stellarium: Oculars plugin, Joshua Tree location and landscape
- [ ] Backup taken
- [ ] Power: 2 sets of AAs or a charged 12V pack; laptop and power bank full
- [ ] Kit: cable, USB extension, gamepad + USB-C cable, red light, layers, table

## On-site run order

1. Table and mount; center the base bubble; tube level and pointing true north (park).
2. Laptop: Night Vision, brightness down. Location → the site.
3. Mount on → Ekos AutoTracker → Start → unpark (+). Stellarium on the same INDI session if wanted.
4. Align on 2–3 bright stars: Goto → center with the stick in the 40mm → Sync.
5. Observe. AI narration if there's signal.
6. Park (−) → Ekos Stop → mount off.
