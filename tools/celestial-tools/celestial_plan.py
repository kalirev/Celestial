#!/usr/bin/env python3
"""
celestial_plan: "Will my rig get a good picture of X tonight, and with what settings?"  (stdlib maths)

target_plan(target, when, site) works out, for Rev's StarBlast 114 (500 mm f/4.4) + 3x Barlow + SV305C
(1920x1080, 2.9 µm) on the alt-az AutoTracker:
  * when it is best tonight (highest while dark enough for its kind), and the Moon's interference
  * size on the sensor at native and with the Barlow, which setup to use, mosaic panels if it doesn't fit
  * physics limits: field rotation (alt-az) -> longest sub; planet rotation -> longest video; Dawes; sampling
  * starting capture settings and what a good preview frame must measure (frame_check verifies them)
  * an honest expectation: excellent / good / fair / poor / not tonight, with the reasons
Measured results from earlier nights (calibration log written by frame_check) override the starting settings.
"""
import math
from datetime import timedelta

import celestial_tools as ct
import celestial_debug as cd

PIX_UM = ct.SENSOR[2]
W_PX, H_PX = ct.SENSOR[0], ct.SENSOR[1]
EARTH_RATE = 7.2921e-5               # rad/s
DIAM_1AU = {"Mercury": 6.74, "Venus": 16.92, "Mars": 9.36, "Jupiter": 196.9, "Saturn": 165.6,
            "Uranus": 70.5, "Neptune": 68.3}            # equatorial diameter in arcsec at 1 AU
ROT_PERIOD_S = {"Jupiter": 35730, "Saturn": 38362, "Mars": 88643, "Venus": 2.1e7, "Mercury": 5.07e6,
                "Uranus": 62064, "Neptune": 57996}
UNGUIDED_SUB_S = 15.0   # starting assumption for the AutoTracker's tracking; replaced by measured elongation later


def _setup(barlow):
    fl = ct.SCOPE_FL * barlow
    sc = 206.265 * PIX_UM / fl
    return {"name": "camera + 3x Barlow" if barlow > 1 else "camera native", "focal_mm": fl,
            "f_ratio": round(fl / ct.SCOPE_APERTURE, 1), "scale_arcsec_px": round(sc, 3),
            "field_arcmin": [round(W_PX * sc / 60, 1), round(H_PX * sc / 60, 1)]}


def field_rotation_max_s(lat, alt, az, r_px=None):
    """Longest sub before field rotation smears the frame corner by 1 px (alt-az mount)."""
    r = r_px or math.hypot(W_PX / 2, H_PX / 2)
    rate = EARTH_RATE * math.cos(math.radians(lat)) * abs(math.cos(math.radians(az))) / max(0.02, math.cos(math.radians(alt)))
    return 600.0 if rate < 1e-9 else min(600.0, 1.0 / (rate * r))


def _tonight(target, t0, lat, lon, sun_limit, hours=16, step_min=10, alt_az_subs=False):
    """Samples from t0: altitude, azimuth, sun altitude. Returns best sample (highest, target >= MIN_ALT, sun < limit)."""
    samples, window = [], []
    for k in range(int(hours * 60 / step_min) + 1):
        t = t0 + timedelta(minutes=k * step_min)
        jd = ct.julian_day(t)
        pos = ct._position(target, None, None, "J2000", jd)
        alt, az = ct.altaz(pos[2], pos[3], jd, lat, lon)
        if pos[1] == "moon":
            alt = ct._moon_topo_alt(alt, pos[5]["dist_er"])
        sra, sdec = ct.sun_radec(jd)
        salt, _ = ct.altaz(sra, sdec, jd, lat, lon)
        ok = alt >= ct.MIN_ALT and salt < sun_limit
        if ok:
            window.append(t)
            samples.append({"t": t, "alt": alt, "az": az, "sun_alt": salt, "jd": jd, "pos": pos,
                            "rot": field_rotation_max_s(lat, alt, az)})
    if not samples:
        return None, window
    if alt_az_subs:
        # alt-az deep sky: high enough (>= 30°) AND the longest sub field rotation allows; near the meridian/zenith
        # rotation is fastest, so the highest moment is often the worst one for long exposures
        high = [x for x in samples if x["alt"] >= 30] or samples
        best = max(high, key=lambda x: (min(x["rot"], UNGUIDED_SUB_S), x["alt"]))
    else:
        best = max(samples, key=lambda x: x["alt"])
    return best, window


