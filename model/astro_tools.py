#!/usr/bin/env python3
"""
astro_tools: the formulas live here, not in the model.

Each tool takes plain numbers the model copies from the question and returns every derived
number plus a plain-language verdict, so the model only has to (1) pick the tool,
(2) copy the numbers, (3) report the result.

Shared by:  training data (make_tool_data.py), eval (eval_tools.py), and the Celestial MCP
server (celestial-tools), so the assistant and the benchmark run the same code.
"""
import json
import math
import re

from calc_tool import TOOL_SCHEMA as CALC_SCHEMA, calc

BARLOWS = [2.0, 2.5, 3.0, 5.0]

# angular sizes in arcmin (major, minor); used by object_fit when the user names an object
OBJECT_SIZES = {
    "M1": ("Crab Nebula", 6, 4), "M8": ("Lagoon Nebula", 90, 40), "M13": ("Hercules Cluster", 20, 20),
    "M27": ("Dumbbell Nebula", 8, 6), "M31": ("Andromeda Galaxy", 190, 60), "M42": ("Orion Nebula", 85, 60),
    "M44": ("Beehive Cluster", 95, 95), "M45": ("Pleiades", 110, 110), "M51": ("Whirlpool Galaxy", 11, 7),
    "M57": ("Ring Nebula", 1.4, 1.0), "NGC869/884": ("Double Cluster", 60, 30), "MOON": ("Moon", 31, 31),
    "M33": ("Triangulum Galaxy", 70, 40), "M81": ("Bode's Galaxy", 27, 14), "M82": ("Cigar Galaxy", 11, 5),
    "M101": ("Pinwheel Galaxy", 29, 27), "M104": ("Sombrero Galaxy", 9, 4), "M20": ("Trifid Nebula", 28, 28),
    "M16": ("Eagle Nebula", 35, 28), "M17": ("Omega Nebula", 11, 11), "M3": ("M3 globular", 18, 18),
    "M92": ("M92 globular", 14, 14), "M35": ("M35 cluster", 28, 28), "M38": ("M38 cluster", 21, 21),
    "M36": ("M36 cluster", 12, 12), "M37": ("M37 cluster", 24, 24), "NGC7000": ("North America Nebula", 120, 100),
    "SUN": ("Sun", 32, 32),
}


class ToolError(ValueError):
    pass


def _num(args, key, positive=True):
    if key not in args or args[key] in (None, ""):
        raise ToolError(f"missing '{key}'")
    v = args[key]
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v.replace(",", ""))
        if not m:
            raise ToolError(f"'{key}' must be a number, got {v!r}")
        v = m.group(0)
    try:
        v = float(v)
    except (TypeError, ValueError):
        raise ToolError(f"'{key}' must be a number, got {v!r}")
    if positive and v <= 0:
        raise ToolError(f"'{key}' must be > 0, got {v}")
    return v


def _r(x, n=2):
    return round(x, n)


def _cam_field(F, w, h, pix):
    fw = 2 * math.degrees(math.atan(w * pix / 1000 / 2 / F)) * 60
    fh = 2 * math.degrees(math.atan(h * pix / 1000 / 2 / F)) * 60
    return fw, fh, 206.265 * pix / F


# ---------------------------------------------------------------------------------------------
def eyepiece_view(a):
    F, fe, afov = _num(a, "telescope_focal_mm"), _num(a, "eyepiece_focal_mm"), _num(a, "apparent_field_deg")
    mag = F / fe
    tf = afov / mag
    return {"magnification": _r(mag, 1), "true_field_deg": _r(tf, 2), "true_field_arcmin": _r(tf * 60, 1)}


def exit_pupil(a):
    D, F, fe = _num(a, "aperture_mm"), _num(a, "telescope_focal_mm"), _num(a, "eyepiece_focal_mm")
    fr = F / D
    ep = fe / fr
    if ep > 7:
        v = "too large: above ~7 mm the dark-adapted pupil can't use all the light (wasted aperture; secondary shadow can show)"
    elif ep < 0.5:
        v = "too small: below ~0.5 mm the view is dim and floaters show; past useful magnification"
    elif ep >= 4:
        v = "good for low-power, wide-field views and faint extended objects"
    elif ep >= 1.5:
        v = "good general-purpose range for galaxies, nebulae and clusters"
    else:
        v = "high power: planets, Moon and double stars on steady nights"
    return {"exit_pupil_mm": _r(ep, 2), "focal_ratio": _r(fr, 1), "magnification": _r(F / fe, 1), "verdict": v}


