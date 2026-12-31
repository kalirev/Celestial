"""Celestial: turn a target plan into real device settings, and prove they stuck.

plan (target_plan: site, date, altitude, Moon phase, optics) -> settings -> INDI (camera, mount, focuser)
-> read back every value -> report only what the devices actually hold.

Device names are DISCOVERED, not assumed: the indiserver (localhost:7624) is asked for every property
definition (names, labels, element names, min/max/step), so the same code drives an SVBONY, ZWO, QHY,
Touptek or simulator camera. A setting the driver doesn't have is reported as "not supported", never
silently skipped. (Lesson from the SV305C: its stream exposure is STREAMING_EXPOSURE, not STREAM_EXPOSURE,
and KStars ignores writes to properties that don't exist.)
"""
import math
import os
import re
import socket
import time
import xml.etree.ElementTree as ET
from xml.sax.saxutils import quoteattr

INDI_HOST = os.environ.get("CELESTIAL_INDI_HOST", "127.0.0.1")
INDI_PORT = int(os.environ.get("CELESTIAL_INDI_PORT", "7624"))
_DEF = re.compile(r"<def(Number|Switch|Text|Light|BLOB)Vector\b.*?</def\1Vector>", re.S)


def indi_defs(device, host=INDI_HOST, port=INDI_PORT, timeout=3.0):
    """-> {prop: {"type", "label", "rule", "perm", "elements": {name: {"label", "value", "min", "max", "step"}}}}"""
    s = socket.create_connection((host, port), timeout=2.0)
    try:
        s.sendall(f"<getProperties version=\"1.7\" device={quoteattr(device)}/>".encode())
        s.settimeout(0.5)
        buf, t0 = b"", time.monotonic()
        while time.monotonic() - t0 < timeout:
            try:
                chunk = s.recv(65536)
            except socket.timeout:
                if buf:
                    break
                continue
            if not chunk:
                break
            buf += chunk
    finally:
        s.close()
    out = {}
    for m in _DEF.finditer(buf.decode("utf-8", "replace")):
        kind = m.group(1)
        try:
            v = ET.fromstring(m.group(0))
        except ET.ParseError:
            continue
        if kind == "BLOB":
            continue
        els = {}
        for e in v:
            d = {"label": e.get("label") or e.get("name"), "value": (e.text or "").strip()}
            if kind == "Number":
                for k in ("min", "max", "step"):
                    try:
                        d[k] = float(e.get(k))
                    except (TypeError, ValueError):
                        d[k] = None
                try:
                    d["value"] = float(d["value"])
                except ValueError:
                    pass
            els[e.get("name")] = d
        out[v.get("name")] = {"type": kind, "label": v.get("label"), "rule": v.get("rule"), "perm": v.get("perm"),
                              "elements": els}
    return out


_PROBE = {
    "CCD_CAPTURE_FORMAT": ("Switch", ["SVB_IMG_RAW8", "SVB_IMG_RAW16", "ASI_IMG_RAW8", "ASI_IMG_RAW16", "INDI_RAW8",
                                      "INDI_RAW16", "FORMAT_RAW8", "FORMAT_RAW16", "RAW8", "RAW16"]),
    "STREAMING_EXPOSURE": ("Number", ["STREAMING_EXPOSURE_VALUE"]),
    "STREAM_EXPOSURE": ("Number", ["STREAM_EXPOSURE_VALUE"]),
    "CCD_GAIN": ("Number", ["GAIN"]),
    "CCD_OFFSET": ("Number", ["OFFSET"]),
    "CCD_CONTROLS": ("Number", ["Gain", "GAIN", "Offset", "OFFSET"]),
    "CCD_FRAME": ("Number", ["X", "Y", "WIDTH", "HEIGHT"]),
    "CCD_STREAM_FRAME": ("Number", ["X", "Y", "WIDTH", "HEIGHT"]),
    "CCD_BINNING": ("Number", ["HOR_BIN", "VER_BIN"]),
    "CCD_INFO": ("Number", ["CCD_MAX_X", "CCD_MAX_Y"]),
    "SCOPE_INFO": ("Number", ["FOCAL_LENGTH"]),
    "TELESCOPE_TRACK_MODE": ("Switch", ["TRACK_SIDEREAL", "TRACK_LUNAR", "TRACK_SOLAR"]),
}


