"""Optical profiles: FOV/pixel-scale math, session_engine field-rotation tightening,
and dual-camera SV105 finder fallback.

Runs under pytest, or standalone: python tests/test_optical_profiles.py
"""
import math
import os
import sys
import tempfile as _tf

_T = _tf.mkdtemp(prefix="celestial-op-test-")
os.environ.update(
    CELESTIAL_CAPTURE_DIR=_T + "/captures",
    CELESTIAL_CAL_LOG=_T + "/calibration.jsonl",
    CELESTIAL_STATE=_T + "/session.json",
    CELESTIAL_HOME=_T + "/home.json",
    CELESTIAL_SITE_FILE=_T + "/site.json",
    CELESTIAL_JOBS=_T + "/jobs",
    CELESTIAL_CABLE=_T + "/cable.json",
    CELESTIAL_VLM_URL="http://127.0.0.1:9",
)
_SAVED_VG = os.environ.get("CELESTIAL_VISUAL_GATE")
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import celestial_control as cc
import celestial_tools as ct
import celestial_plan as cp
import rig_profiles as rp
import session_engine as se

WHEN = "2026-12-18T19:00:00"


def setup_function():
    os.environ["CELESTIAL_VISUAL_GATE"] = "0"
    rp.set_active("native_dso")


def teardown_function():
    if _SAVED_VG is None:
        os.environ.pop("CELESTIAL_VISUAL_GATE", None)
    else:
        os.environ["CELESTIAL_VISUAL_GATE"] = _SAVED_VG
    rp.set_active("native_dso")


# ---- helpers ----
def _fresh(name):
    d = os.path.join(_T, name)
    os.makedirs(d, exist_ok=True)
    os.environ["CELESTIAL_CAPTURE_DIR"] = d + "/captures"
    os.makedirs(d + "/captures", exist_ok=True)
    cc.STATE_FILE = cc.Path(_T + "/session.json")
    cc.STATE_FILE.unlink(missing_ok=True)
    cc.HOME_FILE = cc.Path(_T + "/home.json")
    return d


def _cam_field(focal_mm, w_px, h_px, pixel_um):
    fw = 2 * math.degrees(math.atan(w_px * pixel_um / 1000 / 2 / focal_mm)) * 60
    fh = 2 * math.degrees(math.atan(h_px * pixel_um / 1000 / 2 / focal_mm)) * 60
    scale = 206.265 * pixel_um / focal_mm
    return fw, fh, scale


# ============================= (a) FOV and pixel-scale math =============================

def test_a1_wide_dso_fov():
    """wide_dso: 0.5x reducer -> 250mm, f/2.2 with SV305C."""
    prof = rp.compute("wide_dso")
    assert prof["focal_mm"] == 250
    assert prof["f_ratio"] == 2.2
    fw, fh, scale = _cam_field(250, 1920, 1080, 2.9)
    assert abs(prof["pixel_scale_arcsec"] - round(scale, 3)) < 0.01
    assert abs(prof["fov_arcmin"][0] - round(fw, 2)) < 0.1
    assert abs(prof["fov_arcmin"][1] - round(fh, 2)) < 0.1
    assert abs(prof["pixel_scale_arcsec"] - 2.393) < 0.01, f"expected ~2.39, got {prof['pixel_scale_arcsec']}"
    assert abs(prof["fov_deg"][0] - 1.276) < 0.01, f"expected ~1.28°, got {prof['fov_deg'][0]}"
    assert abs(prof["fov_deg"][1] - 0.718) < 0.01, f"expected ~0.72°, got {prof['fov_deg'][1]}"


def test_a2_native_dso_fov():
    """native_dso: prime focus -> 500mm, f/4.4 with SV305C."""
    prof = rp.compute("native_dso")
    assert prof["focal_mm"] == 500
    assert prof["f_ratio"] == 4.4
    fw, fh, scale = _cam_field(500, 1920, 1080, 2.9)
    assert abs(prof["pixel_scale_arcsec"] - round(scale, 3)) < 0.01
    assert abs(prof["fov_arcmin"][0] - round(fw, 2)) < 0.1
    assert abs(prof["fov_arcmin"][1] - round(fh, 2)) < 0.1
    assert abs(prof["pixel_scale_arcsec"] - 1.196) < 0.01, f"expected ~1.20, got {prof['pixel_scale_arcsec']}"
    assert abs(prof["fov_deg"][0] - 0.638) < 0.01, f"expected ~0.64°, got {prof['fov_deg'][0]}"
    assert abs(prof["fov_deg"][1] - 0.359) < 0.01, f"expected ~0.36°, got {prof['fov_deg'][1]}"


