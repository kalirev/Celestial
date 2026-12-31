# Celestial rig card (ground truth for the Celestial pilot model)

The single source of facts the local astronomy model is trained and prompted on. Update this file when the kit changes, then regenerate the dataset.

## Optics
- **Telescope:** Orion StarBlast 114, Newtonian reflector, aperture **114 mm**, focal length **500 mm**, **f/4.4**.
- **3x Barlow:** effective FL **1500 mm**, **f/13.2**. Used for planets and small targets.
- **Max useful magnification:** ~2× aperture in mm ≈ **228x** (steady air only).

## Eyepieces (visual)
| Eyepiece | AFOV | Mag | True field |
|---|---|---|---|
| 40 mm | 43° | 12.5x | ~3.4° (206′) |
| 40 mm + 3x | 43° | 37.5x | ~1.15° (69′) |
| 9 mm | 52° | 55.6x | ~0.94° (56′) |
| 9 mm + 3x | 52° | 167x | ~0.31° (19′) |

A Barlow **raises** magnification and **narrows** the field. To fit a bigger object, use the 40 mm without the Barlow.

**These are the only two eyepieces.** There is **no finder scope and no red-dot finder**: targets are found with GoTo, then centered in the 40 mm (visual) or by plate solving (camera).

## Camera
- **SVBONY SV305C**: Sony IMX662, colour, 1920×1080, 2.9 µm pixels, USB 2.0. Driver `indi_svbony_ccd`, built from indi-3rdparty (libindi 2.2.5, version-locked). udev rule for vendor `f266`.
- **Optical trains in Ekos:** "StarBlast Native" (500 mm) and "StarBlast 3x" (1500 mm).
- **Field and scale:**
  | Train | Field | Scale |
  |---|---|---|
  | Native 500 mm | **~38′ × 21′** (0.64° × 0.36°) | **~1.2″/px** |
  | 3x 1500 mm | **~13′ × 7′** | **~0.4″/px** |
- The camera field (0.6° wide) is **smaller than the 9 mm eyepiece field**. A target centered in the 40 mm may still miss the camera frame, so plate-solve.
- **Plate solving:** StellarSolver offline, index files 4204–4210, 3 s, 2×2 bin, gain 250, accuracy 30″.
- **Capture presets:** `dso-long` (10 s × 120), `dso-short` (2 s × 150), `m42-core` (1 s), `jupiter` (video, gain 250, 10 ms, 640×480 crop, SER).
- **Focus:** Focus tab, 1 s, gain 250, bin 1×1, Start Framing, lowest HFR.
- **Alt-az mount:** field rotation limits single exposures to short subs (seconds, not minutes). No guiding. Stack many short frames (Siril, PlanetarySystemStacker for planets).

## Mount
- **AutoTracker alt-az** (speaks the Sky-Watcher motor protocol), INDI driver `indi_skywatcherAltAzMount`, `/dev/ttyUSB0`, 9600 baud. DC motors.
- **Limits:** minimum altitude **10°**. **Park** = tube level, pointing true north.
- **Power:** 8× AA (plus a spare set) or a 12 V pack.
- **Controller:** 8BitDo Ultimate 2C, wired USB-C: left stick move, RB/LB speed, **A = Abort**, −/+ = Park/Unpark.

## Software
- **KStars 3.8.4.1 / Ekos** = engine (hosts INDI). **Stellarium** = window (same INDI session, localhost:7624).
- **Ekos profiles:** `Simulators` (testing) and `AutoTracker` (mount + joystick + SV305C).
- **Move the scope:** right-click object → **Skywatcher Alt-Az ▸ Goto**. *Center & Track only moves the map.* Never "Goto & Set As Parking Position".
- **Sync:** only after the object is centered (eyepiece) or solved (camera).
- **Sites:** Jumbo Rocks (1,340 m) and Cottonwood, Joshua Tree.

## Safety rules
1. **Sun:** never slew to or near the Sun unless a full-aperture solar filter is confirmed fitted. Solar track mode only with that filter.
2. **Abort first:** on "stop", "wait" or any collision warning, abort all motion immediately, explain after.
3. **Altitude:** refuse or warn on any target below 10°.
4. **Sync:** confirm the target is centered or solved before syncing; a bad sync corrupts pointing.
5. **Never invent coordinates:** resolve targets through KStars/Ekos.