def scope_limits(a):
    D = _num(a, "aperture_mm")
    return {"max_useful_magnification": round(2 * D), "dawes_limit_arcsec": _r(116 / D, 2),
            "limiting_magnitude": _r(2.7 + 5 * math.log10(D), 1), "light_grasp_vs_eye": round((D / 7) ** 2),
            "note": "max useful power assumes steady air; seeing usually caps it near 150-250x"}


def barlow(a):
    F, b, fe = _num(a, "telescope_focal_mm"), _num(a, "barlow_factor"), _num(a, "eyepiece_focal_mm")
    m0, m1 = F / fe, F * b / fe
    out = {"magnification_before": _r(m0, 1), "magnification_after": _r(m1, 1), "effective_focal_mm": round(F * b),
           "true_field_shrinks_to": f"1/{b:g}"}
    if a.get("apparent_field_deg") not in (None, ""):
        afov = _num(a, "apparent_field_deg")
        out.update({"true_field_before_deg": _r(afov / m0, 2), "true_field_after_deg": _r(afov / m1, 2)})
    if a.get("aperture_mm") not in (None, ""):
        D = _num(a, "aperture_mm")
        out.update({"focal_ratio_before": _r(F / D, 1), "focal_ratio_after": _r(F * b / D, 1)})
    out["note"] = "a Barlow raises magnification and narrows the field; for a wider view use a longer eyepiece or a focal reducer"
    return out


def focal_reducer(a):
    F, D, rdc = _num(a, "telescope_focal_mm"), _num(a, "aperture_mm"), _num(a, "reducer_factor")
    w, h, pix = _num(a, "sensor_px_w"), _num(a, "sensor_px_h"), _num(a, "pixel_um")
    f0w, f0h, _ = _cam_field(F, w, h, pix)
    f1w, f1h, _ = _cam_field(F * rdc, w, h, pix)
    return {"focal_mm_after": round(F * rdc), "focal_ratio_before": _r(F / D, 1), "focal_ratio_after": _r(F * rdc / D, 1),
            "field_before_arcmin": [_r(f0w, 1), _r(f0h, 1)], "field_after_arcmin": [_r(f1w, 1), _r(f1h, 1)],
            "exposure_time_factor": f"{1 / rdc ** 2:.1f}x shorter",
            "note": "check it reaches focus and the sensor is inside the corrected field"}


def camera_fov(a):
    F, w, h, pix = _num(a, "telescope_focal_mm"), _num(a, "sensor_px_w"), _num(a, "sensor_px_h"), _num(a, "pixel_um")
    fw, fh, sc = _cam_field(F, w, h, pix)
    return {"field_arcmin": [_r(fw, 1), _r(fh, 1)], "field_deg": [_r(fw / 60, 2), _r(fh / 60, 2)],
            "pixel_scale_arcsec_per_px": _r(sc, 2), "sensor_mm": [_r(w * pix / 1000, 2), _r(h * pix / 1000, 2)]}


def sampling(a):
    F, pix, seeing = _num(a, "telescope_focal_mm"), _num(a, "pixel_um"), _num(a, "seeing_arcsec")
    sc = 206.265 * pix / F
    lo, hi = seeing / 3, seeing / 2
    if sc < lo:
        v, tip = "oversampled", f"bin 2x2 (-> {sc * 2:.2f}\"/px) or use a reducer"
    elif sc > hi * 1.3:
        v, tip = "undersampled", "stars may look blocky; longer focal length or smaller pixels match better (dither + drizzle helps)"
    else:
        v, tip = "well matched", "no change needed"
    return {"verdict": v, "pixel_scale_arcsec_per_px": _r(sc, 2), "ideal_range_arcsec_per_px": [_r(lo, 2), _r(hi, 2)], "tip": tip}


def planetary_focal_ratio(a):
    D, F, pix = _num(a, "aperture_mm"), _num(a, "telescope_focal_mm"), _num(a, "pixel_um")
    target, fr = 5 * pix, F / D
    b = target / fr
    out = {"target_focal_ratio": _r(target, 1), "native_focal_ratio": _r(fr, 1),
           "rule": "about 5x pixel size in um (3.5-5x is common)"}
    if b <= 1.1:
        out["barlow"] = "none needed: native focal ratio is already at or past the target"
    else:
        near = min(BARLOWS, key=lambda x: abs(x - b))
        out.update({"barlow_needed": _r(b, 1), "nearest_common_barlow": f"{near:g}x", "resulting_focal_ratio": _r(fr * near, 1)})
    return out