def dbus_defs(bus, P, I, dev):
    """Fallback when the indiserver socket can't be reached: property names from KStars' D-Bus, elements found by
    probing known names (no min/max, so gain is not mapped)."""
    names = {str(x).split(".", 1)[-1] for x in (bus.call(P, I, "getProperties", "s", dev) or [])}
    out = {}
    for prop, (kind, els) in _PROBE.items():
        if prop not in names:
            continue
        found = {}
        for e in els:
            try:
                v = bus.call(P, I, "getNumber" if kind == "Number" else "getSwitch", "sss", dev, prop, e)
            except Exception:   # noqa: BLE001
                continue
            if v is None or v == "" or (isinstance(v, float) and math.isnan(v)):
                continue
            found[e] = {"label": e, "value": v, "min": None, "max": None, "step": None}
        if found:
            out[prop] = {"type": kind, "label": prop, "rule": None, "perm": "rw", "elements": found, "probed": True}
    return out


# ----------------------------------------------------------------------------------------- resolution
def _num(defs, props, pred):
    """first (prop, element, meta) where prop in props (in order) and pred(element name+label) is true"""
    for p in props:
        d = defs.get(p)
        if d and d["type"] == "Number":
            for n, e in d["elements"].items():
                if pred(f"{n} {e['label']}".upper()):
                    return p, n, e
    return None


def resolve_camera(defs):
    """map generic camera settings -> this driver's (property, element) names"""
    caps = {}
    for p in ("CCD_CAPTURE_FORMAT", "CCD_VIDEO_FORMAT"):
        d = defs.get(p)
        if d and d["type"] == "Switch":
            def pick(*keys, d=d):
                for n, e in d["elements"].items():
                    s = f"{n} {e['label']}".upper().replace(" ", "")
                    if any(k in s for k in keys):
                        return n
                return None
            caps["format"] = {"prop": p, "8": pick("RAW8"), "16": pick("RAW16", "RAW12", "RAW14")}
            break
    caps["gain"] = _num(defs, ("CCD_GAIN", "CCD_CONTROLS"), lambda s: "GAIN" in s)
    caps["offset"] = _num(defs, ("CCD_OFFSET", "CCD_CONTROLS"), lambda s: "OFFSET" in s or "BLACK" in s)
    caps["stream_exposure"] = _num(defs, ("STREAMING_EXPOSURE", "STREAM_EXPOSURE"), lambda s: "EXPOSURE" in s and "DIVISOR" not in s)
    caps["stream_frame"] = "CCD_STREAM_FRAME" if "CCD_STREAM_FRAME" in defs else None
    caps["frame"] = "CCD_FRAME" if "CCD_FRAME" in defs else None
    caps["binning"] = "CCD_BINNING" if "CCD_BINNING" in defs else None
    caps["focal"] = (_num(defs, ("SCOPE_INFO",), lambda s: "FOCAL" in s)
                     or _num(defs, ("TELESCOPE_INFO",), lambda s: "FOCAL" in s and "GUIDER" not in s))
    caps["max_xy"] = None
    if "CCD_INFO" in defs:
        e = defs["CCD_INFO"]["elements"]
        try:
            caps["max_xy"] = (int(float(e["CCD_MAX_X"]["value"])), int(float(e["CCD_MAX_Y"]["value"])))
        except (KeyError, ValueError, TypeError):
            pass
    if not caps["max_xy"] and caps["frame"]:
        e = defs["CCD_FRAME"]["elements"]
        try:
            caps["max_xy"] = (int(e["WIDTH"]["max"]), int(e["HEIGHT"]["max"]))
        except (KeyError, TypeError, ValueError):
            pass
    return caps


# ------------------------------------------------------------------------------------- plan -> settings
_GAIN_WORDS = (("low-mid", 0.30), ("mid-high", 0.55), ("high", 0.70), ("mid", 0.45), ("low", 0.15))


def gain_fraction(words):
    w = str(words or "").lower()
    for k, f in _GAIN_WORDS:
        if k in w:
            return f
    return 0.45


def _mid(x):
    """range [a, b] -> geometric middle (exposures are multiplicative); number -> itself"""
    if isinstance(x, (list, tuple)) and len(x) == 2 and x[0] and x[1]:
        return math.sqrt(float(x[0]) * float(x[1]))
    if isinstance(x, (list, tuple)) and x:
        return float(x[0])
    return float(x) if x not in (None, "") else None


