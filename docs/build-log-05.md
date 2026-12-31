# Build log #5: New Optics, a Collimation Check, and a Bug That Ate Two Frames: Where Celestial Stands

## TL;DR
Three nights showed the rig's problems were optical as much as software: no usable finder near the zenith, a camera field narrower than the Moon, and a mirror alignment nobody had checked since the scope rode in a car. So I added six parts for **$229.94**:
- a 30 mm guide scope as a finder, with a camera of its own
- an erecting prism and an illuminated crosshair eyepiece for the finder
- a 0.5× focal reducer
- a laser collimator

On the desk the collimation checked out, and the finder was aligned to the main scope. While packaging the project for release, the test suite caught a bug that had already destroyed two real frames.

**Where it stands:** the software is field-tested, the optics are ready, and a clean picture and video of the Moon, the release gate, is the next night's job.
![The new parts](images/build-05/unboxed.webp "The new parts.")

---

## Why these parts
| Problem from the nights | Part | Price |
|---|---|---|
| The EZ Finder red dot is unusable near the zenith; the camera's 38′ field misses the Moon by a degree | SVBONY SV165 30 mm guide scope (120 mm, f/4) as a finder | $57.99 |
| Finding should be automatic, not by eye | SVBONY SV105 camera in the SV165: a ~2.7° × 1.5° view on the laptop | $59.99 |
| Comfortable, upright view through the finder | Astromania 1.25″ 90° erecting prism | $27.99 |
| Precise centring by eye | SVBONY illuminated reticle eyepiece | $36.99 |
| The 31′ Moon is taller than the 21′ frame | SVBONY 0.5× 1.25″ focal reducer (~60′ × 35′ field) | $19.99 |
| f/4.4 mirrors that travel in a car, alignment unknown | SVBONY laser collimator | $26.99 |

The SV165 slides straight into the existing EZ Finder II dovetail base, objective toward the tube's front.
![SV165 in the finder base](images/build-05/sv165-base.webp "SV165 in the finder base.")

---

## What couples with what
| Path | Combination | Power / field | Use |
|---|---|---|---|
| Main | 40 mm | 12.5×, 3.4° | find, whole Moon |
| Main | 9 mm | 56×, 0.94° | Moon detail, planets |
| Main | Reticle eyepiece | ~40× | precise centring, finder alignment |
| Main | 9 mm + 3× Barlow | 167×, 0.31° | planets, steady air only |
| Main | SV305C | 38′ × 21′, 1.2″/px | Moon regions |
| Main | SV305C + reducer | ~60′ × 35′, ~1.8″/px | whole Moon, finding |
| Main | SV305C + Barlow | ~13′ × 7′, 0.4″/px | craters, planets |
| Main | Laser collimator alone | — | mirror alignment |
| Finder | SV105 | 2.7° × 1.5° | camera finder on the laptop |
| Finder | Prism + reticle eyepiece | ~10×, ~4° | visual aim with a crosshair |
| Finder | Prism + 40 mm | 3×, ~14° | widest visual sweep |

