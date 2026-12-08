# Controls

Driving the StarBlast AutoTracker from the laptop, the 8BitDo gamepad, or both.

## Architecture

Every input goes into one INDI server on the laptop. Nothing talks to the mount except INDI.

```
8BitDo controller ─┐
KStars / Ekos ─────┤
Stellarium ────────┼──► INDI server ──► FTDI cable ──► AutoTracker
AI agent (MCP) ────┤
skyctl (planned) ──┘
```

- The **mount driver reads the joystick itself**, so the gamepad works whichever app is in front.
- Touching the stick or pressing **A** always wins. Don't let automation and the stick fight.

## Gamepad: 8BitDo Ultimate 2C

![Gamepad layout](images/07-gamepad-layout.svg)

| Button | INDI # | Action |
|---|---|---|
| **Left stick** | JOYSTICK_1 | Move the scope; speed scales with deflection |
| **A** | BUTTON_1 | **Abort / stop** |
| **LB** | BUTTON_7 | Slower |
| **RB** | BUTTON_8 | Faster |
| **−** | BUTTON_11 | Park |
| **+** | BUTTON_12 | Unpark |
| B | BUTTON_2 | free |
| L4 | BUTTON_3 | free |
| X | BUTTON_4 | free |
| Y | BUTTON_5 | free |
| R4 | BUTTON_6 | free |
| LT / RT | BUTTON_9 / 10 | free |
| Home | BUTTON_13 | free |
| D-pad | AXIS_7 / 8 | unused in 4-way mode |
| Capture, Turbo | — | not reported; never use Turbo in a session |

The 8BitDo's numbering is **not** the usual Xbox order. With the driver defaults, B was Park: one press drove the mount home.

**Where:** INDI → Skywatcher Alt-Az → Joystick tab → right-hand column → Set → Options → Configuration → Save. Motion Control: 4-Way Joystick. Lock Axis: both off. Axis Reverse: **N/S** (set whichever axis is backwards on your mount; reverse in this one place only, not also in Motion Control or Joystick Calibration).

![Joystick mapping](images/23-joystick-mapping.png)

**Sleeping controller:** Joystick tab → Disconnect → Connect. Use USB-C during sessions to avoid it.

## Speed

| Method | Where |
|---|---|
| RB / LB | Steps the slew rate |
| Stick deflection | Small push slow, full push at the selected rate |
| Dropdown | Skywatcher Alt-Az → Motion Control → Slew Rate |

| Task | Rate |
|---|---|
| Final centering in the 9mm | 2x–8x |
| Centering in the 40mm | 16x–32x |
| Across the sky by hand | 128x+ |
| GoTo | automatic |

## Tracking

- GoTo turns tracking on automatically.
- Manual: Main Control → Tracking On/Off.
- Track mode: Sidereal (stars, planets, deep sky), Lunar (Moon), Solar (only with a full-aperture solar filter).

## Laptop (KStars / Ekos)

| Action | How |
|---|---|
| GoTo | Right-click object → Skywatcher Alt-Az → Goto |
| Sync | Center the star → right-click → Sync |
| Find the scope | Right-click → Find Telescope |
| Stop | Right-click → Abort, Main Control → Abort, or gamepad A |
| Search | Ctrl+F → name → right-click → Goto |
| Park / unpark | Right-click, or gamepad − / + |
| Nudge | Motion Control → N / S / W / E |
| Eyepiece framing | Toolbar → FOV symbols |

## Stellarium

- Ekos running (it hosts INDI) → Stellarium Ctrl+0 → Add → INDI, `localhost:7624` → Skywatcher Alt-Az.
- Select an object → Ctrl+1 to slew.
- Stellarium-only: `indiserver indi_skywatcherAltAzMount indi_joystick`, then connect as above. Saved driver configs load automatically.

## Park position and leveling

<p>
<img src="images/05-base-level-bubble.jpg" width="49%">
<img src="images/06-altitude-scale.jpg" width="49%">
</p>

1. Center the **base bubble** (adjust the surface or shim the low side). This makes the axes truly vertical and horizontal, which matters for pointing everywhere in the sky.
2. Tube **level** (phone level on the tube, or the altitude scale at 0) and pointing **true north** (phone compass with True North on, away from the laptop and metal).
3. Power on → Ekos Start. Encoder 8388608 on both axes = the power-on position.
4. To save it explicitly: Unpark → Tracking off → Site Management → Park Options → **Current** → **Write Data** → Options → Save → Park. INDI refuses this while parked.

## Session run order

1. Base level, tube level + north, mount on, gamepad on USB-C.
2. KStars → Ekos → AutoTracker → Start; check the Mount panel and Joystick tab.
3. Unpark (+).
4. Align on 2–3 bright stars spread across the sky: Goto → center with the stick → Sync.
5. Observe: Goto → center → 9mm for detail.
6. Park (−) → Ekos Stop → mount off.

![Mount info](images/25-mount-info.png)