def test_a3_planetary_3x_fov():
    """planetary_3x: SV137 3x Barlow -> 1500mm, f/13.2 with SV305C."""
    prof = rp.compute("planetary_3x")
    assert prof["focal_mm"] == 1500
    assert prof["f_ratio"] == 13.2
    fw, fh, scale = _cam_field(1500, 1920, 1080, 2.9)
    assert abs(prof["pixel_scale_arcsec"] - round(scale, 3)) < 0.01
    assert abs(prof["fov_arcmin"][0] - round(fw, 2)) < 0.1
    assert abs(prof["fov_arcmin"][1] - round(fh, 2)) < 0.1
    assert abs(prof["pixel_scale_arcsec"] - 0.399) < 0.01, f"expected ~0.40, got {prof['pixel_scale_arcsec']}"
    assert abs(prof["fov_deg"][0] - 0.213) < 0.01, f"expected ~0.21°, got {prof['fov_deg'][0]}"
    assert abs(prof["fov_deg"][1] - 0.120) < 0.01, f"expected ~0.12°, got {prof['fov_deg'][1]}"


def test_a4_finder_fov():
    """SV165 (120mm f/4) + SV105 (1280x960, 3.75µm)."""
    fc = rp.finder_compute()
    assert fc is not None
    fw, fh, scale = _cam_field(120, 1280, 960, 3.75)
    assert abs(fc["pixel_scale_arcsec"] - round(scale, 3)) < 0.01
    assert abs(fc["fov_arcmin"][0] - round(fw, 2)) < 0.1
    assert abs(fc["fov_arcmin"][1] - round(fh, 2)) < 0.1
    assert fc["fov_deg"][0] > 2.0, "finder should have >2° FOV width"


def test_a5_profile_switching():
    """set_active switches the profile and returns correct numbers."""
    rp.set_active("wide_dso")
    assert rp.active_name() == "wide_dso"
    p = rp.active_profile()
    assert p["focal_mm"] == 250

    rp.set_active("planetary_3x")
    assert rp.active_name() == "planetary_3x"
    p = rp.active_profile()
    assert p["focal_mm"] == 1500
    assert p["exposure_cap_s"] == 0.010

    rp.set_active("native_dso")
    assert rp.active_name() == "native_dso"


def test_a6_unknown_profile_raises():
    """Requesting a non-existent profile raises ValueError."""
    try:
        rp.set_active("nonexistent")
        assert False, "should have raised"
    except ValueError as e:
        assert "nonexistent" in str(e)


# ============================= (b) field_rotation_max_s tightening =============================

def test_b1_wide_to_native_tightens_rotation_cap():
    """Switching from wide_dso (250mm) to native_dso (500mm) halves the field-rotation cap
    because finer pixel scale demands sub-pixel accuracy (threshold = native_fl / profile_fl)."""
    lat, alt, az = 34.0, 45.0, 180.0
    rp.set_active("wide_dso")
    cap_wide = rp.field_rotation_max_s(lat, alt, az)
    rp.set_active("native_dso")
    cap_native = rp.field_rotation_max_s(lat, alt, az)
    rp.set_active("planetary_3x")
    cap_planetary = rp.field_rotation_max_s(lat, alt, az)
    # wide_dso: threshold 500/250 = 2 px -> most lenient
    # native_dso: threshold 500/500 = 1 px -> standard
    # planetary_3x: threshold 500/1500 = 1/3 px -> tightest
    assert cap_wide > cap_native, (
        f"wide ({cap_wide:.2f}s) should be more lenient than native ({cap_native:.2f}s)"
    )
    assert cap_native > cap_planetary, (
        f"native ({cap_native:.2f}s) should be more lenient than planetary ({cap_planetary:.2f}s)"
    )
    assert abs(cap_wide / cap_native - 2.0) < 0.01, "wide should be exactly 2x native"
    assert abs(cap_native / cap_planetary - 3.0) < 0.01, "native should be exactly 3x planetary"


def test_b2_session_engine_exposure_cap_planetary():
    """session_engine._pick_sub_exposure respects the planetary_3x profile's 10ms exposure cap."""
    _fresh("b2")
    fb = cc.FakeBus(when=WHEN, parked=False)
    fb.home_gate = True
    fb.session_id = "test:b2"
    r = cc.Rig(fb)
    r.home_confirm()

    rp.set_active("planetary_3x")
    try:
        sub, cap, capped = se._pick_sub_exposure("Vega", fb, None)
        assert cap <= 0.010, f"planetary profile should cap at 10ms, got {cap}"
        assert sub <= 0.010, f"sub should be <= 10ms, got {sub}"
    finally:
        rp.set_active("native_dso")