**Never:**
- the reducer and the Barlow together
- the prism in the main scope (a Newtonian can't reach focus with it)
- the laser together with anything else

The main camera goes straight into a laptop port, because video needs the bandwidth; the finder camera, mount and gamepad go on the hub.

---

## Collimation: check the tool before the mirrors
![Laser collimator](images/build-05/collimator.webp "Laser collimator.")
The laser's first reading looked bad: the returning beam landed beside the bullseye's centre hole, about one ring off.
![First reading, laser not fully seated](images/build-05/return-beam.webp "First reading, laser not fully seated: the return beam one ring off the centre hole.")

The laser wasn't fully seated in the focuser. Fully seated, I rotated it through a full turn. The dot stayed on the primary's centre mark, with only the slight wobble of focuser play, and the returning beam stayed in the bullseye's centre hole the whole way round. **The mirrors were already aligned.** Nothing needed adjusting.
![Looking down the tube during the first, part-seated reading](images/build-05/front-view.webp "Looking down the tube during the first, part-seated reading: the dot near the primary's centre ring.")

The routine, in order:
1. Check the laser itself by rotating it (a dot that circles means the laser is off-axis; then aim for the circle's centre).
2. Secondary screws until the dot sits in the primary's centre ring.
3. Primary screws, a quarter turn at a time, until the return beam drops into the centre hole.
4. Re-check the secondary.

---

## Finder alignment
1. Focus the reticle eyepiece's crosshair with its eye lens.
2. Focus the SV165 on a distant light with its focus ring, then lock it and mark the ring.
3. Centre the same light in the main scope's 40 mm, then 9 mm, and adjust the finder until the crosshair sits on it.

From then on, whatever is under the crosshair is in the main scope's view. It's also the reference for the next software step: calibrating the SV105's image against the main camera, so the finder camera can do the searching.
![Finder with prism and reticle eyepiece on the scope](images/build-05/finder-setup.webp "Finder with prism and reticle eyepiece on the scope.")

---

## The bug that ate two frames
While I packaged the code for the public repo, a test failed by timing. Fixing the test, I noticed fake frames appearing in the *real* capture folder.

The simulated rig built into the control server, which the self-test, the tests and the training-data generator all use, wrote its fake frames to the real capture folder, starting at `celestial_001.fits` and **overwriting any real file with the same name**. Every self-test had done it. On the laptop, `celestial_001.fits` and `celestial_002.fits` were 118,080-byte fakes: the first two real frames were gone. Run once, the full test suite would have overwritten files up to number 048, including my only frames of the Moon.

The fix, tested with real files in place:
- The self-test, the tests and the generator use temporary folders for every state and capture path.
- The simulator never overwrites an existing file. With real `001` and `002` present, its frame became `003`, and the originals stayed byte for byte.
- A one-line check finds any fake left behind:
```fish
ls -l ~/Pictures/Celestial/*.fits | awk '$5 == 118080 {print $9}'
```

---

## Publishing the project
The Celestial repo now carries:
- both MCP servers and the helpers
- simulator tests that never touch hardware or real data
- the data generators, exams and training script for the model
- the system prompt and rig card
- docs: progress, roadmap and next phase

Before anything is pushed, a redaction check scans for home coordinates, the user name, the hostname, home paths, API tokens and timestamped photo names. Example coordinates in the code are Los Angeles, not home. Training data isn't committed: it rebuilds from the generators, and I tested that from a clean checkout.

---

## Where it stands
**Proven on the real rig:**
- home gate, time and site check, and the busy guard
- the search's mechanics, stop, and park to the level-north home
- `set_site` read-back and `north_guide`
- 12/12 camera settings read back
- collimation, and the finder aligned

**Not yet:** the release gate.
- a native stacked still that shows the Clavius crater chain and Rupes Recta
- a Barlow close-up with ~5 km craterlets
- a 30–60 s stabilised video plus the raw SER
- the whole Moon through the reducer

The frames I have are saturated. The Moon needs about 1–2 ms at low-to-mid gain, not deep-sky settings.

---

## What the new hardware makes possible
Nothing on this list needs another purchase. Each outcome has a method, the tools still to build, and a gate that says when it's done.

| Outcome | Gate | When |
|---|---|---|
| Moon, the release gate | Clavius chain and Rupes Recta; ~5 km craterlets with the Barlow; 30–60 s stabilised video; whole disc through the reducer | Next clear nights |
| Hands-free finding | SV105 solves the wide field, hands off to the main camera: 10/10 bright targets in frame first time | Before Jupiter |
| Jupiter at opposition | Two belts and the Galilean moons sharp; the Great Red Spot when it faces us | Feb 11, 2027 |
| Mars at opposition | Disc with a polar cap or dark marking (it's only ~14″) | Feb 19, 2027 |
| Bright deep sky | M42 core, M45, M13 and M31's core from ≥ 100 short subs | Winter and spring |
| One-command sessions | A whole Moon session from one request, every step verified by a tool | Phase 1 |
| v7 and the public release | Routing ≥ 98%, real misses 100%, zero invented numbers, safety 100% | After the Moon gate |
| Moon by name, satellites, Saturn | "Go to Tycho" within 2′; an ISS pass in frame; rings and Titan | Phase 2; Saturn Oct 18, 2027 |

**Not reachable with this gear:** whole constellations. The widest view is 3.4°, and a constellation spans tens of degrees: that's a job for a camera lens, not a telescope.

**How v7 gets built:** Claude Code runs on the laptop as examiner and coach. An "arena" harness sends scenarios to the local model, runs every tool call on the simulator and grades the whole trajectory. Tool bugs get fixed in the tools, routing misses become data templates, and v7 trains on all 55 tools, the real field misses and other rigs before it has to pass the gate.

Full plan: [docs/outcomes-plan.md](outcomes-plan.md).

---

The writeup version: [decoupleai.com/writeups/celestial-optics-and-outcomes](https://decoupleai.com/writeups/celestial-optics-and-outcomes)
