#!/usr/bin/env python3
"""
Programmatic training/eval data for an astronomy-equipment model.
Every answer is computed here, so labels are correct by construction (no hand labelling).

Task families
  mag_fov        magnification + true field (eyepiece AFOV)
  exit_pupil     exit pupil and whether it's usable
  limits         max useful magnification, Dawes limit, limiting magnitude, light grasp
  barlow         what a Barlow / reducer does to magnification, field, focal ratio (incl. wrong-premise traps)
  cam_fov        camera field of view + pixel scale
  sampling       under/over-sampling for a seeing value
  planetary_f    optimal focal ratio and Barlow for planetary imaging
  fits           does object X fit in eyepiece/camera
  field_rot      max exposure on an alt-az mount before field rotation smears the corner

Output: data/astro_calc/{train,eval}.jsonl in the chat format train_lora.py reads.
Train and eval use disjoint random seeds AND disjoint instrument lists, so eval measures generalisation.

Usage: python gen_calc_data.py --train 3000 --eval 300
"""
import argparse
import json
import math
import random
from pathlib import Path

SYSTEM = ("You are an expert on telescopes, astronomy cameras and stargazing equipment. "
          "Give the answer first, then the short working. Use the numbers given; never invent specs.")

# --- instruments (train and eval lists are disjoint) ---------------------------------------------
SCOPES_TRAIN = [  # (label, aperture mm, focal mm)
    ("a 114 mm f/4.4 Newtonian", 114, 500), ("a 130 mm f/5 Newtonian", 130, 650),
    ("an 8-inch f/6 Dobsonian", 203, 1200), ("a 10-inch f/4.7 Dobsonian", 254, 1200),
    ("an 80 mm f/6 refractor", 80, 480), ("a 102 mm f/7 refractor", 102, 714),
    ("a 90 mm f/13.9 Maksutov", 90, 1250), ("an 8-inch f/10 SCT", 203, 2032),
    ("a 6-inch f/8 Newtonian", 150, 1200), ("a 72 mm f/5.8 refractor", 72, 420),
    ("a 127 mm f/12 Maksutov", 127, 1500), ("a 12-inch f/5 Dobsonian", 305, 1525),
]
SCOPES_EVAL = [
    ("a 150 mm f/5 Newtonian", 150, 750), ("a 120 mm f/7.5 refractor", 120, 900),
    ("an 11-inch f/10 SCT", 279, 2800), ("a 60 mm f/6 refractor", 60, 360),
    ("a 200 mm f/4 Newtonian astrograph", 200, 800),
]
EYEPIECES_TRAIN = [(32, 52), (25, 52), (20, 68), (12, 60), (10, 52), (6, 60), (40, 43), (9, 52), (15, 66), (5, 72)]
EYEPIECES_EVAL = [(24, 68), (18, 62), (8, 82), (28, 52), (13, 100)]
CAMERAS_TRAIN = [  # (label, px w, px h, pixel µm)
    ("an IMX585 camera (3840×2160, 2.9 µm)", 3840, 2160, 2.9),
    ("an IMX533 camera (3008×3008, 3.76 µm)", 3008, 3008, 3.76),
    ("an IMX571 camera (6248×4176, 3.76 µm)", 6248, 4176, 3.76),
    ("an IMX462 camera (1920×1080, 2.9 µm)", 1920, 1080, 2.9),
    ("an IMX183 camera (5496×3672, 2.4 µm)", 5496, 3672, 2.4),
]
CAMERAS_EVAL = [
    ("an IMX294 camera (4144×2822, 4.63 µm)", 4144, 2822, 4.63),
    ("an IMX662 camera (1920×1080, 2.9 µm)", 1920, 1080, 2.9),
    ("a camera with 3000×2000 px and 4.0 µm pixels", 3000, 2000, 4.0),
]
OBJECTS = [  # (name, major arcmin, minor arcmin)
    ("the Orion Nebula (M42)", 85, 60), ("the Andromeda Galaxy (M31)", 190, 60), ("the Pleiades (M45)", 110, 110),
    ("the Ring Nebula (M57)", 1.4, 1.0), ("the Dumbbell Nebula (M27)", 8, 6), ("the Hercules Cluster (M13)", 20, 20),
    ("the Whirlpool Galaxy (M51)", 11, 7), ("the Double Cluster", 60, 30), ("the Crab Nebula (M1)", 6, 4),
    ("the Lagoon Nebula (M8)", 90, 40), ("the Moon", 31, 31), ("the Beehive Cluster (M44)", 95, 95),
]
BARLOWS = [2.0, 2.5, 3.0, 5.0]
REDUCERS = [0.5, 0.63, 0.8]