def _sb(mag, size):
    a, b = (size or (1, 1))
    area = math.pi / 4 * max(a, 0.1) * max(b, 0.1) * 3600     # arcsec^2
    return mag + 2.5 * math.log10(area)


def target_plan(target, when="", site=""):
    _, (lat, lon, _elev) = ct._site(site)
    target = (target or "").strip()
    if target.lower().startswith("the "):
        target = target[4:]
    if target and not ct._find(target) and target.lower() not in ("moon", "sun") and target.title() not in ct.PLANETS:
        for o in ct.CATALOG:                       # common names and partial aliases ("Whirlpool Galaxy" -> M51)
            if any(target.lower() == a or target.lower() == a.replace(" galaxy", "").replace(" nebula", "") for a in o["aliases"]):
                target = o["name"]
                break
    now = ct._when(when)
    jd = ct.julian_day(now)
    pos = ct._position(target, None, None, "J2000", jd)
    name, kind = pos[0], pos[1]
    if kind == "sun":
        return {"target": "Sun", "verdict": "refused",
                "say": "No: the Sun is never imaged with this rig (no solar filter). It would destroy the camera and your eye."}
    cls = ("moon" if kind == "moon" else "planet" if kind == "planet" else
           "star" if kind in ("star", "double star") or (pos[4] and pos[4][0] == 0) else "deep_sky")
    sun_limit = {"moon": 0.0, "planet": -6.0, "star": -6.0, "deep_sky": -15.0}[cls]
    best, window = _tonight(target, now, lat, lon, sun_limit, alt_az_subs=(cls == "deep_sky"))
    nat, bar = _setup(1.0), _setup(ct.BARLOW)
    out = {"target": name, "class": cls, "type": kind, "site": {"lat": lat, "lon": lon}}
    alt_now, az_now = ct.altaz(pos[2], pos[3], jd, lat, lon)
    out["now"] = {"alt_deg": round(alt_now, 1), "az_deg": round(az_now, 1)}
    reasons, settings, checks = [], {}, {}
    if not best:
        out.update({"verdict": "not tonight",
                    "say": f"{name} does not get above {ct.MIN_ALT:g}° while the sky is dark enough in the next 16 hours, "
                           f"so no picture of it tonight."})
        return out
    t, alt, az = best["t"], best["alt"], best["az"]
    out["best"] = {"time": ct._fmt_local(t), "alt_deg": round(alt, 1), "az_deg": round(az, 1),
                   "window": [ct._fmt_local(window[0]), ct._fmt_local(window[-1])], "sun_alt_deg": round(best["sun_alt"], 1)}
    mra, mdec, mdist, millum, _w = ct.moon_radec(best["jd"])
    malt, _ = ct.altaz(mra, mdec, best["jd"], lat, lon)
    msep = ct.separation(best["pos"][2], best["pos"][3], mra, mdec)
    out["moon"] = {"illum_pct": round(100 * millum), "alt_deg": round(malt, 1), "sep_deg": round(msep, 1)}
    score = 3   # 3 excellent, 2 good, 1 fair, 0 poor
    if alt < 25:
        score -= 1
        reasons.append(f"low: best altitude only {alt:.0f}° (thick air, blur)")
    if cls == "moon":
        dia_arcmin = 2 * math.degrees(math.asin(1 / mdist)) * 60 * 0.2725
        out["size"] = {"diameter_arcmin": round(dia_arcmin, 1), "native_px": round(dia_arcmin * 60 / nat["scale_arcsec_px"])}
        panels = math.ceil(dia_arcmin * 1.1 / nat["field_arcmin"][1])
        out["setup"] = nat["name"]
        out["mosaic"] = {"native_panels": panels, "barlow_panels_est": math.ceil((dia_arcmin * 1.1) ** 2 / (bar["field_arcmin"][0] * bar["field_arcmin"][1] * 0.8))}
        reasons.append(f"Moon {dia_arcmin:.1f}′ is taller than the native field's {nat['field_arcmin'][1]}′: "
                       f"full disc needs {panels} panels (or rotate the camera so the long side spans it: still clips)")
        ill = out["moon"]["illum_pct"]
        if ill > 95:
            reasons.append("near full: flat lighting, few shadows; craters show best along the terminator at quarter phases")
            score = min(score, 2)
        settings = {"mode": "video (SER)", "track_mode": "lunar", "exposure_ms": [2, 6], "gain": "low-mid, raise only if peak < 50%",
                    "frames": 1500, "keep_pct": 25, "roi": "full frame"}
        checks = {"peak_pct": [60, 85], "clipped_pct_max": 0.05, "focus": "focus_measure until 'in focus'"}
    elif cls == "planet":
        dist = ct.planet_distance_au(name, best["jd"])
        dia = DIAM_1AU[name] / dist
        out["size"] = {"diameter_arcsec": round(dia, 1), "native_px": round(dia / nat["scale_arcsec_px"], 1),
                       "barlow_px": round(dia / bar["scale_arcsec_px"], 1)}
        if name == "Saturn":
            out["size"]["rings_arcsec"] = round(dia * 2.27, 1)
        out["setup"] = bar["name"]
        ideal_f = 5 * PIX_UM
        out["sampling"] = {"barlow_f_ratio": bar["f_ratio"], "ideal_f_ratio": round(ideal_f, 1),
                           "note": "close to ideal (f/5 x pixel µm)" if abs(bar["f_ratio"] - ideal_f) / ideal_f < 0.2 else "off ideal"}
        rot_v = math.pi * dia / ROT_PERIOD_S.get(name, 1e9)   # arcsec/s at disc centre
        max_vid = min(180.0, bar["scale_arcsec_px"] / rot_v) if rot_v > 0 else 180.0
        out["max_video_s"] = round(max_vid)
        px = dia / bar["scale_arcsec_px"]
        if px < 15:
            score = min(score, 1)
            reasons.append(f"tiny: {px:.0f} px across even with the Barlow, a coloured dot with no detail")
        elif px < 40:
            score = min(score, 2)
            reasons.append(f"small: {px:.0f} px across with the Barlow, main features only")
        if name == "Venus":
            reasons.append("Venus shows its phase only; no surface detail")
        if alt < 30:
            reasons.append("below 30°: colour fringing from the atmosphere (no ADC), keep the RGB-align step in stacking")
        exp_ms = {"Jupiter": [8, 15], "Saturn": [15, 40], "Mars": [4, 10], "Venus": [1, 3], "Mercury": [2, 6]}.get(name, [20, 60])
        settings = {"mode": "video (SER)", "barlow": "3x in", "roi": "640x480 centred", "exposure_ms": exp_ms,
                    "gain": "high (planets are short exposures)", "seconds": round(max_vid), "keep_pct": 20,
                    "track_mode": "sidereal", "centre": "center_bright"}
        checks = {"peak_pct": [50, 80], "clipped_pct_max": 0.05, "expected_disc_px": round(px, 1)}
    elif cls == "star":
        out["setup"] = nat["name"]
        out["dawes_arcsec"] = round(116 / ct.SCOPE_APERTURE, 2)
        reasons.append("a star is a point: good for focus, plate solving and alignment, not a picture by itself")
        settings = {"mode": "frames", "exposure_s": [0.5, 2], "gain": "mid", "count": 5}
        checks = {"fwhm_arcsec_max": round(2.2 * max(2.5, 2 * nat["scale_arcsec_px"]), 1), "elongation_max": 1.35}
        score = min(score, 2)
    else:
        size = pos[4] or (1, 1)
        mag = pos[5].get("mag", 99)
        sb = _sb(mag, size)
        frac = max(size[0] / nat["field_arcmin"][0], size[1] / nat["field_arcmin"][1])
        out["size"] = {"arcmin": list(size), "fraction_of_native_field": round(frac, 2), "magnitude": mag,
                       "surface_brightness_mag_arcsec2": round(sb, 1)}
        out["setup"] = nat["name"]
        if frac > 1:
            panels = math.ceil(size[0] / (nat["field_arcmin"][0] * 0.85)) * math.ceil(size[1] / (nat["field_arcmin"][1] * 0.85))
            out["mosaic"] = {"native_panels": panels}
            reasons.append(f"{size[0]}′ x {size[1]}′ is bigger than the field ({nat['field_arcmin'][0]}′ x {nat['field_arcmin'][1]}′): "
                           f"one frame shows the core; whole object needs ~{panels} panels")
            score = min(score, 2)
        elif frac < 0.08:
            reasons.append(f"small: {size[0]}′ spans only ~{size[0] * 60 / nat['scale_arcsec_px']:.0f} px")
            score = min(score, 2)
        if "cluster" in kind:
            integ = 10
        elif sb < 20.5:
            integ = 30
        elif sb < 22.5:
            integ = 90
            score = min(score, 2)
        else:
            integ = 180
            score = min(score, 1)
            reasons.append(f"faint: surface brightness {sb:.1f} mag/arcsec² from a city sky, hours of stacking for a modest result")
        ill = out["moon"]["illum_pct"]
        if malt > 0 and ill > 50 and msep < 60 and "cluster" not in kind:
            score -= 1
            reasons.append(f"Moon {ill}% lit, {msep:.0f}° away and up: washed-out background, nebulae/galaxies lose contrast")
            integ = int(integ * 1.5)
        rot = best["rot"]
        sub = max(2.0, min(rot, UNGUIDED_SUB_S))
        if rot < 5:
            reasons.append(f"alt-az field rotation limits subs to {rot:.0f} s here: many short frames (Siril handles it)")
        out["field_rotation_max_sub_s"] = round(rot, 1)
        cal = cd.last_calibration(name)
        if cal and cal.get("exposure_s"):
            ce = float(cal["exposure_s"])
            if (cal.get("elongation") or 1.0) > 1.35:      # measured trailing at that length: stay shorter
                sub = min(sub, ce / 2)
            elif str(cal.get("verdict", "")).startswith("good"):   # measured good: reuse it, within the rotation limit
                sub = min(max(sub, ce), rot)
            sub = max(1.0, sub)
        n_subs = math.ceil(integ * 60 / sub)
        settings = {"mode": "frames (FITS), stack in Siril", "exposure_s": round(sub, 1),
                    "gain": "mid-high; adjust until background 10-25%", "count": n_subs, "total_min": integ,
                    "track_mode": "sidereal", "plate_solve": "center_and_track first",
                    "note": f"sub limited by {'field rotation' if rot < UNGUIDED_SUB_S else 'unguided tracking (assumed, measure it)'}"}
        checks = {"background_pct": [10, 25], "elongation_max": 1.35,
                  "fwhm_arcsec_max": round(2.2 * max(2.5, 2 * nat["scale_arcsec_px"]), 1), "stars_found_min": 15}
    cal = cd.last_calibration(name)
    if cal:
        out["last_measured"] = {k: cal.get(k) for k in ("when", "exposure_s", "gain", "verdict", "background_pct",
                                                        "peak_pct", "fwhm_arcsec", "elongation") if cal.get(k) is not None}
    score = max(0, min(3, score))
    out["verdict"] = ["poor", "fair", "good", "excellent"][score]
    out["settings"] = settings
    out["preview_must_show"] = checks
    out["reasons"] = reasons
    sz = out.get("size", {})
    what = (f"{sz.get('barlow_px')} px across with the Barlow" if cls == "planet" else
            f"{sz.get('diameter_arcmin')}′ disc, {out.get('mosaic', {}).get('native_panels')} panels for the full Moon" if cls == "moon" else
            "")
    out["say"] = (f"{name}: {out['verdict']} tonight. Best at {out['best']['time']} at {alt:.0f}° "
                  f"({out['setup']}{', ' + what if what else ''}). "
                  + (" ".join(r[0].upper() + r[1:] + "." for r in reasons[:3]) + " " if reasons else "")
                  + "Starting settings and the preview targets are below; take a test frame and run frame_check to confirm.")
    return out