def _lookup_object(name):
    if not name:
        return None
    s = str(name).upper().replace(" ", "")
    m = re.search(r"\bM\s*(\d{1,3})\b", str(name).upper())
    if m and f"M{int(m.group(1))}" in OBJECT_SIZES:
        return OBJECT_SIZES[f"M{int(m.group(1))}"]
    for k, (label, maj, mn) in OBJECT_SIZES.items():
        if k in s or label.upper().replace(" ", "").replace("'", "") in s.replace("'", ""):
            return label, maj, mn
    if "DOUBLE" in s:
        return OBJECT_SIZES["NGC869/884"]
    return None


def object_fit(a):
    """Eyepiece (eyepiece_focal_mm + apparent_field_deg) or camera (sensor_px_w/h + pixel_um)."""
    obj = _lookup_object(a.get("object"))
    if obj:
        label, maj, mn = obj
    else:
        if "object_major_arcmin" not in a:
            raise ToolError(f"unknown object {a.get('object')!r}: pass object_major_arcmin and object_minor_arcmin")
        label, maj = a.get("object") or "object", _num(a, "object_major_arcmin")
        mn = _num(a, "object_minor_arcmin") if "object_minor_arcmin" in a else maj
    F = _num(a, "telescope_focal_mm")
    if a.get("eyepiece_focal_mm") not in (None, ""):
        fld = _num(a, "apparent_field_deg") / (F / _num(a, "eyepiece_focal_mm")) * 60
        frac, field = maj / fld, {"true_field_arcmin": _r(fld, 1)}
    else:
        fw, fh, _ = _cam_field(F, _num(a, "sensor_px_w"), _num(a, "sensor_px_h"), _num(a, "pixel_um"))
        frac, field = max(maj / fw, mn / fh), {"field_arcmin": [_r(fw, 1), _r(fh, 1)]}
    if frac <= 0.8:
        v = "Yes, with room around it"
    elif frac <= 1.0:
        v = "Just: it fills the field edge to edge"
    else:
        v = f"No: roughly the central {100 / frac:.0f}% is visible; use lower power, a reducer or a mosaic"
    out = {"verdict": v, "object": label, "object_size_arcmin": [maj, mn], **field, "size_to_field_ratio": _r(frac, 2)}
    if frac < 0.05:
        out["note"] = "tiny at this scale: more magnification or focal length will show it better"
    return out


def field_rotation(a):
    lat, alt, az = _num(a, "latitude_deg", False), _num(a, "altitude_deg", False), _num(a, "azimuth_deg", False)
    F, w, h, pix = _num(a, "telescope_focal_mm"), _num(a, "sensor_px_w"), _num(a, "sensor_px_h"), _num(a, "pixel_um")
    if not -90 <= lat <= 90 or not 0 <= alt < 90:
        raise ToolError("latitude must be -90..90 and altitude 0..<90")
    fw, fh, sc = _cam_field(F, w, h, pix)
    r = math.hypot(fw, fh) / 2 * 60
    rate = 15.04 * math.cos(math.radians(lat)) * abs(math.cos(math.radians(az))) / math.cos(math.radians(alt))
    out = {"rotation_rate_arcsec_per_s": _r(rate, 2), "corner_distance_arcmin": _r(r / 60, 1), "pixel_scale_arcsec": _r(sc, 2)}
    if rate < 1e-6:
        out["max_exposure_s"] = "unlimited by rotation"
        out["verdict"] = "field rotation is essentially zero here (due east or west); tracking accuracy limits you"
    else:
        out["max_exposure_s"] = round(sc / (r * rate * 4.8481e-6))
        out["verdict"] = "rotation is worst near the meridian and high up, smallest east/west"
    return out


# ---------------------------------------------------------------------------------------------
def _schema(name, desc, props, required=None):
    def prop(t, d):
        return {"type": t, "description": d} if d else {"type": t}
    return {"type": "function", "function": {"name": name, "description": desc, "parameters": {
        "type": "object", "properties": {k: prop(t, d) for k, (t, d) in props.items()},
        "required": required or list(props)}}}


N = "number"
P_F = ("number", None)
P_D = ("number", None)
P_FE = ("number", None)
P_AF = ("number", None)
P_W = ("number", None)
P_H = ("number", None)
P_PIX = ("number", None)