def r1(x): return f"{x:.1f}"
def r2(x): return f"{x:.2f}"


def art(n):
    """article for a number-led phrase: 'an 8 mm', 'an 18 mm', 'an 11-inch', 'a 9 mm'"""
    t = str(n)
    return "an" if t.startswith("8") or t.startswith("11") or t.startswith("18") else "a"


def cap(t): return t[0].upper() + t[1:]


def amin_str(arcmin):
    return f"{arcmin / 60:.2f}° ({arcmin:.0f}′)" if arcmin >= 60 else f"{arcmin:.1f}′"


def cam_field(fl, w, h, pix):
    fw = 2 * math.degrees(math.atan(w * pix / 1000 / 2 / fl)) * 60
    fh = 2 * math.degrees(math.atan(h * pix / 1000 / 2 / fl)) * 60
    return fw, fh, 206.265 * pix / fl


# --- task generators: each returns (question, answer) -------------------------------------------

def t_mag_fov(rng, S, E, C):
    s, D, F = rng.choice(S)
    fe, afov = rng.choice(E)
    mag = F / fe
    tf = afov / mag
    q = rng.choice([
        f"With {s} ({F} mm focal length) and {art(fe)} {fe} mm eyepiece with a {afov}° apparent field, what magnification and true field do I get?",
        f"What's the magnification and true field of view of {art(fe)} {fe} mm, {afov}° eyepiece in {s} (focal length {F} mm)?",
        f"{cap(s)}, focal length {F} mm. {fe} mm eyepiece, {afov}° AFOV. Magnification and field?",
    ])
    a = (f"**{r1(mag)}x**, true field **{tf:.2f}°** ({tf * 60:.0f}′).\n\n"
         f"Magnification = telescope focal length ÷ eyepiece focal length = {F} ÷ {fe} = {r1(mag)}x. "
         f"True field ≈ apparent field ÷ magnification = {afov}° ÷ {r1(mag)} = {tf:.2f}°.")
    ex = [f"magnification = {F}/{fe}", f"true_field_deg = {afov}/magnification", "true_field_arcmin = 60*true_field_deg"]
    tc = ("eyepiece_view", {"telescope_focal_mm": F, "eyepiece_focal_mm": fe, "apparent_field_deg": afov})
    return q, a, ex, tc


def t_exit_pupil(rng, S, E, C):
    s, D, F = rng.choice(S)
    fe, _ = rng.choice(E)
    fr = F / D
    ep = fe / fr
    if ep > 7:
        verdict = "too large: above ~7 mm your dark-adapted pupil can't use all the light, so you waste aperture (and on a Newtonian/SCT the secondary shadow can show)."
    elif ep < 0.5:
        verdict = "too small: below ~0.5 mm the view gets dim and floaters show; that's past useful magnification."
    elif ep >= 4:
        verdict = "good for low-power, wide-field views and faint extended objects."
    elif ep >= 1.5:
        verdict = "a good general-purpose range for galaxies, nebulae and clusters."
    else:
        verdict = "high power: good for planets, the Moon and double stars on steady nights."
    q = rng.choice([
        f"What's the exit pupil of {art(fe)} {fe} mm eyepiece in {s} ({D} mm aperture, {F} mm focal length)? Is it usable?",
        f"Exit pupil for {s} (D={D} mm, FL={F} mm) with {art(fe)} {fe} mm eyepiece?",
    ])
    a = (f"Exit pupil **{r2(ep)} mm**: {verdict}\n\n"
         f"Exit pupil = eyepiece focal length ÷ focal ratio = {fe} ÷ f/{r1(fr)} = {r2(ep)} mm "
         f"(same as aperture ÷ magnification = {D} ÷ {r1(F / fe)}).")
    ex = [f"focal_ratio = {F}/{D}", f"exit_pupil_mm = {fe}/focal_ratio", f"magnification = {F}/{fe}"]
    tc = ("exit_pupil", {"aperture_mm": D, "telescope_focal_mm": F, "eyepiece_focal_mm": fe})
    return q, a, ex, tc


