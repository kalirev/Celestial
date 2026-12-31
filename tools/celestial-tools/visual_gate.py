"""Closed-loop visual confirm & recovery for acquisitions. Stdlib only.

verify_frame(fits_path, target_meta, vlm_url) -> dict
  Stage 1 (always, deterministic): SNR, saturation ratio and a sharpness score measured from the FITS with the
          existing helpers (celestial_debug.frame_analyse, celestial_control._fits_read/_bright_blob/_sharpness).
  Stage 2 (optional): the frame is stretched to an 8-bit PNG, base64-encoded and POSTed with target_meta and the
          Stage-1 numbers to a vision-language model. Its reply must be strict JSON matching VLM_KEYS. If the VLM is
          unreachable, slower than VLM_TIMEOUT_S, or replies with anything else, the Stage-1 verdict is returned
          with fallback_mode=True. Never raises for VLM problems.

Measured faults beat the VLM: a VLM may add a fault Stage 1 missed (e.g. the wrong object in the field), but it can
never clear one Stage 1 measured (saturation, an empty frame, soft stars).

acquire_confirm(R, safe, target, ...) is the recovery loop that build_server's center_and_track runs after the
goto: take a frame, verify it, then apply_settings with a shorter exposure on OVEREXPOSED or autofocus on DEFOCUSED,
at most MAX_RECOVERIES times. It never moves the mount.
"""
import base64
import json
import math
import os
import struct
import threading
import urllib.error
import urllib.request
import zlib

import celestial_control as cc
import celestial_debug as cd
import celestial_tools as ct

DEFAULT_VLM_URL = "http://127.0.0.1:8080/v1/chat/completions"   # llama-server from model/scripts/serve.fish --port 8080
VLM_TIMEOUT_S = 8.0
MAX_RECOVERIES = 2
MIN_VLM_CONFIDENCE = 0.6

VERDICTS = ("ON_TARGET", "OVEREXPOSED", "UNDEREXPOSED", "DEFOCUSED", "TRAILED", "OFF_TARGET", "EMPTY")
ACTIONS = ("none", "reduce_exposure", "increase_exposure", "autofocus", "shorten_subs", "recenter", "check_optics")
VLM_KEYS = ("verdict", "confidence", "target_visible", "recommended_action", "suggested_exposure_ms",
            "suggested_gain", "reasoning")
ACTION_FOR = {"ON_TARGET": "none", "OVEREXPOSED": "reduce_exposure", "UNDEREXPOSED": "increase_exposure",
              "DEFOCUSED": "autofocus", "TRAILED": "shorten_subs", "OFF_TARGET": "recenter", "EMPTY": "check_optics"}

# Stage-1 thresholds. SAT_MAX: fraction of pixels at >= 98% of full scale (frame_analyse's clipped_pct / 100).
SAT_MAX = {"moon": 0.0005, "planet": 0.0005, "star": 0.005, "deep_sky": 0.005}
SNR_MIN = 6.0
# Moon/planet focus: the normalised sharpness (see _edge_sharpness) depends on disc size and surface detail, so
# there is no absolute "sharp" value. A frame is DEFOCUSED when it scores below DEFOCUS_RATIO x a reference reading
# of the same target and setup (target_meta["sharpness_ref"]; acquire_confirm keeps the best confirmed one).
# Without a reference, only frame_analyse's absolute tests (planet disc too big, star FWHM) and the VLM can say so.
DEFOCUS_RATIO = 0.6
PNG_MAX_W = 640


# ------------------------------------------------------------------------------------------------ helpers
def _kind(meta):
    k = str(meta.get("kind") or "").lower()
    if k in SAT_MAX:
        return k
    name = str(meta.get("name") or "").strip()
    if name.lower() == "moon":
        return "moon"
    if name.title() in ct.PLANETS:
        return "planet"
    return "deep_sky"


