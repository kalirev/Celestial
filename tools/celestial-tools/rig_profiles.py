"""Optical profile loader and dual-camera support for the Celestial rig.

Loads Presets/optical_profiles.json once, provides:
  - load_profiles()          -> the full hardware inventory and profiles dict
  - active_profile()         -> the currently selected profile dict (with computed FOV/scale)
  - set_active(name)         -> switch profile; returns the computed profile dict
  - compute(profile, camera) -> pixel scale, FOV, field-rotation cap for a profile+camera pair
  - finder_available(bus)    -> True if the SV105 finder camera is connected
  - finder_compute()         -> pixel scale, FOV for the finder train (SV165+SV105)
"""
import json
import math
import os
from pathlib import Path

_PROFILES_PATH = Path(__file__).resolve().parent.parent.parent / "Presets" / "optical_profiles.json"
_DATA = None
_ACTIVE = os.environ.get("CELESTIAL_OPTICAL_PROFILE", "native_dso")


def _load():
    global _DATA
    if _DATA is None:
        _DATA = json.loads(_PROFILES_PATH.read_text())
    return _DATA


def load_profiles():
    return _load()


def _cam_field(focal_mm, w_px, h_px, pixel_um):
    fw = 2 * math.degrees(math.atan(w_px * pixel_um / 1000 / 2 / focal_mm)) * 60
    fh = 2 * math.degrees(math.atan(h_px * pixel_um / 1000 / 2 / focal_mm)) * 60
    scale = 206.265 * pixel_um / focal_mm
    return fw, fh, scale


def compute(profile_name=None, camera=None):
    """Compute FOV and pixel scale for a named profile (or the active one) with the given camera dict."""
    d = _load()
    name = profile_name or _ACTIVE
    p = d["profiles"].get(name)
    if p is None:
        raise ValueError(f"unknown optical profile {name!r}; choose from {list(d['profiles'])}")
    cam = camera or d["main_camera"]
    fl = p["focal_mm"]
    fw, fh, scale = _cam_field(fl, cam["width_px"], cam["height_px"], cam["pixel_um"])
    return {
        "profile": name,
        "label": p["label"],
        "focal_mm": fl,
        "f_ratio": p["f_ratio"],
        "aperture_mm": d["telescope"]["aperture_mm"],
        "pixel_scale_arcsec": round(scale, 3),
        "fov_arcmin": [round(fw, 2), round(fh, 2)],
        "fov_deg": [round(fw / 60, 3), round(fh / 60, 3)],
        "camera": cam["name"],
        "sensor_px": [cam["width_px"], cam["height_px"]],
        "pixel_um": cam["pixel_um"],
        "defaults": p.get("defaults", {}),
        "exposure_cap_s": p.get("exposure_cap_s"),
    }


def active_profile():
    return compute(_ACTIVE)


def active_name():
    return _ACTIVE


def set_active(name):
    global _ACTIVE
    d = _load()
    if name not in d["profiles"]:
        raise ValueError(f"unknown profile {name!r}; choose from {list(d['profiles'])}")
    _ACTIVE = name
    return compute(name)


def field_rotation_max_s(lat, alt, az, profile_name=None):
    """Max sub-exposure before field rotation smears a corner by the profile's pixel scale.

    At longer focal lengths the pixel scale is finer, so we allow fewer pixels of
    trailing: threshold = native_focal / profile_focal pixels.  This makes wide_dso
    (250 mm) 2× more lenient, native_dso (500 mm) 1 pixel, and planetary_3x (1500 mm)
    3× tighter than the classic 1-pixel formula.
    """
    d = _load()
    name = profile_name or _ACTIVE
    p = d["profiles"][name]
    cam = d["main_camera"]
    native_fl = d["telescope"]["native_focal_mm"]
    r_px = math.hypot(cam["width_px"] / 2, cam["height_px"] / 2)
    threshold_px = native_fl / p["focal_mm"]
    earth_rate = 7.2921e-5
    rate = earth_rate * math.cos(math.radians(lat)) * abs(math.cos(math.radians(az))) / max(0.02, math.cos(math.radians(alt)))
    return 600.0 if rate < 1e-9 else min(600.0, threshold_px / (rate * r_px))


# ---- dual-camera (finder) support ----

def finder_compute():
    """Compute FOV and pixel scale for the finder train (SV165 + SV105)."""
    d = _load()
    f = d.get("finder")
    if not f:
        return None
    scope, cam = f["scope"], f["camera"]
    fw, fh, scale = _cam_field(scope["focal_mm"], cam["width_px"], cam["height_px"], cam["pixel_um"])
    return {
        "scope": scope["name"],
        "camera": cam["name"],
        "focal_mm": scope["focal_mm"],
        "f_ratio": scope["f_ratio"],
        "aperture_mm": scope["aperture_mm"],
        "pixel_scale_arcsec": round(scale, 3),
        "fov_arcmin": [round(fw, 2), round(fh, 2)],
        "fov_deg": [round(fw / 60, 3), round(fh / 60, 3)],
        "sensor_px": [cam["width_px"], cam["height_px"]],
        "pixel_um": cam["pixel_um"],
    }


def finder_available(bus):
    """Check if the SV105 finder camera is connected via INDI."""
    try:
        devs = bus.call("/KStars/INDI", "org.kde.kstars.INDI", "getDevices") or []
        for dev in devs:
            if "SV105" in dev or "sv105" in dev.lower():
                return True
    except Exception:
        pass
    return False