def t_limits(rng, S, E, C):
    s, D, F = rng.choice(S)
    kind = rng.choice(["maxmag", "dawes", "limmag", "grasp"])
    if kind == "maxmag":
        q = f"What's the highest useful magnification for {s} ({D} mm aperture)?"
        a = (f"About **{2 * D:.0f}x** in steady air (rule of thumb: 2× the aperture in mm, or 50× per inch). "
             f"Most nights the atmosphere limits you to roughly 150–250x regardless of aperture.")
    elif kind == "dawes":
        dl = 116 / D
        q = f"What's the theoretical resolution (Dawes limit) of {s} with {D} mm aperture?"
        a = f"**{r2(dl)}″**.\n\nDawes limit = 116 ÷ aperture in mm = 116 ÷ {D} = {r2(dl)} arcseconds. Seeing usually limits real resolution to 1–3″."
    elif kind == "limmag":
        lm = 2.7 + 5 * math.log10(D)
        q = f"Roughly how faint can I see with {s} ({D} mm)?"
        a = (f"About **magnitude {r1(lm)}** under dark skies (approximation 2.7 + 5·log10(aperture mm) = 2.7 + 5·log10({D})). "
             f"Light pollution, transparency and experience move this by a magnitude or more.")
    else:
        g = (D / 7) ** 2
        q = f"How much more light does {s} ({D} mm) gather than the dark-adapted eye?"
        a = f"About **{g:.0f}×**.\n\nLight grasp = (aperture ÷ 7 mm pupil)² = ({D} ÷ 7)² = {g:.0f}."
    ex = {"maxmag": [f"max_useful_mag = 2*{D}"], "dawes": [f"dawes_arcsec = 116/{D}"],
          "limmag": [f"limiting_mag = 2.7 + 5*log10({D})"], "grasp": [f"light_grasp = ({D}/7)**2"]}[kind]
    tc = ("scope_limits", {"aperture_mm": D})
    return q, a, ex, tc


def t_barlow(rng, S, E, C):
    s, D, F = rng.choice(S)
    fe, afov = rng.choice(E)
    trap = rng.random() < 0.3
    if rng.random() < 0.7:
        b = rng.choice(BARLOWS)
        m0, m1 = F / fe, F * b / fe
        if trap:
            q = f"I want a wider view with {s} ({F} mm) and my {fe} mm eyepiece, so I'll add a {b:g}x Barlow, right?"
            a = (f"**No: a Barlow does the opposite.** It multiplies focal length by {b:g}, so magnification goes from {r1(m0)}x to "
                 f"{r1(m1)}x and the true field shrinks to 1/{b:g} of what it was. "
                 f"For a wider view use a longer-focal-length eyepiece, or a focal reducer.")
        else:
            q = f"What happens if I add a {b:g}x Barlow to {s} ({D} mm, {F} mm) with {art(fe)} {fe} mm, {afov}° eyepiece?"
            a = (f"Magnification **{r1(m0)}x → {r1(m1)}x**, true field **{afov / m0:.2f}° → {afov / m1:.2f}°**, "
                 f"focal ratio f/{r1(F / D)} → f/{r1(F * b / D)}.\n\nThe Barlow multiplies effective focal length: {F} × {b:g} = {F * b:.0f} mm.")
    else:
        rdc = rng.choice(REDUCERS)
        cam = rng.choice(C)
        _, w, h, pix = cam
        f0w, f0h, _ = cam_field(F, w, h, pix)
        f1w, f1h, _ = cam_field(F * rdc, w, h, pix)
        q = f"What does a {rdc}x focal reducer do on {s} ({D} mm, {F} mm) with {cam[0]}?"
        a = (f"Focal length {F} → **{F * rdc:.0f} mm**, f/{r1(F / D)} → **f/{r1(F * rdc / D)}**, and the field grows from "
             f"{f0w:.1f}′×{f0h:.1f}′ to **{f1w:.1f}′×{f1h:.1f}′**. Exposures can be about {1 / rdc ** 2:.1f}× shorter for the same signal per pixel "
             f"on extended objects. Check it reaches focus and that the sensor is inside the corrected field.")
        ex = [f"focal_length_after = {F}*{rdc}", f"f_ratio_before = {F}/{D}", f"f_ratio_after = focal_length_after/{D}",
              f"field_w_before = 120*degrees(atan({w}*{pix}/2000/{F}))", f"field_h_before = 120*degrees(atan({h}*{pix}/2000/{F}))",
              f"field_w_after = 120*degrees(atan({w}*{pix}/2000/focal_length_after))", f"field_h_after = 120*degrees(atan({h}*{pix}/2000/focal_length_after))",
              f"exposure_factor = 1/{rdc}**2"]
        tc = ("focal_reducer", {"telescope_focal_mm": F, "aperture_mm": D, "reducer_factor": rdc,
                                "sensor_px_w": w, "sensor_px_h": h, "pixel_um": pix})
        return q, a, ex, tc
    ex = [f"mag_before = {F}/{fe}", f"mag_after = {F}*{b:g}/{fe}", f"field_before_deg = {afov}/mag_before",
          f"field_after_deg = {afov}/mag_after", f"f_ratio_before = {F}/{D}", f"f_ratio_after = {F}*{b:g}/{D}"]
    tc = ("barlow", {"telescope_focal_mm": F, "barlow_factor": b, "eyepiece_focal_mm": fe} if trap else
          {"telescope_focal_mm": F, "aperture_mm": D, "barlow_factor": b, "eyepiece_focal_mm": fe, "apparent_field_deg": afov})
    return q, a, ex, tc