def _scale(meta, width_px):
    """arcsec/px from target_meta: scale_arcsec_px, else expected FOV (arcmin, [w, h] or w) over the frame width"""
    if meta.get("scale_arcsec_px"):
        return float(meta["scale_arcsec_px"])
    fov = meta.get("expected_fov_arcmin") or meta.get("fov_arcmin")
    if isinstance(fov, (list, tuple)) and fov:
        fov = fov[0]
    try:
        return float(fov) * 60.0 / width_px if fov and width_px else 1.2
    except (TypeError, ValueError):
        return 1.2


def _step_for(width):
    return max(1, int(math.ceil(width / PNG_MAX_W)))


def _robust_stats(rows, bright=False):
    """-> (sky level, 99.9th percentile, sky noise sigma, max). Star fields: median + MAD. Moon/planet: the disc can
    fill more than half the frame (the Moon is 33' in a 38'x21' field), so the sky is the 1st percentile and its
    noise comes from the darkest quarter of the pixels."""
    flat = sorted(v for r in rows for v in r)
    n = len(flat)
    if not n:
        return 0.0, 0.0, 1.0, 0.0
    p999, top = flat[min(n - 1, int(n * 0.999))], flat[-1]
    if bright:
        bg, ref = flat[n // 100], flat[: max(10, n // 4)]
    else:
        bg, ref = flat[n // 2], flat[::5]
    med = ref[len(ref) // 2]
    mad = sorted(abs(x - med) for x in ref)
    sigma = max(1.0, 1.4826 * mad[len(mad) // 2]) if mad else 1.0
    return bg, p999, sigma, top


def _edge_sharpness(rows, bg, p999):
    """cc._sharpness (mean squared gradient of the brighter half) divided by the squared contrast: independent of
    exposure and gain, so frames of one target can be compared and a defocused disc scores low."""
    c = p999 - bg
    return cc._sharpness(rows) / (c * c) if c > 0 else 0.0


# ------------------------------------------------------------------------------------------------ stage 1
def stage1(fits_path, target_meta):
    meta = dict(target_meta or {})
    kind = _kind(meta)
    w, h, _, _ = cd.fits_read_full(fits_path)
    scale = _scale(meta, w)
    fa = cd.frame_analyse(fits_path, scale, kind, meta.get("expected_disc_px"))
    rows, step = cc._fits_read(fits_path, step=_step_for(w))[2:]
    bright = kind in ("moon", "planet")
    bg, p999, sigma, _ = _robust_stats(rows, bright)
    blob = cc._bright_blob(rows, step)
    fills, fill_why = cc._real_target(rows, cc._fits_full(fits_path)) if bright and blob is None else (False, "")
    snr = (p999 - bg) / sigma
    sat = fa.get("clipped_pct", 0.0) / 100.0
    sharp = _edge_sharpness(rows, bg, p999)
    m = {"kind": kind, "snr": round(snr, 1), "saturation_ratio": round(sat, 5), "peak_pct": fa.get("peak_pct"),
         "background_pct": fa.get("background_pct"), "sharpness": round(sharp, 4), "exposure_s": fa.get("exposure_s"),
         "gain": fa.get("gain"), "blob": ({"x": round(blob["x"], 1), "y": round(blob["y"], 1),
                                           "fill_pct": round(100 * blob["fill"], 2)} if blob else None),
         "stars_found": fa.get("stars_found"), "fwhm_arcsec": fa.get("fwhm_arcsec"), "elongation": fa.get("elongation"),
         "frame_analyse_verdict": fa.get("verdict"), "problems": [p["what"] for p in fa.get("problems", [])],
         "advice": fa.get("advice", []), "width": w, "height": h}
    if fills:
        m["fills_frame"] = fill_why
    e0 = fa.get("exposure_s") or meta.get("exposure_s")
    ref = meta.get("sharpness_ref")
    soft = bool(bright and ref and sharp < DEFOCUS_RATIO * float(ref))
    fixes = " ".join(p.get("fix", "") for p in fa.get("problems", [])).lower()
    whats = " ".join(m["problems"]).lower()
    sugg_ms = None
    if sat > SAT_MAX[kind]:          # first: a clipped frame has signal, but its SNR/sharpness numbers are meaningless
        verdict = "OVEREXPOSED"
        why = f"{100 * sat:.3f}% of pixels clipped (limit {100 * SAT_MAX[kind]:.3f}%), peak {fa.get('peak_pct')}%"
        ne = fa.get("advised_exposure_s") or (e0 * (0.5 if sat > 0.01 else 0.75) if e0 else None)
        sugg_ms = round(min(ne, e0) * 1000, 3) if (ne and e0) else (round(ne * 1000, 3) if ne else None)
    elif snr < SNR_MIN or (not bright and fa.get("verdict") == "empty"):
        verdict, why = "EMPTY", f"no signal: SNR {snr:.1f} (need >= {SNR_MIN:g}); cap, dew, clouds or nothing in the field"
    elif bright and blob is None and not fills:
        verdict, why = "OFF_TARGET", f"no compact bright disc in the frame (SNR {snr:.1f}); the {kind} is not in the field"
    elif soft or "out of focus" in fixes or "round but wide" in whats:
        verdict = "DEFOCUSED"
        why = (f"sharpness {sharp:.4f} is {100 * sharp / float(ref):.0f}% of the in-focus reference {float(ref):.4f}" if soft
               else "; ".join(m["problems"]) or "frame_analyse: out of focus") + "; focus is off"
    elif (bright and (fa.get("peak_pct") or 0) < 35) or (not bright and (fa.get("background_pct") or 0) < 3
                                                          and (fa.get("stars_found") or 0) < 15):
        verdict = "UNDEREXPOSED"
        why = f"peak {fa.get('peak_pct')}%, background {fa.get('background_pct')}%"
        ne = fa.get("advised_exposure_s") or (e0 * 2 if e0 else None)
        sugg_ms = round(ne * 1000, 3) if ne else None
    elif (fa.get("elongation") or 1.0) > 1.35:
        verdict, why = "TRAILED", f"stars elongated {fa.get('elongation')}:1; shorten subs (alt-az field rotation)"
        sugg_ms = round(e0 * 500, 3) if e0 else None
    else:
        verdict = "ON_TARGET"
        why = (f"disc found, peak {fa.get('peak_pct')}%, sharpness {sharp:.4f}, SNR {snr:.0f}" if bright else
               f"{fa.get('stars_found')} stars, FWHM {fa.get('fwhm_arcsec')}\", SNR {snr:.0f}")
    visible = (blob is not None or fills) if bright else bool(fa.get("stars_found"))
    hard = verdict in ("EMPTY", "OVEREXPOSED", "OFF_TARGET")
    res = {"verdict": verdict, "confidence": 0.9 if hard else 0.75, "target_visible": visible,
           "recommended_action": ACTION_FOR[verdict], "suggested_exposure_ms": sugg_ms, "suggested_gain": None,
           "reasoning": "Stage 1 (measured): " + why + "."}
    return res, m


# ------------------------------------------------------------------------------------------------ PNG
def frame_png_b64(fits_path, max_w=PNG_MAX_W):
    """FITS -> stretched 8-bit greyscale PNG (base64). Downsampled with _fits_read; background-to-peak asinh stretch."""
    w = cd.fits_read_full(fits_path)[0]
    rows = cc._fits_read(fits_path, step=max(1, int(math.ceil(w / max_w))))[2]
    bg, p999, sigma, top = _robust_stats(rows, bright=True)
    lo, hi = bg - sigma, max(top, p999, bg + 1.0)
    k = 10.0
    norm = math.asinh(k)
    raw = bytearray()
    for r in rows:
        raw.append(0)                                   # PNG filter type 0 per scanline
        for v in r:
            t = min(1.0, max(0.0, (v - lo) / (hi - lo)))
            raw.append(int(255 * math.asinh(k * t) / norm + 0.5))
    pw, ph = len(rows[0]) if rows else 0, len(rows)

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png = (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", pw, ph, 8, 0, 0, 0, 0))
           + chunk(b"IDAT", zlib.compress(bytes(raw), 6)) + chunk(b"IEND", b""))
    return base64.b64encode(png).decode("ascii"), (pw, ph)


# ------------------------------------------------------------------------------------------------ stage 2
class VLMError(Exception):
    pass


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def validate_vlm(obj):
    """Strict schema: exactly VLM_KEYS, right types, enums and ranges. Raises VLMError; returns obj."""
    if not isinstance(obj, dict):
        raise VLMError(f"reply is {type(obj).__name__}, not a JSON object")
    keys = set(obj)
    if keys != set(VLM_KEYS):
        miss, extra = set(VLM_KEYS) - keys, keys - set(VLM_KEYS)
        raise VLMError("schema keys wrong" + (f"; missing {sorted(miss)}" if miss else "")
                       + (f"; unexpected {sorted(extra)}" if extra else ""))
    if obj["verdict"] not in VERDICTS:
        raise VLMError(f"verdict {obj['verdict']!r} not in {VERDICTS}")
    if not _num(obj["confidence"]) or not 0.0 <= obj["confidence"] <= 1.0:
        raise VLMError("confidence must be a number 0-1")
    if not isinstance(obj["target_visible"], bool):
        raise VLMError("target_visible must be true/false")
    if obj["recommended_action"] not in ACTIONS:
        raise VLMError(f"recommended_action {obj['recommended_action']!r} not in {ACTIONS}")
    e = obj["suggested_exposure_ms"]
    if e is not None and (not _num(e) or not 0 < e <= 3_600_000):
        raise VLMError("suggested_exposure_ms must be null or a number in (0, 3600000]")
    g = obj["suggested_gain"]
    if g is not None and (not _num(g) or g < 0):
        raise VLMError("suggested_gain must be null or a number >= 0")
    if not isinstance(obj["reasoning"], str) or not obj["reasoning"].strip():
        raise VLMError("reasoning must be a non-empty string")
    return obj


_PROMPT = ("You check one telescope frame. Reply with ONLY a JSON object with exactly these keys: verdict (one of "
           + ", ".join(VERDICTS) + "), confidence (0-1), target_visible (bool), recommended_action (one of "
           + ", ".join(ACTIONS) + "), suggested_exposure_ms (number or null), suggested_gain (number or null), "
           "reasoning (short string). stage1 holds measured numbers; do not contradict them.")


def _request(vlm_url, b64, meta, s1):
    chat = vlm_url.rstrip("/").endswith("/chat/completions")
    if chat:     # OpenAI-compatible server (llama.cpp / llama-server): image as a data URI
        body = {"messages": [{"role": "user", "content": [
            {"type": "text", "text": _PROMPT + "\ntarget: " + json.dumps(meta) + "\nstage1: " + json.dumps(s1)},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64}}]}],
            "temperature": 0, "response_format": {"type": "json_object"}}
    else:
        body = {"instructions": _PROMPT, "image_png_base64": b64, "target": meta, "stage1": s1,
                "response_keys": list(VLM_KEYS)}
    return chat, urllib.request.Request(vlm_url, data=json.dumps(body).encode(), method="POST",
                                        headers={"Content-Type": "application/json"})


def _call_vlm(vlm_url, b64, meta, s1, timeout=None):
    """POST and parse; the whole call (connect + read) is capped at `timeout` s by a watchdog thread."""
    timeout = VLM_TIMEOUT_S if timeout is None else timeout
    chat, req = _request(vlm_url, b64, meta, s1)
    box = {}

    def run():
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                box["body"] = resp.read(1 << 20)
        except Exception as e:   # noqa: BLE001  any transport error is a fallback reason, never a crash
            box["err"] = e
    th = threading.Thread(target=run, daemon=True)
    th.start()
    th.join(timeout)
    if th.is_alive():
        raise VLMError(f"timeout: no reply within {timeout:g} s")
    if "err" in box:
        e = box["err"]
        if isinstance(e, TimeoutError) or "timed out" in str(e):
            raise VLMError(f"timeout: no reply within {timeout:g} s")
        raise VLMError(f"unreachable: {type(e).__name__}: {getattr(e, 'reason', e)}")
    try:
        obj = json.loads(box["body"].decode("utf-8"))
        if chat:
            obj = json.loads(obj["choices"][0]["message"]["content"])
    except (ValueError, KeyError, IndexError, TypeError, UnicodeDecodeError) as e:
        raise VLMError(f"malformed JSON: {type(e).__name__}: {e}") from None
    return validate_vlm(obj)


def _combine(s1, vlm, e0_s):
    """Final verdict: Stage-1 faults stand; a confident VLM may only add a fault to a Stage-1 ON_TARGET."""
    out = dict(s1)
    if s1["verdict"] != "ON_TARGET" or vlm["confidence"] < MIN_VLM_CONFIDENCE or vlm["verdict"] == "ON_TARGET":
        out["reasoning"] = s1["reasoning"] + f" VLM: {vlm['verdict']} ({vlm['confidence']:.2f}): {vlm['reasoning']}"
        out["target_visible"] = s1["target_visible"]
        out["confidence"] = round(max(s1["confidence"], vlm["confidence"]) if vlm["verdict"] == s1["verdict"]
                                  else min(s1["confidence"], 1 - vlm["confidence"] / 2), 2)
        return out
    out.update(verdict=vlm["verdict"], confidence=round(vlm["confidence"], 2), target_visible=vlm["target_visible"],
               recommended_action=vlm["recommended_action"], suggested_gain=vlm["suggested_gain"],
               reasoning=f"VLM ({vlm['confidence']:.2f}): {vlm['reasoning']} " + s1["reasoning"])
    e = vlm["suggested_exposure_ms"]
    if e is not None and e0_s:          # keep any VLM exposure within 0.1x-10x of what was used
        e = min(max(e, e0_s * 100), e0_s * 10000)
    out["suggested_exposure_ms"] = round(e, 3) if e is not None else None
    return out


def verify_frame(fits_path: str, target_meta: dict, vlm_url: str = DEFAULT_VLM_URL) -> dict:
    """Confirm a frame shows the target, well exposed and in focus. See the module docstring."""
    meta = dict(target_meta or {})
    try:
        s1, m = stage1(fits_path, meta)
    except (OSError, ValueError, KeyError, IndexError, cc.RigError) as e:
        return {"result": "error", "error": f"cannot read {fits_path}: {e}", "file": str(fits_path)}
    out = dict(s1, result="verified", file=str(fits_path), stage1=m, vlm=None, fallback_mode=True, fallback_reason=None)
    if not vlm_url:
        out["fallback_reason"] = "no vlm_url"
        return _frame_say(out)
    try:
        b64, size = frame_png_b64(fits_path)
        vlm = _call_vlm(vlm_url, b64, meta, {k: m[k] for k in ("kind", "snr", "saturation_ratio", "peak_pct",
                                                               "background_pct", "sharpness", "blob")})
    except VLMError as e:
        out["fallback_reason"] = str(e)
        return _frame_say(out)
    except Exception as e:   # noqa: BLE001  stage 2 is optional: never let it break acquisition
        out["fallback_reason"] = f"stage 2 failed: {type(e).__name__}: {e}"
        return _frame_say(out)
    out.update(_combine(s1, vlm, m.get("exposure_s")))
    out.update(vlm=vlm, fallback_mode=False, png_size=list(size))
    return _frame_say(out)


def _frame_say(out):
    e = out.get("suggested_exposure_ms")
    nxt = {"none": "", "reduce_exposure": "shorten the exposure", "increase_exposure": "lengthen the exposure",
           "autofocus": "focus", "shorten_subs": "shorten the subs", "recenter": "re-center the target",
           "check_optics": "check the cap, dew and that the target is in the field"}[out["recommended_action"]]
    out["say"] = (f"Frame check: {out['verdict']}. {out['reasoning']}"
                  + (f" Next: {nxt}" + (f" (to {e:g} ms)" if e and ("exposure" in nxt or "subs" in nxt) else "") + "." if nxt else "")
                  + (" Measured only: the vision model was not used." if out["fallback_mode"] else ""))
    return out


# ------------------------------------------------------------------------------------------------ recovery loop
def target_meta_for(R, target, acq=None):
    """name, expected FOV, altitude and Moon separation for `target`, from the plan/rules tools (measured)."""
    meta = {"name": target}
    try:
        p = cc.cp.target_plan(target, when=R.bus.now())
        meta["kind"] = p.get("class")
        barlow = "barlow" in str(p.get("setup") or "").lower()
        # rig card (AGENTS.md): SV305C native ~38'x21' at 1.2"/px; with the 3x Barlow ~13'x7' at 0.4"/px
        meta["expected_fov_arcmin"] = [13.0, 7.0] if barlow else [38.0, 21.0]
        mo = p.get("moon") or {}
        meta["moon_separation_deg"] = mo.get("sep_deg")
        meta["moon_illuminated_pct"] = mo.get("illum_pct")
    except Exception:   # noqa: BLE001
        pass
    try:
        meta["altitude_deg"] = ct.check_target_impl(target, when=R.bus.now()).get("altitude_deg")
    except Exception:   # noqa: BLE001
        pass
    m = (acq or {}).get("mount") or {}
    if meta.get("altitude_deg") is None and m.get("alt_deg") is not None:
        meta["altitude_deg"] = m["alt_deg"]
    return {k: v for k, v in meta.items() if v is not None}


def _plan_exposure(R, target, kind):
    try:
        s = cc.cp.target_plan(target, when=R.bus.now()).get("settings") or {}
    except Exception:   # noqa: BLE001
        s = {}
    if s.get("exposure_ms"):
        return cc.capl._mid(s["exposure_ms"]) / 1000.0
    if s.get("exposure_s"):
        return cc.capl._mid(s["exposure_s"])
    return 0.005 if kind in ("moon", "planet") else 2.0


def _plan_with_exposure(R, target, exposure_s):
    p = cc.cp.target_plan(target, when=R.bus.now())
    s = dict(p.get("settings") or {})
    if "exposure_ms" in s:
        s["exposure_ms"] = round(exposure_s * 1000, 4)
    else:
        s["exposure_s"] = round(exposure_s, 4)
    return dict(p, settings=s)


def acquire_confirm(R, safe, target, vlm_url=None, max_recoveries=None, gain=None):
    """frame -> verify -> fix (exposure via apply_settings, or autofocus) -> frame ..., at most max_recoveries
    (default MAX_RECOVERIES) fixes. Every rig call goes through safe() (busy-job guard, errors as results). Never slews."""
    max_recoveries = MAX_RECOVERIES if max_recoveries is None else int(max_recoveries)
    vlm_url = vlm_url if vlm_url is not None else os.environ.get("CELESTIAL_VLM_URL", DEFAULT_VLM_URL)
    if not R.devices().get("camera"):
        return {"result": "skipped", "reason": "no camera in the Ekos profile", "say": ""}
    meta = target_meta_for(R, target)
    exp = _plan_exposure(R, target, meta.get("kind") or _kind(meta))
    key = f"{str(target).strip().lower()}|{meta.get('expected_fov_arcmin')}"      # same target, same optics
    refs = cc._state_load().get("visual_sharpness") or {}
    if refs.get(key):
        meta["sharpness_ref"] = refs[key]
    attempts, actions = [], []
    out = {"result": "unconfirmed", "attempts": attempts, "recoveries": actions, "max_recoveries": max_recoveries}
    while True:
        c = safe(R.capture, exp, gain, 1)
        if c.get("result") != "captured":
            out.update(result=c.get("result") or "capture failed", capture=c)
            break
        f = (c.get("files") or [""])[0]
        if not f.endswith((".fits", ".fit")):
            out.update(result="capture failed", capture=c)
            break
        v = verify_frame(f, dict(meta, exposure_s=exp), vlm_url)
        attempts.append({k: v.get(k) for k in ("file", "verdict", "confidence", "recommended_action",
                                                "suggested_exposure_ms", "fallback_mode", "fallback_reason", "reasoning")}
                        | {"exposure_s": exp, "gain": gain})
        out["last"] = v
        if v.get("verdict") == "ON_TARGET":
            out["result"] = "confirmed"
            sh = (v.get("stage1") or {}).get("sharpness")
            if sh and sh > refs.get(key, 0):          # best confirmed reading becomes the focus reference
                refs[key] = sh
                cc._state_save(visual_sharpness=refs)
            break
        if v.get("verdict") not in ("OVEREXPOSED", "DEFOCUSED"):
            out["result"] = "unconfirmed"
            break
        if len(actions) >= max_recoveries:
            out.update(result="circuit_breaker", reason=f"still {v['verdict']} after {len(actions)} recovery tries")
            break
        if v["verdict"] == "OVEREXPOSED":
            ne = (v.get("suggested_exposure_ms") or exp * 500) / 1000.0
            ne = max(ne, exp * 0.1)
            a = safe(R.apply_settings, target, None, _plan_with_exposure(R, target, ne), True)
            actions.append({"action": "apply_settings", "exposure_s": round(ne, 6), "result": a.get("result")})
            if a.get("result") not in ("applied", "partly applied"):
                out.update(result="recovery failed", recovery=a)
                break
            exp = ne
            if v.get("suggested_gain") is not None:
                gain = v["suggested_gain"]
        else:
            a = safe(R.autofocus)
            actions.append({"action": "autofocus", "result": a.get("result"), "manual": bool(a.get("manual_focuser"))})
            if a.get("manual_focuser"):
                out.update(result="needs manual focus", recovery=a)
                break
            if a.get("result") != "complete":
                out.update(result="recovery failed", recovery=a)
                break
    out["say"] = _say(out, target)
    return out


def _say(out, target):
    n, a = len(out["attempts"]), out["recoveries"]
    fixes = ", ".join(f"exposure -> {x['exposure_s']:g} s" if x["action"] == "apply_settings" else "autofocus" for x in a)
    last = out.get("last") or {}
    r = out["result"]
    if r == "confirmed":
        return (f"Frame check: {target} confirmed in the camera ({last.get('reasoning', '').split(': ', 1)[-1].split(' VLM')[0].rstrip('.')})"
                + (f" after {fixes}" if fixes else "") + ".")
    if r == "circuit_breaker":
        return f"Frame check: still {last.get('verdict')} after {len(a)} fixes ({fixes}); stopped retrying. {last.get('reasoning', '')}"
    if r == "needs manual focus":
        return "Frame check: the frame is out of focus and the focuser is manual: say help me focus and turn the knob."
    if r == "recovery failed":
        return f"Frame check: {last.get('verdict')}, and the fix did not run: {(out.get('recovery') or {}).get('say') or (out.get('recovery') or {}).get('result')}."
    if "capture" in out:
        return f"Frame check could not take a frame: {(out['capture'] or {}).get('say') or out['capture'].get('result')}."
    return f"Frame check: {last.get('verdict')} after {n} frame(s): {last.get('reasoning', '')}"