def desired(plan, native_focal_mm=500.0, barlow_factor=3.0):
    """plan dict from target_plan -> concrete wanted settings (units: s, fraction, px)"""
    s = plan.get("settings") or {}
    setup = str(plan.get("setup") or "")
    video = "video" in str(s.get("mode", "")).lower()
    want = {"target": plan.get("target"), "class": plan.get("class"), "video": video, "setup": setup,
            "barlow": "barlow" in setup.lower() or "in" in str(s.get("barlow", "")).lower()}
    want["bits"] = 8 if video else 16
    if video:
        ms = _mid(s.get("exposure_ms"))
        want["stream_exposure_s"] = round(ms / 1000.0, 5) if ms else None
        want["seconds"] = s.get("seconds") or (60 if plan.get("class") == "moon" else 90)
        want["keep_pct"] = s.get("keep_pct")
    else:
        ex = _mid(s.get("exposure_s"))
        want["exposure_s"] = round(ex, 3) if ex else None
        want["count"] = s.get("count")
    want["gain_fraction"] = gain_fraction(s.get("gain"))
    roi = str(s.get("roi") or "full frame")
    m = re.search(r"(\d+)\s*[x×]\s*(\d+)", roi)
    want["roi"] = (int(m.group(1)), int(m.group(2))) if m else None   # None = full frame
    want["focal_mm"] = native_focal_mm * (barlow_factor if want["barlow"] else 1.0)
    want["track_mode"] = s.get("track_mode") or ("lunar" if plan.get("class") == "moon" else "sidereal")
    return want