def t_cam_fov(rng, S, E, C):
    s, D, F = rng.choice(S)
    lab, w, h, pix = rng.choice(C)
    fw, fh, sc = cam_field(F, w, h, pix)
    q = rng.choice([
        f"What field of view and pixel scale do I get with {lab} on {s} ({F} mm focal length)?",
        f"{cap(lab)} on {s}, focal length {F} mm: field and image scale?",
    ])
    a = (f"Field **{fw:.1f}′ × {fh:.1f}′** ({fw / 60:.2f}° × {fh / 60:.2f}°), pixel scale **{r2(sc)}″/px**.\n\n"
         f"Sensor = {w}×{pix} µm by {h}×{pix} µm = {w * pix / 1000:.2f} × {h * pix / 1000:.2f} mm. "
         f"Field = 2·atan(size ÷ 2 ÷ {F} mm). Scale = 206.265 × {pix} ÷ {F} = {r2(sc)}″/px.")
    ex = [f"fw = 120*degrees(atan({w}*{pix}/2000/{F}))", f"fh = 120*degrees(atan({h}*{pix}/2000/{F}))", "fw_deg = fw/60", "fh_deg = fh/60", f"pixel_scale = 206.265*{pix}/{F}"]
    tc = ("camera_fov", {"telescope_focal_mm": F, "sensor_px_w": w, "sensor_px_h": h, "pixel_um": pix})
    return q, a, ex, tc


def t_sampling(rng, S, E, C):
    s, D, F = rng.choice(S)
    lab, w, h, pix = rng.choice(C)
    seeing = rng.choice([1.5, 2.0, 2.5, 3.0, 4.0])
    _, _, sc = cam_field(F, w, h, pix)
    lo, hi = seeing / 3, seeing / 2
    if sc < lo:
        v, tip = "oversampled", f"bin 2×2 (→ {r2(sc * 2)}″/px) or use a reducer."
    elif sc > hi * 1.3:
        v, tip = "undersampled", "stars may look blocky; a longer focal length or smaller pixels would match better (dithering + drizzle helps)."
    else:
        v, tip = "well matched", "no change needed."
    q = f"Is {lab} on {s} ({F} mm) well sampled for {seeing}″ seeing?"
    a = (f"**{v.capitalize()}**: {r2(sc)}″/px vs an ideal of about {r2(lo)}–{r2(hi)}″/px (seeing ÷ 3 to ÷ 2). {cap(tip)}\n\n"
         f"Scale = 206.265 × {pix} ÷ {F} = {r2(sc)}″/px.")
    ex = [f"pixel_scale = 206.265*{pix}/{F}", f"ideal_min = {seeing}/3", f"ideal_max = {seeing}/2", "binned_2x2 = 2*pixel_scale"]
    tc = ("sampling", {"telescope_focal_mm": F, "pixel_um": pix, "seeing_arcsec": seeing})
    return q, a, ex, tc


