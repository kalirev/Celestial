"""session_engine: drift-guarded live stacker tests.

Covers: (a) field_rotation_max_s clamping, (b) happy-path capture+stack with sharpness rejection,
(c) drift-triggered recenter, (d) cloud-abort circuit breaker, (e) altitude floor pre-flight & mid-session.
Runs under pytest, or standalone: python tests/test_session_engine.py
"""
import array
import math
import os
import sys
import tempfile as _tf

_T = _tf.mkdtemp(prefix="celestial-se-test-")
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
import session_engine as se
import numpy as np

WHEN = "2026-12-18T19:00:00"


def setup_function():
    os.environ["CELESTIAL_VISUAL_GATE"] = "0"


def teardown_function():
    if _SAVED_VG is None:
        os.environ.pop("CELESTIAL_VISUAL_GATE", None)
    else:
        os.environ["CELESTIAL_VISUAL_GATE"] = _SAVED_VG


# ------------------------------------------------------------------------------------------------ helpers
def _fresh(name):
    d = os.path.join(_T, name)
    os.makedirs(d, exist_ok=True)
    os.environ["CELESTIAL_CAPTURE_DIR"] = d + "/captures"
    os.makedirs(d + "/captures", exist_ok=True)
    cc.STATE_FILE = cc.Path(_T + "/session.json")
    cc.STATE_FILE.unlink(missing_ok=True)
    cc.HOME_FILE = cc.Path(_T + "/home.json")
    return d


def write_fits(path, w, h, vals):
    """Unsigned 16-bit FITS (BZERO 32768)."""
    cards = [
        f"{'SIMPLE':<8}= {'T':>20}",
        f"{'BITPIX':<8}= {16:>20}",
        f"{'NAXIS':<8}= {2:>20}",
        f"{'NAXIS1':<8}= {w:>20}",
        f"{'NAXIS2':<8}= {h:>20}",
        f"{'BZERO':<8}= {32768:>20}",
        f"{'BSCALE':<8}= {1:>20}",
        "END",
    ]
    hdr = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
    a = array.array("h", (int(max(0, min(65535, v))) - 32768 for v in vals))
    a.byteswap()
    data = a.tobytes()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(hdr + data + b"\0" * (-len(data) % 2880))
    return path


