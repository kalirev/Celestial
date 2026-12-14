# Build log #2: building a field-ready rig

Dec 8–14, 2026. A used $55 camera became part of the rig: a driver built from source, every setting tuned to this telescope, a night planned to the minute. Then the first dark-sky night at Joshua Tree tested it, and the Ekos logs explain what went wrong.

![SV305C in the focuser](images/build-02/b-camera-fitted.webp)

## Timeline

| When | Milestone |
|---|---|
| Dec 8, day | Bought a used SVBONY SV305C for $55 (IMX662, 1920×1080, 2.9 µm, GRBG). Tested on the spot. |
| Dec 8, evening | No packaged driver on Fedora: `indiserver` restarted `indi_svbony_ccd` ten times and gave up. A Flatpak detour, then a native build of `libsvbony` (SDK v1.13.4) and `indi-svbony` at tag `v2.2.5` to match libindi. |
| Dec 8, evening | Camera connected only as root; added a udev rule for vendor `f266`. Cap-off and cap-on frames at home: the chain works end to end. |
| Dec 9 | Field manual: pointing, plate solving, planning, presets, every KStars menu. |
| Dec 12, day | Removed a stray Flatpak KStars, locked KStars 3.8.4.1 and libindi 2.2.5 with `dnf versionlock`. Optical trains, plate-solve index files, FOV frames, Joshua Tree locations, catalogs, the Observation Planner, five capture presets, a red-on-black field pack. |
| Dec 12, 7:20–8:30 pm | Pre-flight: removed the leftover CCD Simulator, caught Focus gain at 0, corrected "Track" → "Goto" in the field pack, verified the backup's contents. |
| Dec 12, 11:21 pm | Jumbo Rocks. Goto M45 worked. The setup was moved out of the wind and the mount came back with a shifted home. One preview, 0 stars. Packed up at 12:01 am. |
| Dec 14 | Read the Analyze files and ParkData. Root-caused both failures. |

## The camera

<p>
<img src="images/build-02/b-listing.webp" width="32%">
<img src="images/build-02/b-barlow.webp" width="32%">
<img src="images/build-02/b-eyepiece-40.webp" width="32%">
</p>

On the 500 mm f/4.4 StarBlast the SV305C frames 38′ × 21′; with the 3x Barlow, 13′ × 7′.

## The driver

```
# /etc/udev/rules.d/99-svbony.rules
SUBSYSTEMS=="usb", ATTRS{idVendor}=="f266", MODE="0666"
```

<p>
<img src="images/build-02/d-execlp-loop.webp" width="49%">
<img src="images/build-02/d-dnf-no-match.webp" width="49%">
</p>
<p>
<img src="images/build-02/d-remove-libindi-udev.webp" width="49%">
<img src="images/build-02/d-build.webp" width="49%">
</p>

## First frames

<p>
<img src="images/build-02/f-cap-off.webp" width="49%">
<img src="images/build-02/f-cap-on.webp" width="49%">
</p>

## Configuration

| Area | Setting |
|---|---|
| Versions | KStars 3.8.4.1, libindi 2.2.5, locked with `dnf versionlock` |
| Optical trains | StarBlast Native (500 mm), StarBlast 3x (1500 mm) |
| Plate solving | StellarSolver, index files 4204–4210 (2.5 GB); 3 s, 2×2, gain 250, accuracy 30″ |
| FOV frames | SV305C at 500 and 1500 mm, plus 40mm and 9mm eyepiece circles |
| Locations | JT Jumbo Rocks (1,340 m), JT Cottonwood |
| Presets | `dso-long` 10 s × 120, `dso-short` 2 s × 150, `m42-core` 1 s × 60, `jupiter`, `saturn` (3x train, 640×480 crop) |

<p>
<img src="images/build-02/c-simulators-surprise.webp" width="49%">
<img src="images/build-02/c-versionlock.webp" width="49%">
</p>
<p>
<img src="images/build-02/c-optical-trains.webp" width="49%">
<img src="images/build-02/c-index-files.webp" width="49%">
</p>
<p>
<img src="images/build-02/c-fov-editor.webp" width="49%">
<img src="images/build-02/c-fov-on-map.webp" width="49%">
</p>

## Planning