def t_planetary_f(rng, S, E, C):
    s, D, F = rng.choice(S)
    lab, w, h, pix = rng.choice(C)
    target_f = 5 * pix
    fr = F / D
    b = target_f / fr
    q = f"For planetary imaging with {lab} on {s} ({D} mm, {F} mm), what focal ratio and Barlow should I aim for?"
    if b <= 1.1:
        rec = f"Your native f/{r1(fr)} is already at or past that, so **no Barlow**."
    else:
        near = min(BARLOWS, key=lambda x: abs(x - b))
        rec = f"From f/{r1(fr)} that needs about **{r1(b)}x**; the nearest common size is a **{near:g}x Barlow** (→ f/{r1(fr * near)})."
    a = (f"Aim for about **f/{r1(target_f)}** (rule of thumb: ~5 × pixel size in µm = 5 × {pix}). {rec}\n\n"
         f"Use short video exposures (a few ms) and stack the best frames; seeing decides how much of that resolution you keep.")
    ex = [f"target_f = 5*{pix}", f"native_f = {F}/{D}", "barlow_needed = target_f/native_f",
          "with_2x = 2*native_f", "with_2_5x = 2.5*native_f", "with_3x = 3*native_f", "with_5x = 5*native_f"]
    tc = ("planetary_focal_ratio", {"aperture_mm": D, "telescope_focal_mm": F, "pixel_um": pix})
    return q, a, ex, tc


def t_fits(rng, S, E, C):
    s, D, F = rng.choice(S)
    obj, maj, mn = rng.choice(OBJECTS)
    if rng.random() < 0.5:
        fe, afov = rng.choice(E)
        fld = afov / (F / fe) * 60
        frac = maj / fld
        where = f"{art(fe)} {fe} mm, {afov}° eyepiece in {s} ({F} mm)"
        fdesc = f"true field {amin_str(fld)}"
        ex = [f"true_field_arcmin = 60*{afov}/({F}/{fe})", f"size_ratio = {maj:g}/true_field_arcmin", "visible_pct = 100/size_ratio"]
        tc = ("object_fit", {"object": obj.removeprefix("the "), "telescope_focal_mm": F, "eyepiece_focal_mm": fe, "apparent_field_deg": afov})
    else:
        lab, w, h, pix = rng.choice(C)
        fw, fh, _ = cam_field(F, w, h, pix)
        frac = max(maj / fw, mn / fh)
        where = f"{lab} on {s} ({F} mm)"
        fdesc = f"field {fw:.1f}′ × {fh:.1f}′"
        ex = [f"fw = 120*degrees(atan({w}*{pix}/2000/{F}))", f"fh = 120*degrees(atan({h}*{pix}/2000/{F}))", f"ratio_w = {maj:g}/fw", f"ratio_h = {mn:g}/fh",
              "size_ratio = max(ratio_w, ratio_h)", "visible_pct = 100/size_ratio"]
        tc = ("object_fit", {"object": obj.removeprefix("the "), "telescope_focal_mm": F, "sensor_px_w": w, "sensor_px_h": h, "pixel_um": pix})
    if frac <= 0.8:
        v = "**Yes, with room around it.**"
    elif frac <= 1.0:
        v = "**Just: it fills the field edge to edge.**"
    else:
        v = f"**No: you'll see roughly the central {100 / frac:.0f}%.** Use lower power, a reducer or a mosaic for all of it."
    if frac < 0.05:
        v += " It's tiny at this scale: more magnification or focal length will show it better."
    q = f"Will {obj} fit in {where}?"
    a = f"{v}\n\n{cap(obj)} is about {maj:g}′ × {mn:g}′; {fdesc}."
    return q, a, ex, tc