def _make_sharp_frame(w=100, h=100, seed=42, brightness=20000):
    """A sharp frame with a bright disc in the centre and fine texture."""
    import random
    rng = random.Random(seed)
    vals = []
    cx, cy, r = w / 2, h / 2, min(w, h) / 5
    for y in range(h):
        for x in range(w):
            d = math.hypot(x - cx, y - cy)
            if d < r:
                edge = max(0.0, min(1.0, (r - d) / 1.5 + 0.5))
                tex = 1500 * ((x // 4 + y // 4) % 2)
                v = int(edge * (brightness + tex)) + rng.randint(0, 30)
            else:
                v = 500 + rng.randint(0, 30)
            vals.append(v)
    return vals, w, h


def _make_soft_frame(w=100, h=100, seed=42, brightness=15000):
    """A blurred (defocused) frame — lower sharpness."""
    import random
    rng = random.Random(seed)
    vals = []
    cx, cy, r = w / 2, h / 2, min(w, h) / 3
    for y in range(h):
        for x in range(w):
            d = math.hypot(x - cx, y - cy)
            if d < r:
                edge = max(0.0, min(1.0, (r - d) / 8.0))
                v = int(edge * brightness) + rng.randint(0, 20)
            else:
                v = 500 + rng.randint(0, 20)
            vals.append(v)
    return vals, w, h


def _make_drifted_frame(w=100, h=100, seed=42, dx=30, dy=0, brightness=20000):
    """Sharp frame with the disc shifted by (dx, dy) pixels. Uses a smaller disc radius so it
    stays fully in-frame even after shifting, preserving sharpness."""
    import random
    rng = random.Random(seed)
    vals = []
    cx, cy, r = w / 2 + dx, h / 2 + dy, min(w, h) / 8
    for y in range(h):
        for x in range(w):
            d = math.hypot(x - cx, y - cy)
            if d < r:
                edge = max(0.0, min(1.0, (r - d) / 1.5 + 0.5))
                tex = 1500 * ((x // 4 + y // 4) % 2)
                v = int(edge * (brightness + tex)) + rng.randint(0, 30)
            else:
                v = 500 + rng.randint(0, 30)
            vals.append(v)
    return vals, w, h


def _make_noise_frame(w=100, h=100, seed=42):
    """Pure noise frame — simulates cloud-out."""
    import random
    rng = random.Random(seed)
    return [500 + rng.randint(0, 20) for _ in range(w * h)], w, h


class SessionFakeBus(cc.FakeBus):
    """FakeBus that produces configurable FITS frames from a queue."""

    def __init__(self, frames=None, **kw):
        super().__init__(**kw)
        self._frames = list(frames or [])
        self._frame_idx = 0
        self._capture_dir = None

    def _fake_fits(self, w=320, h=180):
        if self._frame_idx < len(self._frames):
            vals, fw, fh = self._frames[self._frame_idx]
            self._frame_idx += 1
            cards = [
                f"{'SIMPLE':<8}= {'T':>20}",
                f"{'BITPIX':<8}= {16:>20}",
                f"{'NAXIS':<8}= {2:>20}",
                f"{'NAXIS1':<8}= {fw:>20}",
                f"{'NAXIS2':<8}= {fh:>20}",
                f"{'BZERO':<8}= {32768:>20}",
                f"{'BSCALE':<8}= {1:>20}",
                "END",
            ]
            hdr = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
            a = array.array("h", (int(max(0, min(65535, v))) - 32768 for v in vals))
            a.byteswap()
            data = a.tobytes()
            return hdr + data + b"\0" * (-len(data) % 2880)
        return super()._fake_fits(w, h)


class AltitudeFakeBus(cc.FakeBus):
    """FakeBus that can override altitude computations."""

    def __init__(self, alt_sequence=None, **kw):
        super().__init__(**kw)
        self._alt_seq = list(alt_sequence or [])
        self._alt_idx = 0

    def _altaz(self):
        if self._alt_idx < len(self._alt_seq):
            alt = self._alt_seq[self._alt_idx]
            self._alt_idx += 1
            return 180.0, alt
        return super()._altaz()


def _vega_rig(bus_cls=cc.FakeBus, frames=None, **kw):
    """Rig pointed at Vega (high, non-planetary) with home confirmed."""
    if frames is not None and issubclass(bus_cls, SessionFakeBus):
        fb = bus_cls(frames=frames, when=WHEN, parked=False, **kw)
    else:
        fb = bus_cls(when=WHEN, parked=False, **kw)
    # Put a bright star at Vega's position
    vra, vdec = 18.6156, 38.7837
    jd = ct.julian_day(ct._when(WHEN))
    jnow = ct.precess_j2000_to_date(vra, vdec, jd)
    fb.bright = (jnow[0], jnow[1], 0.02)
    r = cc.Rig(fb)
    # Confirm home
    fb.home_gate = True
    fb.session_id = "test:1"
    r.home_confirm()
    return r, fb


# ------------------------------------------------------------------------------------------------ (a) field rotation clamping
def test_a_field_rotation_clamps_long_sub():
    """User requests 30s sub but field rotation allows only ~X s -> clamped."""
    d = _fresh("a1")
    r, fb = _vega_rig()
    bus = r.bus

    alt, az = se._altaz_now("Vega", bus)
    fr_cap = se._field_rotation_cap("Vega", bus)
    assert fr_cap > 0 and fr_cap < 600

    # Request a sub much longer than the cap
    sub, cap, capped = se._pick_sub_exposure("Vega", bus, 30.0)
    if cap < 30.0:
        assert sub == cap, f"sub {sub} should be clamped to cap {cap}"
        assert capped == cap, f"field_rotation_cap_s should record the cap"
    else:
        assert sub == 30.0


def test_a_planetary_default_exposure():
    """Planetary targets get <= 10ms default sub-exposure."""
    d = _fresh("a2")
    r, fb = _vega_rig()
    bus = r.bus

    sub, cap, capped = se._pick_sub_exposure("Moon", bus, None)
    assert sub <= se.PLANETARY_MAX_EXPOSURE_S
    assert capped is None  # no user value to clamp


def test_a_user_sub_within_cap_not_clamped():
    """User requests sub within the rotation cap -> no clamping."""
    d = _fresh("a3")
    r, fb = _vega_rig()
    bus = r.bus

    fr_cap = se._field_rotation_cap("Vega", bus)
    user_sub = min(fr_cap / 2, 2.0)
    sub, cap, capped = se._pick_sub_exposure("Vega", bus, user_sub)
    assert sub == user_sub
    assert capped is None


# ------------------------------------------------------------------------------------------------ (b) happy path: 5 frames, reject 1 soft, stack 4
def test_b_happy_path_stack():
    """5 frames: 4 sharp + 1 soft. The soft one is rejected, 4 are stacked into FITS + PNG."""
    d = _fresh("b1")

    # Build frame queue: sharp, sharp, SOFT, sharp, sharp
    sharp1 = _make_sharp_frame(100, 100, seed=1)
    sharp2 = _make_sharp_frame(100, 100, seed=2)
    soft = _make_soft_frame(100, 100, seed=3)
    sharp3 = _make_sharp_frame(100, 100, seed=4)
    sharp4 = _make_sharp_frame(100, 100, seed=5)

    # We need 6 frames total: 1 for the initial reference + 5 in the loop
    # But the first capture is for the reference centroid, then 5 more for integration.
    # With sub=2s and total=10s we need 5 frames at 2s each.
    # Actually let's control total_integration_s carefully.
    # Reference frame = sharp1 (counts toward integration).
    # Then 4 more needed: sharp2 (accepted), soft (rejected), sharp3 (accepted), sharp4 (accepted).
    # We need effective = 2s * 4 = 8s (ref + 3 more accepted), so set total to 8s.
    # Actually: ref frame adds sub to effective_s, then we need 3 more accepted -> 4 total * sub.

    all_frames = [sharp1, sharp2, soft, sharp3, sharp4]
    fb = SessionFakeBus(frames=all_frames, when=WHEN, parked=False)
    vra, vdec = 18.6156, 38.7837
    jd = ct.julian_day(ct._when(WHEN))
    jnow = ct.precess_j2000_to_date(vra, vdec, jd)
    fb.bright = (jnow[0], jnow[1], 0.02)
    fb.home_gate = True
    fb.session_id = "test:b1"
    r = cc.Rig(fb)
    r.home_confirm()

    out_dir = d + "/output"
    result = se.run_session(
        "Vega",
        total_integration_s=6.0,  # ref(2s) + need 2 more accepted = 6s total
        sub_exposure_s=2.0,
        gain=120,
        sharpness_floor_ratio=0.70,
        verify=False,
        output_dir=out_dir,
        _rig=r,
    )

    assert result["frames_stacked"] >= 3, f"Expected >=3 stacked, got {result}"
    assert result["frames_rejected"] >= 1, f"Expected >=1 rejected, got {result}"
    assert result.get("stack_path") and os.path.exists(result["stack_path"]), "FITS output missing"
    assert result.get("png_path") and os.path.exists(result["png_path"]), "PNG output missing"
    # Verify the PNG is a valid 16-bit PNG
    with open(result["png_path"], "rb") as f:
        assert f.read(8) == b"\x89PNG\r\n\x1a\n"
    # Verify the FITS is readable
    w, h, rows, step = cc._fits_read(result["stack_path"], step=1)
    assert w == 100 and h == 100


# ------------------------------------------------------------------------------------------------ (c) drift triggers recenter
def test_c_drift_triggers_recenter():
    """When centroid drifts > 25% of FOV, run_session recenters via center_and_track."""
    d = _fresh("c1")

    # Use same-sized sharp frames; we'll simulate drift by monkeypatching _centroid
    frames = [_make_sharp_frame(100, 100, seed=i) for i in range(10, 18)]
    fb = SessionFakeBus(frames=frames, when=WHEN, parked=False)
    vra, vdec = 18.6156, 38.7837
    jd = ct.julian_day(ct._when(WHEN))
    jnow = ct.precess_j2000_to_date(vra, vdec, jd)
    fb.bright = (jnow[0], jnow[1], 0.02)
    fb.home_gate = True
    fb.session_id = "test:c1"
    r = cc.Rig(fb)
    r.home_confirm()

    # Track center_and_track calls for recentering
    cat_calls = []
    real_cat = r.center_and_track
    def tracked_cat(*a, **k):
        cat_calls.append(1)
        return real_cat(*a, **k)
    r.center_and_track = tracked_cat

    # Monkeypatch _centroid: after the first 2 reads, return a heavily drifted centroid
    original_centroid = se._centroid
    centroid_call_count = [0]
    def drifting_centroid(gray):
        centroid_call_count[0] += 1
        real = original_centroid(gray)
        if real is None:
            return None
        if centroid_call_count[0] >= 3:
            # Simulate 40px drift on a 100px frame -> ~28% of diagonal
            return (real[0] + 40, real[1])
        return real
    se._centroid = drifting_centroid

    try:
        out_dir = d + "/output"
        result = se.run_session(
            "Vega",
            total_integration_s=10.0,
            sub_exposure_s=2.0,
            gain=120,
            recenter_threshold_pct=25.0,
            verify=False,
            output_dir=out_dir,
            _rig=r,
        )

        # The initial acquisition counts as 1 call; any recenter is an additional call
        assert result["recenters"] >= 1 or len(cat_calls) > 1, (
            f"Expected recenter to fire: recenters={result['recenters']}, cat_calls={len(cat_calls)}"
        )
    finally:
        se._centroid = original_centroid


# ------------------------------------------------------------------------------------------------ (d) cloud abort
def test_d_cloud_abort_preserves_partial_stack():
    """max_consecutive_rejects consecutive noise frames -> CLOUD_ABORT, partial stack saved."""
    d = _fresh("d1")

    sharp_ref = _make_sharp_frame(100, 100, seed=20)
    sharp2 = _make_sharp_frame(100, 100, seed=21)
    # 5 consecutive noise frames -> should trigger cloud abort
    noise_frames = [_make_noise_frame(100, 100, seed=30 + i) for i in range(6)]

    all_frames = [sharp_ref, sharp2] + noise_frames
    fb = SessionFakeBus(frames=all_frames, when=WHEN, parked=False)
    vra, vdec = 18.6156, 38.7837
    jd = ct.julian_day(ct._when(WHEN))
    jnow = ct.precess_j2000_to_date(vra, vdec, jd)
    fb.bright = (jnow[0], jnow[1], 0.02)
    fb.home_gate = True
    fb.session_id = "test:d1"
    r = cc.Rig(fb)
    r.home_confirm()

    out_dir = d + "/output"
    result = se.run_session(
        "Vega",
        total_integration_s=60.0,  # long enough to not finish naturally
        sub_exposure_s=2.0,
        gain=120,
        max_consecutive_rejects=5,
        verify=False,
        output_dir=out_dir,
        _rig=r,
    )

    assert result["abort_reason"] == "CLOUD_ABORT", f"Expected CLOUD_ABORT, got {result}"
    assert result["frames_stacked"] >= 1, "Partial stack should be preserved"
    assert result.get("stack_path") and os.path.exists(result["stack_path"]), (
        "Partial stack FITS should be saved"
    )
    assert result.get("png_path") and os.path.exists(result["png_path"]), (
        "Partial stack PNG should be saved"
    )


# ------------------------------------------------------------------------------------------------ (e) altitude floor
def test_e_preflight_altitude_abort():
    """Target below 10° at session start -> immediate ALTITUDE_FLOOR abort."""
    d = _fresh("e1")

    # Polaris at Joshua Tree (lat ~34°) is always up but let's use a target
    # that is currently below the horizon. Canopus at Joshua Tree is very low.
    # Actually, let's just monkeypatch _altaz_now to return a low altitude.
    original = se._altaz_now
    se._altaz_now = lambda target, bus: (5.0, 180.0)  # 5° < 10° floor
    try:
        r, fb = _vega_rig()
        result = se.run_session(
            "Vega",
            total_integration_s=10.0,
            sub_exposure_s=2.0,
            verify=False,
            output_dir=d + "/output",
            _rig=r,
        )
        assert result["abort_reason"] == "ALTITUDE_FLOOR", f"Expected ALTITUDE_FLOOR, got {result}"
        assert result["ok"] is False
        assert "below" in result.get("say", "").lower()
    finally:
        se._altaz_now = original


def test_e_midsession_altitude_abort():
    """Target drops below 10° mid-session -> aborts with ALTITUDE_FLOOR, partial stack saved."""
    d = _fresh("e2")

    sharp_ref = _make_sharp_frame(100, 100, seed=40)
    sharp2 = _make_sharp_frame(100, 100, seed=41)
    sharp3 = _make_sharp_frame(100, 100, seed=42)

    all_frames = [sharp_ref, sharp2, sharp3]
    fb = SessionFakeBus(frames=all_frames, when=WHEN, parked=False)
    vra, vdec = 18.6156, 38.7837
    jd = ct.julian_day(ct._when(WHEN))
    jnow = ct.precess_j2000_to_date(vra, vdec, jd)
    fb.bright = (jnow[0], jnow[1], 0.02)
    fb.home_gate = True
    fb.session_id = "test:e2"
    r = cc.Rig(fb)
    r.home_confirm()

    # Monkeypatch: first call returns 45° (pre-flight passes), subsequent calls return 5° (mid-session abort)
    call_count = [0]
    original = se._altaz_now
    def dropping_alt(target, bus):
        call_count[0] += 1
        if call_count[0] <= 1:
            return 45.0, 180.0  # pre-flight OK
        return 5.0, 180.0  # mid-session: too low
    se._altaz_now = dropping_alt

    try:
        out_dir = d + "/output"
        result = se.run_session(
            "Vega",
            total_integration_s=60.0,
            sub_exposure_s=2.0,
            verify=False,
            output_dir=out_dir,
            _rig=r,
        )
        assert result["abort_reason"] == "ALTITUDE_FLOOR", f"Expected ALTITUDE_FLOOR mid-session, got {result}"
        assert result["frames_stacked"] >= 1, "Should have at least the reference frame stacked"
    finally:
        se._altaz_now = original


# ------------------------------------------------------------------------------------------------ standalone runner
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