# ---------------------------------------------------------------------------------------------- apply
class Applier:
    """bus: the Rig's bus (KStars D-Bus or FakeBus). P/I: INDI D-Bus path and interface."""

    def __init__(self, bus, P, I, defs_fn):
        self.b, self.P, self.I, self.defs_fn = bus, P, I, defs_fn
        self.items = []

    def _rec(self, what, wanted, got, ok, how, note=""):
        self.items.append({"what": what, "wanted": wanted, "read_back": got, "ok": bool(ok), "how": how,
                           **({"note": note} if note else {})})

    def set_number(self, dev, prop, el, v, what, show=None, tol=None):
        try:
            self.b.call(self.P, self.I, "setNumber", "sssd", dev, prop, el, float(v))
            self.b.call(self.P, self.I, "sendProperty", "ss", dev, prop)
            self.b.sleep(0.3)
            got = self.b.call(self.P, self.I, "getNumber", "sss", dev, prop, el)
            got = float(got) if got is not None else None
        except Exception as e:   # noqa: BLE001
            self._rec(what, show or v, None, False, f"{prop}.{el}", f"write failed: {e}")
            return None
        ok = got is not None and abs(got - float(v)) <= (tol if tol is not None else max(1e-6, abs(float(v)) * 0.02))
        self._rec(what, show or v, got, ok, f"{prop}.{el}", "" if ok else "the device kept a different value")
        return got

    def set_switch(self, dev, prop, el, what, show=None):
        try:
            self.b.call(self.P, self.I, "setSwitch", "ssss", dev, prop, el, "On")
            self.b.call(self.P, self.I, "sendProperty", "ss", dev, prop)
            self.b.sleep(0.3)
            got = self.b.call(self.P, self.I, "getSwitch", "sss", dev, prop, el)
        except Exception as e:   # noqa: BLE001
            self._rec(what, show or el, None, False, f"{prop}.{el}", f"write failed: {e}")
            return False
        ok = got == "On"
        self._rec(what, show or el, "On" if ok else got, ok, f"{prop}.{el}")
        return ok

    def unsupported(self, what, wanted, note):
        self.items.append({"what": what, "wanted": wanted, "read_back": None, "ok": None, "how": "-", "note": note})

    def camera(self, cam, want):
        try:
            defs = self.defs_fn(cam)
        except Exception as e:   # noqa: BLE001
            self.unsupported("camera settings", "-", f"could not read the driver's properties ({e}); is indiserver on {INDI_HOST}:{INDI_PORT}?")
            return {}
        caps = resolve_camera(defs)
        # stop any running stream first: most drivers refuse format/ROI changes while streaming
        try:
            if self.b.call(self.P, self.I, "getSwitch", "sss", cam, "CCD_VIDEO_STREAM", "STREAM_ON") == "On":
                self.b.call(self.P, self.I, "setSwitch", "ssss", cam, "CCD_VIDEO_STREAM", "STREAM_OFF", "On")
                self.b.call(self.P, self.I, "sendProperty", "ss", cam, "CCD_VIDEO_STREAM")
                self.b.sleep(0.5)
        except Exception:   # noqa: BLE001
            pass
        f = caps.get("format")
        el = f and f.get(str(want["bits"]))
        if el:
            self.set_switch(cam, f["prop"], el, "bit depth", f"{want['bits']}-bit ({el})")
        else:
            self.unsupported("bit depth", f"{want['bits']}-bit", "this driver has no RAW8/RAW16 format switch")
        g = caps.get("gain")
        if g and g[2].get("max") is None:
            self.unsupported("gain", f"{int(want['gain_fraction'] * 100)}%", "gain range unknown (indiserver not reachable); gain left as is")
        elif g:
            p, e, meta = g
            lo, hi = meta.get("min") or 0.0, meta.get("max") or 100.0
            v = round(lo + (hi - lo) * want["gain_fraction"])
            self.set_number(cam, p, e, v, "gain", f"{v} ({int(want['gain_fraction'] * 100)}% of {lo:g}-{hi:g})", tol=max(1.0, (meta.get("step") or 1)))
        else:
            self.unsupported("gain", f"{int(want['gain_fraction'] * 100)}%", "no gain control found in the driver")
        if caps.get("binning"):      # before any frame/crop: binning limits the frame size the driver accepts
            for e in ("HOR_BIN", "VER_BIN"):
                if e in defs["CCD_BINNING"]["elements"]:
                    self.set_number(cam, "CCD_BINNING", e, 1, f"binning {e[:3].lower()}", "1", tol=0)
            self.b.sleep(0.5)
        if want["video"]:
            se = caps.get("stream_exposure")
            if se and want.get("stream_exposure_s"):
                self.set_number(cam, se[0], se[1], want["stream_exposure_s"], "video exposure",
                                f"{want['stream_exposure_s'] * 1000:g} ms", tol=want["stream_exposure_s"] * 0.05 + 1e-5)
            elif want.get("stream_exposure_s"):
                self.unsupported("video exposure", f"{want['stream_exposure_s'] * 1000:g} ms", "no streaming exposure property")
            if caps.get("stream_frame") and caps.get("max_xy"):
                fw, fh = caps["max_xy"]
                w, h = want["roi"] or (fw, fh)
                w, h = min(w, fw), min(h, fh)
                x, y = (fw - w) // 2, (fh - h) // 2
                for e, v in (("X", x), ("Y", y), ("WIDTH", w), ("HEIGHT", h)):
                    self.set_number(cam, "CCD_STREAM_FRAME", e, v, f"video frame {e.lower()}",
                                    f"{v}" + (" (full frame)" if not want["roi"] and e in ("WIDTH", "HEIGHT") else ""), tol=8)
        elif caps.get("frame") and caps.get("max_xy"):
            fw, fh = caps["max_xy"]
            for e, v in (("X", 0), ("Y", 0), ("WIDTH", fw), ("HEIGHT", fh)):
                self.set_number(cam, "CCD_FRAME", e, v, f"frame {e.lower()}", f"{v}", tol=8)
        fl = caps.get("focal")
        if fl:
            self.set_number(cam, fl[0], fl[1], want["focal_mm"], "focal length (FITS header / plate scale)",
                            f"{want['focal_mm']:g} mm", tol=1)
        return caps

    def mount(self, mnt, want, rates=None):
        """rates: (ra_arcsec_s, dec_arcsec_s) for a custom rate (Moon/planet), used when the named mode is missing"""
        el = {"lunar": "TRACK_LUNAR", "sidereal": "TRACK_SIDEREAL"}.get(want["track_mode"], "TRACK_SIDEREAL")
        try:
            defs = self.defs_fn(mnt)
        except Exception:   # noqa: BLE001
            defs = {}
        modes = (defs.get("TELESCOPE_TRACK_MODE") or {}).get("elements", {})
        if not defs or el in modes:
            if self.set_switch(mnt, "TELESCOPE_TRACK_MODE", el, "tracking rate", want["track_mode"]):
                return "named"
            self.items.pop()          # replace the failed record with the fallback's
        if want["track_mode"] != "sidereal" and rates and "TRACK_CUSTOM" in modes and "TELESCOPE_TRACK_RATE" in defs:
            ra_r, de_r = rates
            okc = self.set_switch(mnt, "TELESCOPE_TRACK_MODE", "TRACK_CUSTOM", "tracking rate", f"{want['track_mode']} (custom rate)")
            r1 = self.set_number(mnt, "TELESCOPE_TRACK_RATE", "TRACK_RATE_RA", ra_r, "custom rate RA", f"{ra_r:.4f}″/s", tol=0.002)
            r2 = self.set_number(mnt, "TELESCOPE_TRACK_RATE", "TRACK_RATE_DE", de_r, "custom rate Dec", f"{de_r:.4f}″/s", tol=0.002)
            if okc and r1 is not None and r2 is not None:
                return "custom"
        if want["track_mode"] != "sidereal":
            self.unsupported("tracking rate", want["track_mode"],
                             f"this mount driver has no {want['track_mode']} or custom rate; it tracks at star rate and "
                             "lock_on / re-centring between clips corrects the difference")
            return "corrected"
        return "none"


def summarize(items):
    ok = [i for i in items if i["ok"] is True]
    bad = [i for i in items if i["ok"] is False]
    na = [i for i in items if i["ok"] is None]
    return ok, bad, na