<p>
<img src="images/build-02/p-whats-up.webp" width="49%">
<img src="images/build-02/p-planner.webp" width="49%">
</p>
<p>
<img src="images/build-02/p-presets-queue.webp" width="49%">
<img src="images/build-02/p-field-pack.webp" width="49%">
</p>

## Pre-flight

<p>
<img src="images/31-ekos-setup-simulator.png" width="49%">
<img src="images/32-profile-three-devices.png" width="49%">
</p>

The telescope command in the sky-map menu is **Skywatcher Alt-Az ▸ Goto**. "Center & Track" only moves the map.

![Goto submenu](images/33-goto-submenu.png)

![Backup verified by reading the config inside it](images/34-backup-verify.png)

## The night, from the Analyze files

Raw files: [`logs/jt-2026-12-12/`](logs/jt-2026-12-12/). `MountCoords` columns: seconds since start, RA°, Dec°, Az°, Alt°, pier side, HA°.

| Time (PST) | Event | Values |
|---|---|---|
| 11:21:21 pm | Ekos started, mount parked | Az 0.00°, Alt 0.04° (level, north) |
| 11:25:54 pm | Unpark, joystick moves | Az up to 23°, Alt up to 13° |
| 11:26:05 pm | Park | Back to Az 0.00°, Alt 0.05°: park works |
| 11:31:46 pm | Goto M45 | Arrived 11:32:03 pm (17 s): Az 250°, Alt 68°; tracking |
| 11:36:05 pm | Last regular position update | The setup is moved out of the wind |
| 11:47:58 pm | `MountState, Error` | after a 12-minute gap |
| 11:55:49 pm | Ekos restarted | Mount reports Az 0.00°, Alt 0.04° while physically on M45 |
| 11:57:23 pm | Park | Slews to Az 346°, Alt 67°, reports "Parked" |
| 12:00:50 am | One 10 s preview | 0 stars, median 1255 ADU, not saved |

![Session 1: Goto, tracking, error](images/37-analyze-session1-error.png)

![Session 2: wrong park, the only preview](images/38-analyze-session2.png)

## Why Park went to the wrong place

Both `ParkData.xml` files, before and after the trip, hold `8388608` for both axes: `0x800000`, the count a Sky-Watcher motor controller sets each axis to at power-on. The stored park means "wherever the mount pointed when it came up". After the move the mount came up still tilted at M45 and reported exactly the home values, so every position after that was off by about M45's position.

![ParkData before and after](images/35-parkdata-and-analyze-list.png)

## Problems and fixes

**Fixed during the build**

| Problem | Cause | Fix |
|---|---|---|
| `indiserver`: `execlp` failed for `indi_svbony_ccd` | Fedora doesn't ship indi-3rdparty | Build `libsvbony` + `indi-svbony` at the tag matching libindi |
| Camera wouldn't connect | USB node not writable by the user | udev rule for vendor `f266`, replug |
| KStars settings "reset" | A Flatpak KStars was launching instead of the native one | Uninstall it; launcher pinned to the native binary; versions locked |
| Every preset held five rows | *Save As* saves the whole queue | Each preset rebuilt alone |
| Geographic entry refused: missing UTC offset | KStars dialog quirk | Re-pick UT offset and DST |
| CCD Simulator still in the profile | Left over from phase 0 | Removed in pre-flight |
| Field pack said "Track" | The driver's menu says Goto | Corrected and reprinted |
| Offline maps routed via Las Vegas | Raw coordinates don't snap to park roads | Navigate to "Skull Rock Parking Area" by name |

**Found in the field**

| Problem | Cause | Fix (next) |
|---|---|---|
| No stars in the only preview | Camera focus never found | Daytime focus on a distant object, tape-mark the focuser |
| Park went to the M45 spot | Setup moved; controller counts restarted at M45 | Park and power off before a move; level, north, power on, sync after |
| No plate solve all night | No sharp stars to solve | Follows from focus |

## Next

1. Daylight focus and tape mark.
2. Park → Unpark → Park at home, from level-north.
3. Balcony night: one solved, framed star.
4. KStars file logging on (Ekos Setup → Logs…: Mount, CCD, Align).
5. Joshua Tree again, one target, set up behind the car from the start.