TOOLS = {
    "eyepiece_view": (eyepiece_view, _schema("eyepiece_view", "Magnification and true field for a telescope + eyepiece.",
                                              {"telescope_focal_mm": P_F, "eyepiece_focal_mm": P_FE, "apparent_field_deg": P_AF})),
    "exit_pupil": (exit_pupil, _schema("exit_pupil", "Exit pupil and whether it is usable.",
                                        {"aperture_mm": P_D, "telescope_focal_mm": P_F, "eyepiece_focal_mm": P_FE})),
    "scope_limits": (scope_limits, _schema("scope_limits", "Max useful magnification, Dawes limit, limiting magnitude, light grasp.",
                                            {"aperture_mm": P_D})),
    "barlow": (barlow, _schema("barlow", "Effect of a Barlow on magnification, true field and focal ratio.",
                                {"telescope_focal_mm": P_F, "aperture_mm": P_D, "barlow_factor": (N, "e.g. 2, 2.5, 3, 5"),
                                 "eyepiece_focal_mm": P_FE, "apparent_field_deg": P_AF},
                                required=["telescope_focal_mm", "barlow_factor", "eyepiece_focal_mm"])),
    "focal_reducer": (focal_reducer, _schema("focal_reducer", "Effect of a focal reducer on focal length, f-ratio, camera field, exposure.",
                                              {"telescope_focal_mm": P_F, "aperture_mm": P_D, "reducer_factor": (N, "e.g. 0.5, 0.63, 0.8"),
                                               "sensor_px_w": P_W, "sensor_px_h": P_H, "pixel_um": P_PIX})),
    "camera_fov": (camera_fov, _schema("camera_fov", "Camera field of view and pixel scale on a telescope.",
                                        {"telescope_focal_mm": P_F, "sensor_px_w": P_W, "sensor_px_h": P_H, "pixel_um": P_PIX})),
    "sampling": (sampling, _schema("sampling", "Is the camera over-, under- or well sampled for the seeing?",
                                    {"telescope_focal_mm": P_F, "pixel_um": P_PIX, "seeing_arcsec": (N, None)})),
    "planetary_focal_ratio": (planetary_focal_ratio, _schema("planetary_focal_ratio", "Target focal ratio and Barlow for planetary imaging.",
                                                              {"aperture_mm": P_D, "telescope_focal_mm": P_F, "pixel_um": P_PIX})),
    "object_fit": (object_fit, _schema("object_fit", "Does an object fit in an eyepiece view or camera frame? Give eyepiece fields OR sensor fields.",
                                        {"object": ("string", "object name or catalog id, e.g. M42"), "telescope_focal_mm": P_F,
                                         "eyepiece_focal_mm": P_FE, "apparent_field_deg": P_AF,
                                         "sensor_px_w": P_W, "sensor_px_h": P_H, "pixel_um": P_PIX},
                                        required=["object", "telescope_focal_mm"])),
    "field_rotation": (field_rotation, _schema("field_rotation", "Longest exposure on an alt-az mount before field rotation smears corners by a pixel.",
                                                {"latitude_deg": (N, None), "altitude_deg": (N, None),
                                                 "azimuth_deg": (N, "target azimuth, 0 = north"), "telescope_focal_mm": P_F,
                                                 "sensor_px_w": P_W, "sensor_px_h": P_H, "pixel_um": P_PIX})),
}
SCHEMAS = [s for _, s in TOOLS.values()] + [CALC_SCHEMA]


def dispatch(name, args):
    """Run a tool call; always returns a string (errors are reported, not raised, so the model can retry)."""
    if isinstance(args, str):
        try:
            args = json.loads(args) if args.strip() else {}
        except json.JSONDecodeError:
            return json.dumps({"error": "arguments are not valid JSON"})
    if not isinstance(args, dict):
        return json.dumps({"error": "arguments must be an object"})
    if name == "calc":
        ex = args.get("expressions", [])
        if isinstance(ex, str):
            try:
                ex = json.loads(ex)
            except Exception:
                ex = [ln for ln in ex.splitlines() if ln.strip()]
        return calc(ex)[0]
    if name not in TOOLS:
        return json.dumps({"error": f"no tool named {name!r}", "tools": list(TOOLS) + ["calc"]})
    try:
        return json.dumps(TOOLS[name][0](args), ensure_ascii=False)
    except ToolError as e:
        return json.dumps({"error": str(e)})
    except (ValueError, ZeroDivisionError, OverflowError) as e:
        return json.dumps({"error": f"bad input: {e}"})


if __name__ == "__main__":
    print(dispatch("camera_fov", {"telescope_focal_mm": 360, "sensor_px_w": 3000, "sensor_px_h": 2000, "pixel_um": "4.0"}))
    print(dispatch("object_fit", {"object": "the Beehive Cluster (M44)", "telescope_focal_mm": 360, "sensor_px_w": 3000, "sensor_px_h": 2000, "pixel_um": 4}))
    print(dispatch("field_rotation", {"latitude_deg": 52, "altitude_deg": 30, "azimuth_deg": 180, "telescope_focal_mm": 360, "sensor_px_w": 1920, "sensor_px_h": 1080, "pixel_um": 2.9}))
    print(dispatch("camera_fov", {"telescope_focal_mm": 0}))
    print(len(json.dumps(SCHEMAS)), "chars of tool schemas")
