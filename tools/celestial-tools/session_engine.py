"""Alt-Az drift-guarded live stacker.

run_session(): closed-loop capture -> lucky-frame gate -> drift guard -> live stack.
Stdlib + numpy (celestial_stack uses it already). Does not modify celestial_tools.
"""
import math
import os
import time
from pathlib import Path

import celestial_control as cc
import celestial_plan as cp
import celestial_tools as ct
import celestial_stack as cs
import visual_gate as vg
import rig_profiles as rp

import numpy as np

MIN_ALT = ct.MIN_ALT  # 10°
MAX_RECENTERS = 3
PLANETARY_MAX_EXPOSURE_S = 0.010


def _altaz_now(target, bus):
    """Current altitude and azimuth for *target*."""
    jd = ct.julian_day(ct._when(bus.now()))
    pos = ct._position(target, None, None, "J2000", jd)
    lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
    alt, az = ct.altaz(pos[2], pos[3], jd, lat, lon)
    return alt, az


def _field_rotation_cap(target, bus):
    """Max sub-exposure (seconds) before field rotation smears a corner pixel.
    Uses the active optical profile's sensor geometry."""
    alt, az = _altaz_now(target, bus)
    lat = ct.SITES[ct.DEFAULT_SITE][0]
    return rp.field_rotation_max_s(lat, alt, az)


def _is_planetary(target):
    name = (target or "").strip()
    return name.lower() == "moon" or name.title() in ct.PLANETS


def _pick_sub_exposure(target, bus, user_sub):
    """Choose sub-exposure, respecting field rotation, object type, and profile exposure cap."""
    cap = _field_rotation_cap(target, bus)
    capped = None
    prof = rp.active_profile()
    profile_cap = prof.get("exposure_cap_s")
    if profile_cap and profile_cap < cap:
        cap = profile_cap
    if _is_planetary(target):
        default = PLANETARY_MAX_EXPOSURE_S
    else:
        default = min(cap, 5.0)

    if user_sub is not None:
        if user_sub > cap:
            capped = cap
            sub = cap
        else:
            sub = user_sub
    else:
        sub = min(default, cap)
    return sub, cap, capped


def _read_fits_gray(path):
    """Read a FITS file and return a 2-D float32 numpy array."""
    w, h, rows, step = cc._fits_read(path, step=1)
    return np.array(rows, dtype=np.float32)


def _centroid(gray):
    """Bright-blob centroid from celestial_control._bright_blob, returned as (x, y) or None."""
    rows = [list(r) for r in gray]
    blob = cc._bright_blob(rows, 1)
    if blob is None:
        return None
    return blob["x"], blob["y"]


def _finder_centroid(R, safe, exposure_s=0.5):
    """Try a quick capture+centroid on the SV105 finder camera for drift monitoring.
    Returns (x, y) or None. Falls back cleanly if the finder is unavailable."""
    if not rp.finder_available(R.bus):
        return None
    try:
        finder_info = rp.finder_compute()
        if not finder_info:
            return None
        devs = R.bus.call("/KStars/INDI", "org.kde.kstars.INDI", "getDevices") or []
        finder_dev = None
        for dev in devs:
            if "SV105" in dev or "sv105" in dev.lower():
                finder_dev = dev
                break
        if not finder_dev:
            return None
        cap = safe(R.capture, exposure_s, None, 1)
        if cap.get("result") != "captured" or not cap.get("files"):
            return None
        gray = _read_fits_gray(cap["files"][0])
        return _centroid(gray)
    except Exception:
        return None


def _sharpness(gray):
    return cs.sharpness(gray)


def _drift_pct(ref_centroid, cur_centroid, fov_px_w, fov_px_h):
    """Centroid drift as a percentage of the camera field diagonal."""
    if ref_centroid is None or cur_centroid is None:
        return 0.0
    dx = cur_centroid[0] - ref_centroid[0]
    dy = cur_centroid[1] - ref_centroid[1]
    diag = math.hypot(fov_px_w, fov_px_h)
    return 100.0 * math.hypot(dx, dy) / diag if diag > 0 else 0.0