def t_field_rot(rng, S, E, C):
    s, D, F = rng.choice(S)
    lab, w, h, pix = rng.choice(C)
    lat = rng.choice([25, 34, 40, 45, 52])
    alt = rng.choice([20, 30, 45, 60, 70])
    az = rng.choice([0, 45, 90, 135, 180, 270])
    fw, fh, sc = cam_field(F, w, h, pix)
    r = math.hypot(fw, fh) / 2 * 60  # corner distance, arcsec
    rate = 15.04 * math.cos(math.radians(lat)) * abs(math.cos(math.radians(az))) / math.cos(math.radians(alt))  # arcsec/s of rotation angle
    q = (f"On an alt-az mount at latitude {lat}°, with {lab} on {s} ({F} mm), how long can I expose a target at "
         f"altitude {alt}°, azimuth {az}° before field rotation smears the corners by a pixel?")
    if rate < 1e-6:
        a = ("**Field rotation is essentially zero there** (due east or west the rotation rate passes through zero), "
             "so tracking accuracy, not rotation, limits you.")
    else:
        t = sc / (r * rate * 4.8481e-6)
        a = (f"About **{t:.0f} s**.\n\nRotation rate = 15.04″/s × cos(lat) × |cos(az)| ÷ cos(alt) = {rate:.2f}″/s of rotation angle. "
             f"Corner is {r / 60:.1f}′ from centre, so smear = corner distance × angle (rad). One pixel ({r2(sc)}″) is reached after "
             f"{r2(sc)} ÷ ({r:.0f} × {rate:.2f} × 4.85e-6) ≈ {t:.0f} s. Rotation is worst near the meridian and high up, smallest east/west.")
    ex = [f"fw = 120*degrees(atan({w}*{pix}/2000/{F}))", f"fh = 120*degrees(atan({h}*{pix}/2000/{F}))", "corner_arcsec = 60*sqrt(fw**2 + fh**2)/2",
          f"pixel_scale = 206.265*{pix}/{F}",
          f"rotation_rate = 15.04*cos(radians({lat}))*abs(cos(radians({az})))/cos(radians({alt}))",
          "seconds = pixel_scale/(corner_arcsec*rotation_rate*4.8481e-6)"]
    tc = ("field_rotation", {"latitude_deg": lat, "altitude_deg": alt, "azimuth_deg": az, "telescope_focal_mm": F,
                             "sensor_px_w": w, "sensor_px_h": h, "pixel_um": pix})
    return q, a, ex, tc


TASKS = [t_mag_fov, t_exit_pupil, t_limits, t_barlow, t_cam_fov, t_sampling, t_planetary_f, t_fits, t_field_rot]


def make(n, seed, S, E, C):
    rng = random.Random(seed)
    seen, rows, misses = set(), [], {t: 0 for t in TASKS}
    live, count = list(TASKS), {t: 0 for t in TASKS}
    quota = -(-n // len(TASKS))
    while len(rows) < n and live:
        fn = live[len(rows) % len(live)]
        q, a, ex, tc = fn(rng, S, E, C)
        if q in seen:
            misses[fn] += 1
            if misses[fn] > 500:      # this family has run out of unique questions
                live.remove(fn)
            continue
        misses[fn] = 0
        count[fn] += 1
        if count[fn] >= quota:
            live.remove(fn)
        seen.add(q)
        rows.append({"task": fn.__name__[2:], "messages": [
            {"role": "system", "content": SYSTEM}, {"role": "user", "content": q}, {"role": "assistant", "content": a}],
            "calc": ex, "tool": {"name": tc[0], "arguments": tc[1]}})
    return rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--train", type=int, default=3000)
    ap.add_argument("--eval", type=int, default=300)
    ap.add_argument("--out", default="data/astro_calc")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    tr = make(args.train, 1, SCOPES_TRAIN, EYEPIECES_TRAIN, CAMERAS_TRAIN)
    ev = make(args.eval, 2, SCOPES_EVAL, EYEPIECES_EVAL, CAMERAS_EVAL)
    for name, rows in (("train", tr), ("eval", ev)):
        with open(out / f"{name}.jsonl", "w") as f:
            for r in rows:
                f.write(json.dumps(r, ensure_ascii=False) + "\n")
    print(f"train {len(tr)}  eval {len(ev)}  → {out}/")


if __name__ == "__main__":
    main()
