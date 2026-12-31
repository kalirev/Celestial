# Build log #4: First Real Sky: a Home That Moved, a Search That Found Clouds, and a Rebuild in Code

## TL;DR
celestial-v6 ([the previous report](https://decoupleai.com/writeups/celestial-local-model)) drove the real rig for the first time: real mount, real camera, real sky, real clouds.

**What worked:** gotos landed within 0.01° of the mount's own target, park and abort behaved, 12 of 12 camera settings were written and read back, and the safety rules refused what they should.

**What didn't:** the camera never held the Moon. The mount's idea of "home" was wrong, pointing drifted within minutes, and one night ended with the search reporting the Moon "found" in what turned out to be cloud glow.

Between the nights I rebuilt the control layer the way spacecraft guidance works: set and confirm where you start, search and sync on what you see, hold the target with feedback, and never report success without a measurement.
![The rig outdoors, gamepad wired, ready for the Moon](images/build-04/rig-night.webp "The rig outdoors, gamepad wired, ready for the Moon.")

---

## Night 1, indoors: proving the stack on real hardware
The rig on the desk, the tube at the wall, the Moon at ~92% outside. Every phase was checked by hand against the tools:

| Phase | Result |
|---|---|
| USB and serial | SV305C at 480 Mb/s; mount FTDI cable on `/dev/ttyUSB0` |
| INDI, time, site, precheck | All connected; NTP synced; precheck "ready" |
| Mount | Unpark and park in one move; goto the Moon within 0.008–0.013° of the mount's target; controller A aborts a park mid-move; Vega correctly refused (really at 1.6°) |
| Camera | 3 × 1 s FITS; `frame_check` said "noise only" (right: the tube faced a wall); SER video; stack kept the sharpest 14/54 frames |
| Maths | Moon plan (83° at peak, 2 panels) and Jupiter plan (69°, 104.8 px with the Barlow), checked by hand |
| Settings | **12/12** written and read back from the real SV305C: RAW8, gain 135 of 0–450, 3.46 ms, full frame, 1×1, 500 mm, lunar rate, KStars centred |
| Video | 8-bit 1920×1080 at 10.4–11.1 fps, ~22 MB/s on USB 2 |

---

## Eight bugs only real hardware could show
1. The real Sky-Watcher driver returns RA/Dec but no alt/az, so `precheck` and `where` crashed. Alt/az are now computed from RA/Dec, site and time.
2. Precheck flagged 7 "USB resets". They were one 4 s burst when the driver opens the camera. Now only 3 separate bursts in 30 minutes count as a fault.
3. "Track the Moon" plate-solved the Moon. With no stars to solve, it ran up to 180 s and Studio timed out. Moon and planets now skip the solve and set lunar rate; solves are capped at 60 s.
4. A pressed during park reported "Park failed … error". Now: "Park stopped … it is NOT parked."
5. The focus helper forgot its readings between calls. It now keeps a 2-hour session file.
6. **The video tool wrote `STREAM_EXPOSURE`, but the SV305C's property is `STREAMING_EXPOSURE`.** KStars ignored the write, so "5 ms" videos were really 100 ms, and the tool reported the value it had asked for. That led to `apply_settings`: discover the real property names and ranges from the INDI server, set them, read them back, and report only read-back values.
7. The Barlow tool returned no field numbers, and the model invented "28′ instead of 52′". Every tool now returns a `say` line with its numbers.
8. Moving the camera to another USB port while INDI ran gave `SVB_ERROR_INVALID_INDEX`. The tools now say: Stop INDI → Start INDI (Disconnect/Connect isn't enough).

---

## Night 2, outdoors after midnight
Out on a concrete table, with the laptop on the bench.
![Laptop beside the mount](images/build-04/rig-laptop.webp "Laptop beside the mount.")

"Set up for the moon" applied 11 settings and reported honestly that one **did not stick**: the driver read lunar tracking back as Off. Then "center the moon" answered *"No bright disc in the frame: the target is outside the camera field."* The goto had gone where the mount *believed* the Moon was. The camera's 38′ × 21′ field is narrower than the 31′ Moon is tall, so a degree of pointing error is a miss.

The night's other failures:
- **Pointing lost within minutes:** star rate on the Moon, high altitude, and no alignment.
- **Cables wound** around the mount arm.
- **Long tools timed out.** Alignment, solves and multi-clip videos outlived Studio's tool timeout, which the model read as "no result".
- **The video frame was set before binning,** giving 960×540 after a fresh INDI start.
- **Negative numbers were read as command options** by busctl, so no target south of the equator worked and the −5° park limit silently failed.
- **A false "battery 0%" alarm:** the laptop's sysfs `capacity` field was empty.

---

## The rebuild: guidance, navigation and control
The 2B model is a good dispatcher, but it can't supervise a mount for an hour. So the closed loops moved into code, built like a spacecraft's guidance, navigation and control:

| Problem | New behaviour |
|---|---|
| Home is wherever the tube points at power-on | **Home gate:** `goto` refuses until you confirm "mount is home", once per INDI session (keyed to the indiserver's pid and start time) |
| Site and north are guesses | **`set_site`** takes a phone or car GPS reading in any format, writes it to the mount and reads it back; **`north_guide`** gives true north from the shadow, solar noon or Polaris |
| Target not in the camera | **`find_target`:** goto, then a spiral of camera-field steps (0.8× the field) until a real object is centred, then a sync, and it reports how far off home was |
| Drift | **`lock_on`:** measure → correct → repeat on the camera image for N minutes, calibrated on the mount's own axes |
| Long work blocks the chat | **Background jobs:** detached processes with `job_status`; motion tools answer "busy"; "stop" kills the job |
| Cables | **Cable-wrap counter:** goto refuses past ±270° of azimuth; `unwind_cables`, `cable_status` |
| Lunar rate unsupported | Fallback: named lunar rate → custom rate from the Moon's ephemeris → an honest "lock_on corrects it" |

All of it was tested on the simulated rig first. Example: a search found the Moon 0.69° from where the mount thought it was after 7 frames, synced, then held it for 5 minutes with 3 corrections.

**Why the home gate exists:** once, the mount was switched on while the tube pointed south, about 30° up. That pose became "home", and "park" faithfully went back there. The software can't see that mistake; only the person at the tripod can. So it asks, once per session.

**North by phone:** the phone said 0° true north, but read 355° magnetic beside the mount. Steel and motors bend a compass. I now use a watch compass with declination set, from a metre or two behind the tube, or Polaris.
![Phone compass](images/build-04/compass-0.webp "Phone compass: true north.")
![Phone compass](images/build-04/compass-355.webp "Phone compass: magnetic, beside the mount.")

---

## Night 3, Christmas: thin clouds, then thick
The new tools on real sky for the first time.
- **The home check caught a bad home.** After setup the mount reported alt −1.3°, az 283°. A power cycle at level and north fixed it: alt 0.52°, az 360.0°.
- **Time and site check:** no problems.
- **The busy guard worked:** camera and motion tools refused while a job ran.

![find_target started as a background job](images/build-04/find-started.webp "find_target started as a background job.")

Then the search said **"Found Moon 0.64° from where the mount thought it was after 10 frames"**, centring failed, and the sync didn't confirm.
![The false find, and the misroute before it](images/build-04/false-found.webp "The false find, and the misroute before it.")

I first called it a defocused Moon. I was wrong. The 25 FITS frames from that night tell the truth: the brightest pixels reached only **2.7–5.7% of full scale** over a ~1.3–2% background, at 4 ms and gain 202. That is cloud lit by moonlight. A glow gradient in a frame corner had passed the blob finder.
![One of the frames](images/build-04/glow-frame.webp "One of the frames: glow, no object.")

**The fix is a rule, measured on those frames.** A frame counts as an object only if its brightest 0.05% of pixels reach at least 10% of full scale and stand at least 6% above the background, unless the whole frame is bright (the Moon filling it). On the real frames: **0 false positives out of 25**. The search now keeps going to the next ring instead.
![All 25 frames sit below the new threshold](images/build-04/glow-rule.webp "All 25 frames sit below the new threshold.")

The same glow made `lock_on` fail ("lost the target during the calibration nudge"). It also showed a real bug: a stopped job could overwrite its own "stopped" state. Stopped jobs now exit at their next step, and "stop" also kills stray job processes. A new `moon_check.py` tells me, file by file, whether a SER or FITS actually holds the Moon, before I spend an hour stacking it.

The Moon itself? Through the clouds, by eye, in the 40 mm and in the 40 mm + 3× Barlow.

---

## The model in the field
- **Studio's new tool search** shows the model only a subset of the 55 tools each turn. "How's it going?" went to `frame_check` and "preflight" to `home_confirm`. Saying the tool name ("job status") works around it until the setting or a tool merge fixes it.
- **v6 never trained on the new tools.** AGENTS.md routes them, but the misses go into v7's data: "go to the moon", "setup for the moon", "track the Moon", "preflight", "how's it going", and answering "where are we pointing" from memory.

---

## Lessons
- **Physical state can't be inferred.** Home, level, north and cables are set by a person, then confirmed in software.
- **A bright patch isn't a target, and a reported action isn't a done action.** Both need an independent measurement.
- **Write what the device reads back, not what you asked for.** One wrong property name made every video wrong while the tool said it was right.
- **Own the wrong diagnosis.** "Defocused Moon" sounded right on the night. The frames said clouds, and the fix came from the frames.

---

## Next
[New optics](https://decoupleai.com/writeups/celestial-optics-and-outcomes): new optics (a finder scope with a camera, a focal reducer, a laser collimator), and getting the Moon into the frame for real.

---

The writeup version: [decoupleai.com/writeups/celestial-first-real-sky](https://decoupleai.com/writeups/celestial-first-real-sky)