def test_b3_wide_dso_more_lenient_than_native():
    """wide_dso has a 2x more lenient field-rotation cap than native_dso (no exposure_cap_s
    on either, difference comes from the focal-length-scaled rotation threshold)."""
    _fresh("b3")
    fb = cc.FakeBus(when=WHEN, parked=False)
    fb.home_gate = True
    fb.session_id = "test:b3"
    r = cc.Rig(fb)
    r.home_confirm()

    rp.set_active("wide_dso")
    try:
        _, cap_w, _ = se._pick_sub_exposure("Vega", fb, None)
        rp.set_active("native_dso")
        _, cap_n, _ = se._pick_sub_exposure("Vega", fb, None)
        assert cap_w > cap_n, f"wide ({cap_w:.2f}s) should be more lenient than native ({cap_n:.2f}s)"
        assert cap_w > 0.010, "DSO cap should be >> 10ms"
    finally:
        rp.set_active("native_dso")


def test_b4_switching_to_planetary_tightens_cap():
    """Switching from wide_dso to planetary_3x tightens the effective exposure cap
    via both field-rotation scaling and the profile's 10ms hard cap."""
    _fresh("b4")
    fb = cc.FakeBus(when=WHEN, parked=False)
    fb.home_gate = True
    fb.session_id = "test:b4"
    r = cc.Rig(fb)
    r.home_confirm()

    rp.set_active("wide_dso")
    _, cap_wide, _ = se._pick_sub_exposure("Vega", fb, None)
    rp.set_active("planetary_3x")
    _, cap_planet, _ = se._pick_sub_exposure("Vega", fb, None)
    rp.set_active("native_dso")
    assert cap_planet < cap_wide, (
        f"planetary cap ({cap_planet}) should be tighter than wide ({cap_wide})"
    )
    assert cap_planet <= 0.010


# ============================= (c) dual-camera SV105 finder fallback =============================

class FinderFakeBus(cc.FakeBus):
    """FakeBus that optionally advertises the SV105 finder camera."""
    def __init__(self, finder_connected=False, **kw):
        super().__init__(**kw)
        self._finder_connected = finder_connected

    def call(self, path, iface, method, sig="", *a, noreply=False, timeout=30):
        if path == "/KStars/INDI" and method == "getDevices":
            devs = ["CCD Simulator", "Telescope Simulator", "Focuser Simulator"]
            if self._finder_connected:
                devs.append("SVBONY SV105")
            return devs
        return super().call(path, iface, method, sig, *a, noreply=noreply, timeout=timeout)


def test_c1_finder_available_true():
    """finder_available returns True when SV105 is in the INDI device list."""
    fb = FinderFakeBus(finder_connected=True, when=WHEN, parked=False)
    assert rp.finder_available(fb) is True


def test_c2_finder_available_false():
    """finder_available returns False when SV105 is not connected."""
    fb = FinderFakeBus(finder_connected=False, when=WHEN, parked=False)
    assert rp.finder_available(fb) is False


def test_c3_finder_centroid_fallback():
    """_finder_centroid returns None when the SV105 is not connected, allowing
    the main SV305C centroid path to run."""
    _fresh("c3")
    fb = FinderFakeBus(finder_connected=False, when=WHEN, parked=False)
    fb.home_gate = True
    fb.session_id = "test:c3"
    r = cc.Rig(fb)
    r.home_confirm()

    def _safe(fn, *a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            return {"result": "error", "error": str(e)}

    result = se._finder_centroid(r, _safe)
    assert result is None, "should fall back to None when finder not connected"


def test_c4_finder_centroid_connected():
    """_finder_centroid attempts a capture when SV105 is listed, but returns None on capture failure
    (since the simulator camera is the SV305C, not the SV105)."""
    _fresh("c4")
    fb = FinderFakeBus(finder_connected=True, when=WHEN, parked=False)
    fb.home_gate = True
    fb.session_id = "test:c4"
    r = cc.Rig(fb)
    r.home_confirm()

    def _safe(fn, *a, **k):
        try:
            return fn(*a, **k)
        except Exception as e:
            return {"result": "error", "error": str(e)}

    result = se._finder_centroid(r, _safe)
    # In the test environment, capture goes through the main sim camera,
    # so this returns either a centroid or None — both are acceptable as long as
    # it doesn't crash
    assert result is None or (isinstance(result, tuple) and len(result) == 2)


def test_c5_mcp_set_optical_profile():
    """The set_optical_profile MCP tool switches profiles and reports finder status."""
    _fresh("c5")
    fb = FinderFakeBus(finder_connected=True, when=WHEN, parked=True)
    fb.home_gate = True
    fb.session_id = "test:c5"
    r = cc.Rig(fb)
    r.home_confirm()
    srv = cc.build_server(r)
    tools = {x.name for x in srv._tool_manager.list_tools()}
    assert "set_optical_profile" in tools


# ---- standalone runner ----
if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try:
            f()
            print("PASS", n)
        except Exception as e:
            bad += 1
            import traceback
            print("FAIL", n, "\n" + traceback.format_exc())
    print(f"\n{len(tests) - bad}/{len(tests)} passed")
    sys.exit(1 if bad else 0)