def _median(values):
    if not values:
        return 0.0
    s = sorted(values)
    n = len(s)
    if n % 2 == 1:
        return s[n // 2]
    return (s[n // 2 - 1] + s[n // 2]) / 2.0


def _stage1_reject(fits_path, target):
    """Quick Stage-1 clipping/occlusion check. Returns True if the frame should be rejected."""
    try:
        meta = {"name": target}
        res, _ = vg.stage1(fits_path, meta)
        return res["verdict"] in ("EMPTY", "OVEREXPOSED")
    except Exception:
        return False


def run_session(
    target: str,
    total_integration_s: float = 120.0,
    sub_exposure_s: float | None = None,
    gain: int | None = None,
    sharpness_floor_ratio: float = 0.70,
    recenter_threshold_pct: float = 25.0,
    max_consecutive_rejects: int = 5,
    verify: bool = True,
    output_dir: str | None = None,
    _rig: "cc.Rig | None" = None,
    _safe=None,
) -> dict:
    """Drift-guarded live stacking session for the alt-az rig.

    Returns a dict with ok, stack_path, png_path, frames_captured, frames_stacked,
    effective_integration_s, recenters, abort_reason, and other metadata.
    """
    R = _rig if _rig is not None else cc.Rig()
    bus = R.bus

    def _default_safe(fn, *a, **k):
        try:
            return fn(*a, **k)
        except (cc.RigError, LookupError, ValueError) as e:
            return {"result": "error", "error": str(e)}
        except Exception as e:
            return {"result": "error", "error": f"{type(e).__name__}: {e}"}

    safe = _safe if _safe is not None else _default_safe

    out_dir = Path(output_dir) if output_dir else Path(
        os.environ.get("CELESTIAL_CAPTURE_DIR", "~/Pictures/Celestial")
    ).expanduser() / "sessions"
    out_dir.mkdir(parents=True, exist_ok=True)

    result = {
        "ok": False,
        "target": target,
        "frames_captured": 0,
        "frames_stacked": 0,
        "frames_rejected": 0,
        "effective_integration_s": 0.0,
        "recenters": 0,
        "abort_reason": None,
        "stack_path": None,
        "png_path": None,
    }

    # --- Pre-flight: altitude check ---
    alt, az = _altaz_now(target, bus)
    if alt < MIN_ALT:
        result["abort_reason"] = "ALTITUDE_FLOOR"
        result["say"] = (
            f"Session aborted: {target} is at {alt:.1f}°, below the {MIN_ALT:.0f}° limit."
        )
        return result

    # --- Sub-exposure with field-rotation cap ---
    sub, fr_cap, field_rotation_cap_s = _pick_sub_exposure(target, bus, sub_exposure_s)
    result["sub_exposure_s"] = sub
    result["field_rotation_max_s"] = fr_cap
    if field_rotation_cap_s is not None:
        result["field_rotation_cap_s"] = field_rotation_cap_s

    # --- Initial acquisition ---
    acq = safe(R.center_and_track, target, solve=not _is_planetary(target))
    if not isinstance(acq, dict) or acq.get("result") not in (
        "on target", "centered", "on target, tracking", "on target (not plate-solved)"
    ):
        result["abort_reason"] = "ACQUISITION_FAILED"
        result["acquisition"] = acq
        result["say"] = f"Session aborted: could not acquire {target}."
        return result

    # --- Capture first frame to establish reference ---
    cap0 = safe(R.capture, sub, gain, 1)
    if cap0.get("result") != "captured" or not cap0.get("files"):
        result["abort_reason"] = "CAPTURE_FAILED"
        result["say"] = "Session aborted: initial capture failed."
        return result

    ref_path = cap0["files"][0]
    ref_gray = _read_fits_gray(ref_path)
    ref_centroid = _centroid(ref_gray)
    ref_sharpness = _sharpness(ref_gray)
    h_px, w_px = ref_gray.shape

    ref_fft = np.fft.rfft2(cs.lum(ref_gray) - cs.lum(ref_gray).mean())

    # Accumulator for the live stack
    master = ref_gray.astype(np.float64)
    stacked_count = 1
    effective_s = sub
    sharpness_values = [ref_sharpness]
    consecutive_rejects = 0
    recenters_done = 0
    frames_captured = 1
    frames_rejected = 0

    # --- Main capture loop ---
    while effective_s < total_integration_s:
        # Mid-session altitude check
        try:
            alt_now, _ = _altaz_now(target, bus)
            if alt_now < MIN_ALT:
                result["abort_reason"] = "ALTITUDE_FLOOR"
                result["say"] = (
                    f"Session aborted mid-capture: {target} dropped to {alt_now:.1f}°."
                )
                break
        except Exception:
            pass

        cap = safe(R.capture, sub, gain, 1)
        if cap.get("result") != "captured" or not cap.get("files"):
            continue
        frames_captured += 1
        frame_path = cap["files"][0]
        gray = _read_fits_gray(frame_path)

        # --- Sharpness gate ---
        sharp = _sharpness(gray)
        rolling_med = _median(sharpness_values)

        # Stage-1 clipping/occlusion reject
        stage1_bad = _stage1_reject(frame_path, target)

        if stage1_bad or (rolling_med > 0 and sharp < sharpness_floor_ratio * rolling_med):
            frames_rejected += 1
            consecutive_rejects += 1
            if consecutive_rejects >= max_consecutive_rejects:
                result["abort_reason"] = "CLOUD_ABORT"
                result["say"] = (
                    f"Session aborted: {max_consecutive_rejects} consecutive frames rejected "
                    f"(clouds or obstruction). Partial stack saved."
                )
                break
            continue

        consecutive_rejects = 0
        sharpness_values.append(sharp)

        # --- Drift guard ---
        cur_centroid = _centroid(gray)
        drift = _drift_pct(ref_centroid, cur_centroid, w_px, h_px)

        if drift > recenter_threshold_pct and recenters_done < MAX_RECENTERS:
            recenters_done += 1
            re_acq = safe(R.center_and_track, target, solve=not _is_planetary(target))
            if isinstance(re_acq, dict) and re_acq.get("result") in (
                "on target", "centered", "on target, tracking", "on target (not plate-solved)"
            ):
                # Re-capture a reference frame after recentering
                recap = safe(R.capture, sub, gain, 1)
                if recap.get("result") == "captured" and recap.get("files"):
                    ref_gray = _read_fits_gray(recap["files"][0])
                    ref_centroid = _centroid(ref_gray)
                    ref_fft = np.fft.rfft2(cs.lum(ref_gray) - cs.lum(ref_gray).mean())
            continue

        # --- Align and stack ---
        lum_gray = cs.lum(gray)
        dy, dx = cs.phase_shift(ref_fft, lum_gray)
        aligned = np.roll(gray, (dy, dx), axis=(0, 1))
        master += aligned.astype(np.float64)
        stacked_count += 1
        effective_s += sub

    # --- Write outputs ---
    result["frames_captured"] = frames_captured
    result["frames_stacked"] = stacked_count
    result["frames_rejected"] = frames_rejected
    result["effective_integration_s"] = round(effective_s, 2)
    result["recenters"] = recenters_done

    if stacked_count > 0:
        avg = master / stacked_count
        lo = np.percentile(avg, 0.1)
        hi = np.percentile(avg, 99.95)
        norm = (avg - lo) / max(hi - lo, 1e-9)

        ts = int(time.time())
        stem = f"{target.replace(' ', '_')}_{ts}"

        fits_path = out_dir / f"{stem}_stack.fits"
        _write_simple_fits(fits_path, avg)
        result["stack_path"] = str(fits_path)

        png_path = out_dir / f"{stem}_stack.png"
        cs.write_png16(str(png_path), norm)
        result["png_path"] = str(png_path)
        result["ok"] = result.get("abort_reason") is None

    if not result.get("say"):
        if result["ok"]:
            result["say"] = (
                f"Session complete: stacked {stacked_count} of {frames_captured} frames "
                f"({effective_s:.1f}s effective integration) for {target}."
            )
        else:
            result["say"] = (
                f"Session ended: {result.get('abort_reason', 'unknown')}. "
                f"Partial stack of {stacked_count} frames saved."
            )
    return result


def _write_simple_fits(path, data):
    """Write a minimal 2-D 32-bit float FITS file."""
    import struct as _struct
    arr = data.astype(np.float32)
    h, w = arr.shape[:2]
    if arr.ndim == 3:
        arr = arr.mean(axis=2)
    cards = [
        f"{'SIMPLE':<8}= {'T':>20}",
        f"{'BITPIX':<8}= {-32:>20}",
        f"{'NAXIS':<8}= {2:>20}",
        f"{'NAXIS1':<8}= {w:>20}",
        f"{'NAXIS2':<8}= {h:>20}",
        "END",
    ]
    hdr = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
    raw = arr.astype(">f4").tobytes()
    pad = b"\0" * (-len(raw) % 2880)
    Path(path).write_bytes(hdr + raw + pad)
