#!/usr/bin/env python3
"""
celestial-control: guarded, self-verifying rig control for KStars/Ekos (MCP stdio server).

Every tool does the whole job and reports what it MEASURED, not what it hoped:
  goto / center_and_track : resolve -> safety rules (code) -> unpark if needed -> slew -> wait until settled
                            -> verify the mount is on target -> (optional plate-solve re-center) -> report
  stop / park / unpark    : command -> wait -> verify state
  capture / autofocus / focuser_move / plate_solve / set_tracking / where / rig_status / read_logs

Rules enforced here, not by the model: no Sun, nothing within SUN_KEEPOUT of the Sun, nothing below MIN_ALT,
sync only from a plate solve. Abort and park are always allowed.

Backend: KStars D-Bus via `busctl --user --json=short` (no extra packages). Tests and training use FakeBus.
CLI:
  python celestial_control.py --probe          read-only: devices, properties, states, KStars lookups (raw)
  python celestial_control.py --probe-motion   SIMULATOR ONLY: unpark, goto Vega, abort, park, logging raw states
  python celestial_control.py --selftest       runs every tool against the fake rig
"""
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

if "--selftest" in sys.argv:   # the simulated rig writes fake frames and logs: keep them out of the real capture folder
    import tempfile as _tf
    _tmp = _tf.mkdtemp(prefix="celestial-selftest-")
    os.environ.update(CELESTIAL_CAPTURE_DIR=f"{_tmp}/captures", CELESTIAL_CAL_LOG=f"{_tmp}/calibration.jsonl",
                      CELESTIAL_STATE=f"{_tmp}/session.json", CELESTIAL_HOME=f"{_tmp}/home.json",
                      CELESTIAL_JOBS=f"{_tmp}/jobs", CELESTIAL_CABLE=f"{_tmp}/cable.json",
                      CELESTIAL_SITE_FILE=f"{_tmp}/site.json")

sys.path.insert(0, str(Path(__file__).resolve().parent))
import celestial_tools as ct  # noqa: E402  (sky maths, catalog, rules constants)
import celestial_debug as cd  # noqa: E402  (system + frame measurements)
import celestial_plan as cp  # noqa: E402  (per-target plan / expectations)
import celestial_ops as ops  # noqa: E402  (jobs, search, lock, cable wrap)
import celestial_apply as capl  # noqa: E402  (plan -> device settings, read back)
import celestial_align as ca  # noqa: E402  (setup errors from plate solves)

DEST = "org.kde.kstars"
P_MOUNT, I_MOUNT = "/KStars/Ekos/Mount", "org.kde.kstars.Ekos.Mount"
P_ALIGN, I_ALIGN = "/KStars/Ekos/Align", "org.kde.kstars.Ekos.Align"
P_FOCUS, I_FOCUS = "/KStars/Ekos/Focus", "org.kde.kstars.Ekos.Focus"
P_CAPTURE, I_CAPTURE = "/KStars/Ekos/Capture", "org.kde.kstars.Ekos.Capture"
P_EKOS, I_EKOS = "/KStars/Ekos", "org.kde.kstars.Ekos"
P_INDI, I_INDI = "/KStars/INDI", "org.kde.kstars.INDI"
P_KSTARS, I_KSTARS = "/KStars", "org.kde.kstars"

# Ekos enum values (calibrate with --probe-motion; override via CELESTIAL_ENUMS=/path/enums.json)
ENUMS = {
    "mount": {0: "idle", 1: "moving", 2: "slewing", 3: "tracking", 4: "parking", 5: "parked", 6: "error"},
    "park": {0: "unknown", 1: "parked", 2: "parking", 3: "unparking", 4: "unparked", 5: "error"},
    "align": {0: "idle", 1: "complete", 2: "failed", 3: "aborted", 4: "progress", 5: "syncing", 6: "slewing", 7: "rotating", 8: "suspended"},
    "focus": {0: "idle", 1: "complete", 2: "failed", 3: "aborted", 4: "waiting", 5: "progress", 6: "framing", 7: "changing_filter"},
}
if os.environ.get("CELESTIAL_ENUMS"):
    for k, v in json.load(open(os.environ["CELESTIAL_ENUMS"])).items():
        ENUMS[k] = {int(i): s for i, s in v.items()}

GOTO_TOL_DEG = float(os.environ.get("CELESTIAL_GOTO_TOL", "1.0"))   # simulator is exact; real mounts ~1-2 deg before solving
SLEW_TIMEOUT_S = float(os.environ.get("CELESTIAL_SLEW_TIMEOUT", "150"))
POLL_S = 1.0
HARD_FLOOR_DEG = float(os.environ.get("CELESTIAL_HARD_FLOOR", "5"))   # our abort floor whenever Ekos' limit is lifted
LOG_DIR = Path(os.environ.get("CELESTIAL_LOG_DIR", "~/.local/share/kstars/logs")).expanduser()

# rough constellation centres (J2000), for "center on Draco" style requests
CONSTELLATIONS = {
    "andromeda": (0.8, 38), "aquarius": (22.3, -11), "aquila": (19.7, 3), "aries": (2.6, 21), "auriga": (6.0, 42),
    "bootes": (14.7, 31), "cancer": (8.6, 20), "canes venatici": (13.1, 40), "canis major": (6.8, -22),
    "canis minor": (7.6, 6), "capricornus": (21.0, -18), "cassiopeia": (1.3, 62), "cepheus": (22.0, 71),
    "cetus": (1.7, -7), "coma berenices": (12.8, 23), "corona borealis": (15.8, 33), "cygnus": (20.6, 44),
    "delphinus": (20.7, 12), "draco": (17.0, 65), "eridanus": (3.3, -29), "gemini": (7.1, 23), "hercules": (17.4, 27),
    "hydra": (11.6, -14), "lacerta": (22.5, 46), "leo": (10.7, 13), "lepus": (5.6, -19), "libra": (15.2, -15),
    "lynx": (7.9, 47), "lyra": (18.9, 37), "monoceros": (7.1, 0), "ophiuchus": (17.4, -8), "orion": (5.6, 6),
    "pegasus": (22.7, 20), "perseus": (3.2, 45), "pisces": (0.5, 14), "sagitta": (19.7, 19), "sagittarius": (19.1, -28),
    "scorpius": (16.9, -27), "scutum": (18.7, -10), "serpens": (16.9, 6), "taurus": (4.7, 15), "triangulum": (2.2, 32),
    "ursa major": (11.3, 51), "ursa minor": (15.0, 78), "virgo": (13.4, -4), "vulpecula": (20.2, 24),
}


# astrometry.net 4200-series index files: quad scale range in arcmin (StellarSolver uses these)
INDEX_RANGES = {4200: (2.0, 2.8), 4201: (2.8, 4.0), 4202: (4.0, 5.6), 4203: (5.6, 8.0), 4204: (8.0, 11.0),
                4205: (11.0, 16.0), 4206: (16.0, 22.0), 4207: (22.0, 30.0), 4208: (30.0, 42.0), 4209: (42.0, 60.0),
                4210: (60.0, 85.0), 4211: (85.0, 120.0), 4212: (120.0, 170.0)}
INDEX_DIRS = [Path("~/.local/share/kstars/astrometry").expanduser(), Path("/usr/share/astrometry")]


def _index_needed(fov_w, fov_h):
    """series whose quads span ~25%..100% of the field width (smaller ones are huge and rarely needed)"""
    lo, hi = 0.25 * max(fov_w, fov_h), max(fov_w, fov_h)
    return [n for n, (a, b) in INDEX_RANGES.items() if b > lo and a < hi]


def _index_have():
    have = set()
    for d in INDEX_DIRS:
        for f in d.glob("index-42*.fits") if d.is_dir() else []:
            m = re.match(r"index-(42\d\d)", f.name)
            if m:
                have.add(int(m.group(1)))
    return have


def _siril_cmd():
    import shutil
    if shutil.which("siril-cli"):
        return ["siril-cli"]
    try:
        if subprocess.run(["flatpak", "info", "org.siril.Siril"], capture_output=True, timeout=10).returncode == 0:
            return ["flatpak", "run", "--command=siril-cli", "org.siril.Siril"]
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return None


def _gsc_state():
    import shutil
    exe = shutil.which("gsc")
    dat = os.environ.get("GSCDAT")
    if not dat:   # MCP servers may not inherit the login env; read the package's profile script
        for f in Path("/etc/profile.d").glob("*gsc*"):
            m = re.search(r"GSCDAT=([^\s;]+)", f.read_text(errors="replace"))
            if m:
                dat = m.group(1).strip("'\"")
    ok = bool(exe and dat and Path(dat).is_dir())
    return {"ok": ok, "program": exe, "GSCDAT": dat}



def _ser_info(path):
    """SER header: 14-byte id (LUCAM-RECORDER / INDI-RECORDER...), then 7 little-endian int32:
    LuID, ColorID, LittleEndian, Width, Height, PixelDepthPerPlane, FrameCount"""
    import struct
    try:
        with open(path, "rb") as fh:
            h = fh.read(178)
        _, color, _, w, hgt, depth, n = struct.unpack("<7i", h[14:42])
        if n <= 0 and w > 0 and hgt > 0:   # header not finalised: count from file size
            planes = 3 if color in (100, 101) else 1
            n = (Path(path).stat().st_size - 178) // (w * hgt * planes * (2 if depth > 8 else 1))
        return {"width": w, "height": hgt, "bit_depth": depth, "frames": n, "color_id": color}
    except (OSError, struct.error):
        return {}


def _fits_read(path, step=2):
    """Minimal FITS reader (primary HDU, BITPIX 8/16/32/-32, 2D or first plane). Returns (w, h, rows) with
    every `step`-th pixel, as plain lists of floats, plus the step. Stdlib only."""
    import array
    import struct
    with open(path, "rb") as fh:
        hdr = {}
        while True:
            block = fh.read(2880)
            if len(block) < 2880:
                raise RigError(f"{path}: not a FITS file")
            done = False
            for i in range(0, 2880, 80):
                card = block[i:i + 80].decode("ascii", "replace")
                key = card[:8].strip()
                if key == "END":
                    done = True
                    break
                if card[8:10] == "= ":
                    v = card[10:].split("/")[0].strip().strip("'").strip()
                    hdr[key] = v
            if done:
                break
        bitpix, w, h = int(hdr["BITPIX"]), int(hdr["NAXIS1"]), int(hdr.get("NAXIS2", 1))
        bzero, bscale = float(hdr.get("BZERO", 0)), float(hdr.get("BSCALE", 1))
        code = {8: "B", 16: "h", 32: "i", -32: "f"}[bitpix]
        raw = array.array(code)
        raw.frombytes(fh.read(w * h * raw.itemsize))
    if code != "B":
        raw.byteswap()          # FITS is big-endian
    rows = [[raw[y * w + x] * bscale + bzero for x in range(0, w, step)] for y in range(0, h, step)]
    return w, h, rows, step


def _bright_blob(rows, step):
    """Centroid of the bright target (Moon/planet) and how much of the frame it fills."""
    flat = sorted(v for r in rows for v in r)
    n = len(flat)
    bg, peak = flat[n // 2], flat[int(n * 0.999)]
    if peak - bg < 20:
        return None
    thr = bg + 0.4 * (peak - bg)
    sx = sy = cnt = 0
    for y, r in enumerate(rows):
        for x, v in enumerate(r):
            if v > thr:
                sx += x
                sy += y
                cnt += 1
    if not cnt:
        return None
    cx, cy = sx / cnt, sy / cnt
    # compactness: a real disc/star keeps most bright pixels near the centroid; hot pixels and noise are scattered
    rad2 = max(4.0, 2.25 * cnt / math.pi + 4.0)
    near = sum(1 for y, r in enumerate(rows) for x, v in enumerate(r) if v > thr and (x - cx) ** 2 + (y - cy) ** 2 <= rad2)
    if near < 0.6 * cnt:
        return None
    return {"x": cx * step, "y": cy * step, "fill": cnt / n}


def _sharpness(rows):
    """Focus metric: mean squared gradient of the brighter half of the image (higher = sharper).
    Works for the Moon, planets and stars alike; compare values from the same target and exposure."""
    tot = cnt = 0
    flat = sorted(v for r in rows for v in r)
    med = flat[len(flat) // 2]
    for y in range(1, len(rows)):
        r, up = rows[y], rows[y - 1]
        for x in range(1, len(r)):
            if r[x] > med:
                gx, gy = r[x] - r[x - 1], r[x] - up[x]
                tot += gx * gx + gy * gy
                cnt += 1
    return tot / cnt if cnt else 0.0


STATE_FILE = Path(os.environ.get("CELESTIAL_STATE", "~/.local/share/celestial/session.json")).expanduser()


HOME_FILE = Path(os.environ.get("CELESTIAL_HOME", "~/.local/share/celestial/home.json")).expanduser()


def _indi_session():
    """identity of the running indiserver (pid + start time): a new one means Start INDI ran again, and the
    Sky-Watcher controller's 'home' is wherever the tube was at switch-on. None if no indiserver is running."""
    try:
        for d in Path("/proc").iterdir():
            if d.name.isdigit():
                try:
                    if (d / "comm").read_text().strip() == "indiserver":
                        return f"{d.name}:{(d / 'stat').read_text().split()[21]}"
                except OSError:
                    continue
    except OSError:
        pass
    return None


def _state_load():
    try:
        d = json.loads(STATE_FILE.read_text())
        return d if time.time() - d.get("updated", 0) < 7200 else {}
    except (OSError, ValueError):
        return {}


def _state_save(**kv):
    d = _state_load()
    d.update(kv, updated=time.time())
    try:
        STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
        STATE_FILE.write_text(json.dumps(d))
    except OSError:
        pass


def _fps_hint(info, fps):
    """why the frame rate is low, from the SER header: bit depth first, then USB bandwidth"""
    w, h, bits = info.get("width") or 0, info.get("height") or 0, info.get("bit_depth") or 8
    mbs = w * h * (2 if bits > 8 else 1) * fps / 1e6
    if bits > 8:
        return " Low frame rate: the video is 16-bit; apply_settings for this target switches to 8-bit (about twice the frames)."
    if w * h > 700 * 500:
        return (f" Low frame rate: {w}x{h} 8-bit moves {mbs:.0f} MB/s, the USB 2 limit through a hub. Plug the camera straight "
                "into a laptop port (not a hub/dock); for planets a crop (apply_settings does 640x480) gives far more frames.")
    return f" Low frame rate ({mbs:.0f} MB/s): check the camera is on its own USB port, not a hub."


class RigError(RuntimeError):
    pass


# --------------------------------------------------------------------------------------------- backends
class DBus:
    """Real KStars over the session bus."""

    @staticmethod
    def _env():
        # Apps that launch MCP servers (Unsloth Studio) may strip the session env;
        # rebuild it from the standard per-user runtime dir so busctl --user finds the bus.
        env = dict(os.environ)
        run = env.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        env["XDG_RUNTIME_DIR"] = run
        if not env.get("DBUS_SESSION_BUS_ADDRESS"):
            env["DBUS_SESSION_BUS_ADDRESS"] = f"unix:path={run}/bus"
        return env

    def _run(self, args, timeout=30):
        try:
            # "--" after the verb: negative numbers (Dec -8.2, limit -5) are values, not busctl options
            opts = [a for a in args[1:] if str(a).startswith("--")]      # e.g. --expect-reply=no stays an option
            rest = [a for a in args[1:] if not str(a).startswith("--")]
            argv = ["busctl", "--user", "--json=short", args[0], *opts, "--", *rest] if args else ["busctl"]
            p = subprocess.run(argv, capture_output=True, text=True,
                               timeout=timeout, env=self._env())
        except FileNotFoundError:
            raise RigError("busctl not found (needs systemd)")
        except subprocess.TimeoutExpired:
            raise RigError(f"D-Bus call timed out: {' '.join(args[:5])}")
        if p.returncode != 0:
            raise RigError((p.stderr or p.stdout).strip() or "D-Bus call failed")
        out = p.stdout.strip()
        return json.loads(out)["data"] if out else None

    def call(self, path, iface, method, sig="", *args, noreply=False, timeout=30):
        a = ["call"] + (["--expect-reply=no"] if noreply else []) + [DEST, path, iface, method]
        if sig:
            a += [sig] + [("true" if x is True else "false" if x is False else str(x)) for x in args]
        d = self._run(a, timeout)
        return d[0] if isinstance(d, list) and len(d) == 1 else d

    def get(self, path, iface, prop):
        d = self._run(["get-property", DEST, path, iface, prop])
        return d

    def set(self, path, iface, prop, sig, value):
        if isinstance(value, (list, tuple)):          # arrays: busctl wants "ad" N x1 x2 as separate args
            args = [str(len(value))] + [str(float(x)) for x in value]
        else:
            args = ["true" if value is True else "false" if value is False else str(value)]
        self._run(["set-property", DEST, path, iface, prop, sig, *args])

    def sleep(self, s):
        time.sleep(s)

    def now(self):
        return ""  # celestial_tools uses the real clock


def _unwrap(v):
    """struct '(i)' comes back as [n] or [[n]]"""
    while isinstance(v, list) and len(v) == 1:
        v = v[0]
    return v


# --------------------------------------------------------------------------------------------- control
# other ways people (and models) name the same constellation: IAU abbreviation, genitive, common names
_CONST_ALIASES = {
    "and": "andromeda", "andromedae": "andromeda", "aqr": "aquarius", "aquarii": "aquarius", "aql": "aquila",
    "aquilae": "aquila", "ari": "aries", "arietis": "aries", "aur": "auriga", "aurigae": "auriga",
    "boo": "bootes", "bootis": "bootes", "cnc": "cancer", "cancri": "cancer", "cvn": "canes venatici",
    "canum venaticorum": "canes venatici", "cma": "canis major", "canis majoris": "canis major",
    "cmi": "canis minor", "canis minoris": "canis minor", "cap": "capricornus", "capricorni": "capricornus",
    "cas": "cassiopeia", "cassiopeiae": "cassiopeia", "cep": "cepheus", "cephei": "cepheus", "cet": "cetus",
    "ceti": "cetus", "com": "coma berenices", "comae berenices": "coma berenices", "crb": "corona borealis",
    "coronae borealis": "corona borealis", "cyg": "cygnus", "cygni": "cygnus", "northern cross": "cygnus",
    "del": "delphinus", "delphini": "delphinus", "dra": "draco", "draconis": "draco", "eri": "eridanus",
    "eridani": "eridanus", "gem": "gemini", "geminorum": "gemini", "her": "hercules", "herculis": "hercules",
    "hya": "hydra", "hydrae": "hydra", "lac": "lacerta", "lacertae": "lacerta", "leonis": "leo",
    "lep": "lepus", "leporis": "lepus", "lib": "libra", "librae": "libra", "lyn": "lynx", "lyncis": "lynx",
    "lyr": "lyra", "lyrae": "lyra", "mon": "monoceros", "monocerotis": "monoceros", "oph": "ophiuchus",
    "ophiuchi": "ophiuchus", "ori": "orion", "orionis": "orion", "peg": "pegasus", "pegasi": "pegasus",
    "per": "perseus", "persei": "perseus", "psc": "pisces", "piscium": "pisces", "sge": "sagitta",
    "sagittae": "sagitta", "sgr": "sagittarius", "sagittarii": "sagittarius", "teapot": "sagittarius",
    "sco": "scorpius", "scorpii": "scorpius", "scorpio": "scorpius", "sct": "scutum", "scuti": "scutum",
    "ser": "serpens", "serpentis": "serpens", "tau": "taurus", "tauri": "taurus", "tri": "triangulum",
    "trianguli": "triangulum", "uma": "ursa major", "ursae majoris": "ursa major", "great bear": "ursa major",
    "umi": "ursa minor", "ursae minoris": "ursa minor", "little bear": "ursa minor",
    "little dipper": "ursa minor", "vir": "virgo", "virginis": "virgo", "vul": "vulpecula",
    "vulpeculae": "vulpecula",
}
# asterisms with their own centre (J2000)
_ASTERISMS = {"big dipper": (12.2, 56), "plough": (12.2, 56), "summer triangle": (19.9, 29),
              "orion's belt": (5.6, -1.2), "orions belt": (5.6, -1.2), "great square": (23.5, 22),
              "great square of pegasus": (23.5, 22), "winter triangle": (6.8, 4)}


def _norm_name(t):
    import unicodedata
    t = unicodedata.normalize("NFKD", t).encode("ascii", "ignore").decode()   # Boötes -> Bootes
    t = re.sub(r"\s+", " ", t.strip().lower())
    for _ in range(2):
        t = re.sub(r"^(the|constellation( of)?) ", "", t)
    return t


class Rig:
    def __init__(self, bus=None):
        self.bus = bus or DBus()
        self._devices = None

    # ---- low level helpers
    def sync_site(self):
        """Use the mount's site (GEOGRAPHIC_COORD, which Ekos sets from KStars' location) for all sky maths."""
        if os.environ.get("CELESTIAL_SITE"):
            return None
        try:
            m = self.devices().get("mount")
            if not m:
                return None
            g = {el: float(self.bus.call(P_INDI, I_INDI, "getNumber", "sss", m, "GEOGRAPHIC_COORD", el))
                 for el in ("LAT", "LONG", "ELEV")}
        except (RigError, TypeError, ValueError):
            return None
        lon = g["LONG"] - 360 if g["LONG"] > 180 else g["LONG"]
        if abs(g["LAT"]) < 0.01 and abs(lon) < 0.01:
            return None                           # 0,0 = not set: keep the last good site
        import datetime as _dt
        tz_h = _dt.datetime.now(ct.TZ).utcoffset().total_seconds() / 3600
        if abs(lon / 15 - tz_h) > 2.5:
            return None                           # longitude doesn't fit the time zone (sign mistake): time_site_check says so
        if ct.SITES.get("here") != (round(g["LAT"], 5), round(lon, 5), round(g["ELEV"])):
            ct.use_site(g["LAT"], lon, g["ELEV"], (ct.nearest_named_site(g["LAT"], lon)[0] or "custom"))
        return ct.SITES["here"]

    def mount_state(self):
        b = self.bus
        st = _unwrap(b.get(P_MOUNT, I_MOUNT, "status"))
        pk = _unwrap(b.get(P_MOUNT, I_MOUNT, "parkStatus"))
        eq = b.get(P_MOUNT, I_MOUNT, "equatorialCoords")
        try:
            hz = b.get(P_MOUNT, I_MOUNT, "horizontalCoords")
        except RigError:
            hz = None
        out = {"status": ENUMS["mount"].get(st, f"code {st}"), "park": ENUMS["park"].get(pk, f"code {pk}")}
        if not eq or eq[0] is None or eq[1] is None:
            raise RigError("the mount reports no position yet (Ekos -> Connect, then try again)")
        out["ra_hours"], out["dec_deg"] = round(eq[0], 4), round(eq[1], 3)
        if hz and hz[0] is not None and hz[1] is not None:
            out["az_deg"], out["alt_deg"] = round(hz[0], 2), round(hz[1], 2)
        else:
            # some drivers (the real Skywatcher Alt-Az via Ekos) give RA/Dec but no alt/az: compute it for the site and now
            jd = ct.julian_day(ct._when(self.bus.now()))
            lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
            alt, az = ct.altaz(eq[0], eq[1], jd, lat, lon)
            out["az_deg"], out["alt_deg"], out["altaz_source"] = round(az, 2), round(alt, 2), "computed from RA/Dec"
        try:
            out["cable_turn_deg"] = ops.cable_update(out.get("az_deg"))
        except Exception:   # noqa: BLE001
            pass
        return out

    def devices(self, refresh=False):
        # re-discover every 15 s: Rev switches Ekos profiles (camera <-> eyepiece) without restarting Studio
        import time as _t
        if self._devices is None or refresh or _t.monotonic() - getattr(self, "_devices_at", 0) > 15:
            self._devices_at = _t.monotonic()
            out = {"mount": None, "camera": None, "focuser": None}
            for dev in self.bus.call(P_INDI, I_INDI, "getDevices") or []:
                props = " ".join(self.bus.call(P_INDI, I_INDI, "getProperties", "s", dev) or [])
                if "EQUATORIAL_EOD_COORD" in props and not out["mount"]:
                    out["mount"] = dev
                if "CCD_EXPOSURE" in props and not out["camera"]:
                    out["camera"] = dev
                if ("ABS_FOCUS_POSITION" in props or "REL_FOCUS_POSITION" in props) and not out["focuser"]:
                    out["focuser"] = dev
            try:
                cam = self.bus.get(P_CAPTURE, I_CAPTURE, "camera")
                out["camera"] = cam or out["camera"]
            except RigError:
                pass
            self._devices = out
        return self._devices

    def indi_defs(self, dev, max_age=60):
        """property definitions straight from the indiserver (names, elements, min/max), cached per device"""
        cache = getattr(self, "_defs", {})
        hit = cache.get(dev)
        if hit and time.monotonic() - hit[0] < max_age:
            return hit[1]
        fn = getattr(self.bus, "indi_defs", None) or capl.indi_defs
        try:
            d = fn(dev)
        except OSError:
            d = capl.dbus_defs(self.bus, P_INDI, I_INDI, dev)   # no socket: probe through KStars instead
            if not d:
                raise
        cache[dev] = (time.monotonic(), d)
        self._defs = cache
        return d

    def cam_caps(self):
        cam = self.devices()["camera"]
        if not cam:
            return None, {}
        try:
            return cam, capl.resolve_camera(self.indi_defs(cam))
        except Exception:   # noqa: BLE001  (no indiserver socket: callers fall back to the standard names)
            return cam, {}

    def apply_settings(self, target="", barlow=None, plan=None, after_goto=False):
        """Plan -> device settings for THIS target tonight, here: camera (bit depth, gain, exposure, video crop,
        binning, focal length), mount (tracking rate), focuser (manual: what to do), KStars (map centred).
        Every value is read back from the device; only read-back values are reported."""
        if not target and not plan:
            raise ValueError("name a target (Moon, Jupiter, M42, ...)")
        plan = plan or cp.target_plan(target, when=self.bus.now())
        if plan.get("result") == "error" or not plan.get("settings"):
            return {"result": "no plan", "plan": plan,
                    "say": f"No settings to apply: {plan.get('error') or plan.get('say') or 'target_plan gave no settings'}."}
        setups = ct._setups()
        nat = setups.get("camera native", {}).get("focal_mm", 500.0)
        want = capl.desired(plan, native_focal_mm=nat)
        if barlow is not None and bool(barlow) != want["barlow"]:
            want["barlow"] = bool(barlow)
            want["focal_mm"] = nat * (3.0 if want["barlow"] else 1.0)
            plan = dict(plan, setup=("camera + 3x Barlow" if want["barlow"] else "camera native") + " (your choice, not the plan's)")
        prev = _state_load().get("planned") or {}
        ap = capl.Applier(self.bus, P_INDI, I_INDI, self.indi_defs)
        dev = self.devices()
        if dev["mount"]:
            rates = None
            try:     # target's own motion -> custom INDI rate (arcsec/s of RA and Dec), sidereal 15.041"/s
                if want["track_mode"] != "sidereal" and want.get("target"):
                    label, ra2k, dec2k, name = self._resolve(want["target"], None, None)
                    c1 = self._safety(label, ra2k, dec2k, name)
                    jd = self._jd()
                    if str(want["target"]).lower() == "moon":
                        r0, d0 = ct.moon_radec(jd)[:2]
                        r1, d1 = ct.moon_radec(jd + 600 / 86400)[:2]
                    else:
                        r0, d0 = c1["ra_hours_of_date"], c1["dec_deg_of_date"]
                        r1, d1 = r0, d0
                    dra = ((r1 - r0 + 12) % 24 - 12) * 15 * 3600 / 600      # arcsec/s eastward drift of the target
                    rates = (round(15.041067 - dra, 5), round((d1 - d0) * 3600 / 600, 5))
            except Exception:   # noqa: BLE001
                rates = None
            ap.mount(dev["mount"], want, rates)
        else:
            ap.unsupported("tracking rate", want["track_mode"], "no mount in the Ekos profile")
        if dev["camera"]:
            ap.camera(dev["camera"], want)
        else:
            ap.unsupported("camera", "-", "no camera in the running Ekos profile (eyepiece profile): camera settings skipped")
        steps = []
        if want["barlow"] != bool(prev.get("barlow")) or not prev:
            steps.append(("put the 3x Barlow IN" if want["barlow"] else "take the Barlow OUT")
                         + " (focus changes: say help me focus after)")
        if dev["focuser"]:
            steps.append("motor focuser: run autofocus")
        else:
            steps.append("focus by hand with help me focus")
        try:
            name = want["target"] or target
            self.bus.call("/KStars", "org.kde.kstars", "lookTowards", "s", name)
            ap._rec("KStars sky map", f"centred on {name}", "centred", True, "KStars.lookTowards")
        except Exception:   # noqa: BLE001
            pass
        planned = {k: want.get(k) for k in ("target", "class", "video", "bits", "stream_exposure_s", "exposure_s",
                                             "seconds", "keep_pct", "roi", "barlow", "focal_mm", "track_mode")}
        _state_save(planned=planned)
        ok, bad, na = capl.summarize(ap.items)
        okw = {i["what"]: i for i in ok}
        parts = []
        if "tracking rate" in okw:
            parts.append(f"tracking {want['track_mode']}")
        if "bit depth" in okw:
            parts.append(f"{want['bits']}-bit")
        if "gain" in okw:
            parts.append(f"gain {okw['gain']['read_back']:g} ({okw['gain']['wanted'].split('(')[1].rstrip(')')})")
        if "video exposure" in okw:
            parts.append(f"exposure {okw['video exposure']['read_back'] * 1000:.2g} ms")
        crop = [okw.get(f"{k} {e}") for k in ("video frame", "frame") for e in ("width", "height")]
        for k in ("video frame", "frame"):
            w, h = okw.get(f"{k} width"), okw.get(f"{k} height")
            if w and h:
                full = not want["roi"]
                parts.append(f"{'video ' if k == 'video frame' else ''}frame {w['read_back']:g}x{h['read_back']:g}"
                             + (" (full)" if full else " centred crop"))
        if okw.get("binning hor") and okw.get("binning ver"):
            parts.append("binning 1x1")
        fl = okw.get("focal length (FITS header / plate scale)")
        if fl:
            parts.append(f"focal length {fl['read_back']:g} mm")
        if "KStars sky map" in okw:
            parts.append("KStars map centred")
        say = (f"Settings for {want['target'] or target} ({plan.get('setup')}): {len(ok)} applied and confirmed"
               + (f", {len(bad)} did NOT stick" if bad else "") + (f", {len(na)} not supported" if na else "") + ". ")
        say += "Confirmed: " + "; ".join(parts) + ". " if parts else ""
        if bad:
            say += "Did not stick: " + "; ".join(f"{i['what']} (wanted {i['wanted']}, device has {i['read_back']})" for i in bad) + ". "
        if na:
            say += "Not supported here: " + "; ".join(f"{i['what']} ({i.get('note')})" for i in na) + ". "
        if want["video"]:
            say += f"Next: record_video {want['seconds']} s (uses these settings), then stack. "
        else:
            say += f"Next: frame_check {want['target'] or target}, then capture {want.get('count') or ''} x {want.get('exposure_s')} s. "
        say += "Hands: " + "; ".join(steps) + "."
        if not after_goto:
            say += f" The mount was not moved: say go to {want['target'] or target} to point there."
        return {"result": "applied" if not bad else "partly applied", "target": want["target"], "wanted": want,
                "items": ap.items, "hands_steps": steps, "say": say}

    def train(self):
        try:
            return self.bus.get(P_MOUNT, I_MOUNT, "opticalTrain") or ""
        except RigError:
            return ""

    def _resolve(self, target, ra_hours, dec_deg):
        """-> (label, ra_j2000_h, dec_j2000_deg, kstars_name or None)"""
        if ra_hours is not None and dec_deg is not None:
            return f"RA {float(ra_hours):.3f}h Dec {float(dec_deg):+.2f}°", float(ra_hours), float(dec_deg), None
        t = (target or "").strip()
        if not t:
            raise RigError("give a target name or ra_hours + dec_deg")
        n = _norm_name(t)
        if n in _ASTERISMS:
            c = _ASTERISMS[n]
            return f"{t.title()} (asterism centre)", c[0], c[1], None
        key = n if n in CONSTELLATIONS else _CONST_ALIASES.get(n)
        if key:
            c = CONSTELLATIONS[key]
            return f"{key.title()} (constellation centre)", c[0], c[1], None
        # 1) our catalog (planets, Moon, Messier, bright stars, and their common names) - also gives the label used by the rules
        alias = {}
        for o in ct.CATALOG:
            for a_ in [o["name"], *o.get("aliases", [])]:
                alias[_norm_name(a_)] = o["name"]
        for cand in dict.fromkeys([t, alias.get(n, ""), n.replace(" ", ""), n.title()]):
            if not cand:
                continue
            try:
                chk = ct.check_target_impl(cand, when=self.bus.now())
                return chk["target"], None, None, cand
            except (LookupError, ValueError):
                pass
        # 2) KStars' own catalog
        ra, dec = self._kstars_lookup(t)
        if ra is None:
            import difflib
            pool = list(CONSTELLATIONS) + list(_CONST_ALIASES) + list(_ASTERISMS) \
                + [p.lower() for p in ct.PLANETS]
            cat = {}
            for o in ct.CATALOG:
                for a in [o["name"], *o.get("aliases", [])]:
                    cat[a.lower()] = o["name"]
            near = difflib.get_close_matches(n, pool + list(cat), n=3, cutoff=0.6)
            near = [cat[x] if x in cat else _CONST_ALIASES.get(x, x).title() for x in near]
            raise RigError(f"'{t}' not found in KStars or the local catalog"
                           + (f". Did you mean: {', '.join(dict.fromkeys(near))}? Retry goto once with the best match." if near else
                              ". Nothing similar exists, so do not retry: ask Rev for another name or its RA/Dec. The mount did not move."))
        return t, ra, dec, t

    def _kstars_position(self, name):
        """KStars' own JNow RA/Dec and altitude for a name (None if KStars doesn't know it)"""
        try:
            xml = self.bus.call(P_KSTARS, I_KSTARS, "getObjectPositionInfo", "s", name) or ""
        except RigError:
            return None
        v = dict(re.findall(r"<(\w+)>([^<]*)</\1>", xml))
        try:
            return {"ra_jnow": float(v["RA_Degrees"]) / 15, "dec_jnow": float(v["Dec_Degrees"]),
                    "alt": round(float(v["Altitude_Degrees"]), 1) if "Altitude_Degrees" in v else None}
        except (KeyError, ValueError):
            return None

    def _kstars_lookup(self, name):
        try:
            xml = self.bus.call(P_KSTARS, I_KSTARS, "getObjectDataXML", "s", name) or ""
        except RigError:
            return None, None
        vals = dict(re.findall(r"<(\w+)>([^<]*)</\1>", xml))
        ra = dec = None
        for k, v in vals.items():
            kl = k.lower()
            try:
                f = float(v)
            except ValueError:
                f = _parse_sexa(v)
            if f is None:
                continue
            if "ra" in kl and "j2000" in kl and ra is None:
                ra = f / 15 if f > 24 else f
            if "dec" in kl and "j2000" in kl and dec is None:
                dec = f
        return ra, dec

    def _safety(self, label, ra, dec, name):
        if name and ra is None:
            chk = ct.check_target_impl(name, when=self.bus.now())
        else:
            chk = ct.check_target_impl(ra_hours=ra, dec_deg=dec, epoch="J2000", when=self.bus.now())
            chk["target"] = label
        return chk

    def _wait_started(self, before, timeout=6):
        """True once the mount reports slewing/moving or its position has changed > 0.3 deg."""
        t = 0.0
        while t <= timeout:
            self.bus.sleep(POLL_S)
            t += POLL_S
            s = self.mount_state()
            if s["status"] in ("slewing", "moving", "parking"):
                return True
            if ct.separation(s["ra_hours"], s["dec_deg"], before["ra_hours"], before["dec_deg"]) > 0.3:
                return True
        return False

    def _diagnose_no_motion(self, allow_abort=True):
        s = self.mount_state()
        log = " ".join(self._recent_log()).lower()
        if s["park"] in ("parked", "error") or "park" in log:
            r = self.unpark()
            return {"finding": f"mount park state is {s['park']}", "action": f"unpark -> {r['result']}"}
        if "limit" in log:
            return {"finding": "Ekos altitude/hour-angle limit stopped it (see log)", "action": "retrying by coordinates"}
        if s["status"] == "tracking":
            return {"finding": "mount is tracking but ignored the goto", "action": "retrying by coordinates"}
        if not allow_abort:
            return {"finding": "no motion", "action": "retrying by coordinates"}
        self.bus.call(P_MOUNT, I_MOUNT, "abort")
        self.bus.sleep(1.5)
        return {"finding": "still no motion", "action": "sent abort to clear the driver state, retrying"}

    def _recent_log(self, lines=12):
        """newest lines from the KStars log file (falls back to Ekos logText)"""
        f = _latest_log_file()
        if f:
            tail = [x for x in f.read_text(errors="replace").splitlines()[-300:]
                    if any(k in x.lower() for k in ("mount", "slew", "park", "limit", "telescope", "align", "focus", "capture", "error", "fail"))]
            if tail:
                return tail[-lines:]
        try:
            return (self.bus.get(P_EKOS, I_EKOS, "logText") or [])[:lines]
        except RigError:
            return []

    def _wait_settled(self, timeout=SLEW_TIMEOUT_S, goal=None, floor=None):
        last, stable, t0, trace, prev_alt = None, 0, 0.0, [], None
        while t0 <= timeout:
            s = self.mount_state()
            trace.append(s["status"])
            descending = prev_alt is not None and s["alt_deg"] < prev_alt - 0.05
            prev_alt = s["alt_deg"]
            if floor is not None and s["status"] in ("slewing", "moving") and s["alt_deg"] < floor and descending:
                self.bus.call(P_MOUNT, I_MOUNT, "abort")   # our own safety floor while Ekos' limit is lifted
                return self.mount_state() | {"floor_abort": True}, trace
            pos = (s["ra_hours"], s["dec_deg"])
            moving = s["status"] in ("slewing", "moving", "parking")
            if last and not moving and abs(pos[0] - last[0]) * 15 < 0.02 and abs(pos[1] - last[1]) < 0.02:
                stable += 1
                if stable >= 2:
                    return s, trace
            else:
                stable = 0
            if s["status"] == "error":
                return s, trace
            last = pos
            self.bus.sleep(POLL_S)
            t0 += POLL_S
        return self.mount_state() | {"timeout": True}, trace

    # ---- tools
    def rig_status(self):
        b = self.bus
        out = {"devices": self.devices(refresh=True), "optical_train": self.train()}
        try:
            out["ekos"] = {"indi_status": _unwrap(b.get(P_EKOS, I_EKOS, "indiStatus")),
                           "ekos_status": _unwrap(b.get(P_EKOS, I_EKOS, "ekosStatus"))}
        except RigError as e:
            out["ekos"] = {"error": str(e)}
        try:
            out["mount"] = self.mount_state()
            out["mount"]["altitude_limits"] = b.get(P_MOUNT, I_MOUNT, "altitudeLimits")
            if not b.get(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled"):
                fix = {"enabled": True, "limits": [ct.MIN_ALT, 90.0], "note": "Ekos altitude limit was OFF"}
                self._restore_limits(fix)
                out["mount"]["altitude_limit_fix"] = fix["note"]
        except RigError as e:
            out["mount"] = {"error": str(e)}
        f = self.devices()["focuser"]
        if f:
            try:
                out["focuser_position"] = b.call(P_INDI, I_INDI, "getNumber", "sss", f, "ABS_FOCUS_POSITION", "FOCUS_ABSOLUTE_POSITION")
            except RigError:
                pass
        out["recent_log"] = self.read_logs(lines=8)["ekos"]
        return out

    def rig_doctor(self):
        """Check everything the pipeline needs; each problem comes with what it breaks and the exact fix."""
        b = self.bus
        checks, problems = {}, []
        dev = self.devices(refresh=True)
        checks["devices"] = dev
        for k in ("mount", "camera"):
            if not dev.get(k):
                problems.append({"what": f"no {k} connected in Ekos", "breaks": "all control",
                                 "fix": "Start Ekos with the Simulators (or AutoTracker) profile and click Connect"})
        sim = "simulator" in str(dev.get("camera") or "").lower()
        g = _gsc_state()
        checks["gsc"] = g
        if sim and not g["ok"]:
            problems.append({"what": "GSC star catalog missing (CCD Simulator draws no stars)",
                             "breaks": "plate solve, autofocus and stacking tests on the simulator",
                             "fix": "run ~/Celestial/tools/celestial-tools/celestial-setup.fish, then log out and back in"})
        try:
            fov = [float(x) for x in (b.get(P_ALIGN, I_ALIGN, "fov") or [])][:2]
        except (RigError, TypeError, ValueError):
            fov = []
        have = _index_have()
        if len(fov) == 2 and min(fov) > 0:
            need = _index_needed(*fov)
            missing = [n for n in need if n not in have]
            checks["index_files"] = {"camera_fov_arcmin": [round(x, 1) for x in fov], "needed": need,
                                     "installed": sorted(have), "missing": missing}
            if missing:
                problems.append({"what": f"StellarSolver index files missing: {missing}",
                                 "breaks": "plate solving (center_and_track can't confirm centring)",
                                 "fix": "run celestial-setup.fish (downloads them to ~/.local/share/kstars/astrometry)"})
        else:
            checks["index_files"] = {"installed": sorted(have), "note": "Align module has no field size yet"}
        sc = _siril_cmd()
        checks["siril"] = " ".join(sc) if sc else None
        if not sc:
            problems.append({"what": "Siril not found", "breaks": "stacking and post-processing",
                             "fix": "flatpak install flathub org.siril.Siril"})
        try:
            checks["altitude_limit"] = {"enabled": bool(b.get(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled")),
                                        "limits": b.get(P_MOUNT, I_MOUNT, "altitudeLimits")}
            if not checks["altitude_limit"]["enabled"]:
                self._restore_limits({"enabled": True, "limits": [ct.MIN_ALT, 90.0], "note": ""})
                checks["altitude_limit"]["fixed"] = "was OFF, turned back on"
        except RigError:
            pass
        checks["capture_dir"] = str(Path(os.environ.get("CELESTIAL_CAPTURE_DIR", "~/Pictures/Celestial")).expanduser())
        n = len(problems)
        return {"result": "all good" if not n else f"{n} problem(s)", "problems": problems, "checks": checks,
                "say": "Rig check: everything the pipeline needs is in place." if not n else
                       "Rig check found " + "; ".join(p["what"] for p in problems) + ". Fix: "
                       + "; ".join(dict.fromkeys(p["fix"] for p in problems)) + "."}

    def where(self):
        s = self.mount_state()
        near = ct.nearest_objects_impl(s["ra_hours"], s["dec_deg"], epoch="JNOW", when=self.bus.now())
        return {"mount": s, "nearest": near["nearest"][:3], "summary": near["summary"]}

    def _home_ok(self):
        """None if the tube's switch-on pose is confirmed for this INDI session (or can't be checked, e.g. simulator);
        otherwise a refusal. Sun keep-out and altitude limits are only true in a correct frame."""
        if isinstance(self.bus, FakeBus) and not getattr(self.bus, "home_gate", False):
            return None
        sess = getattr(self.bus, "session_id", None) if isinstance(self.bus, FakeBus) else _indi_session()
        if sess is None:
            return None
        try:
            h = json.loads(HOME_FILE.read_text())
        except (OSError, ValueError):
            h = {}
        if h.get("session") == sess:
            return None
        return {"result": "refused", "stage": "home not confirmed",
                "say": "Before I move the mount: this mount counts from wherever the tube was when it was switched on. "
                       "If the tube was level and pointing north at switch-on, say mount is home. If not: Stop INDI, "
                       "switch the mount off, set the tube level and north, switch on, Start INDI, then say mount is home."}

    def home_confirm(self):
        sess = getattr(self.bus, "session_id", "sim") if isinstance(self.bus, FakeBus) else _indi_session()
        if sess is None:
            return {"result": "no indiserver", "say": "INDI isn't running: Start INDI in Ekos first, then say mount is home."}
        HOME_FILE.parent.mkdir(parents=True, exist_ok=True)
        HOME_FILE.write_text(json.dumps({"session": sess, "t": time.time()}))
        st = {}
        try:
            st = self.mount_state()
        except Exception:   # noqa: BLE001
            pass
        far = st and (abs(st.get("alt_deg") or 0) > 2 or min(abs(st.get("az_deg") or 0), abs(360 - (st.get("az_deg") or 0))) > 2)
        return {"result": "confirmed", "mount": st,
                "say": "Confirmed: level and north is home for this session; gotos are allowed."
                       + (f" Note: the mount reports alt {st['alt_deg']}°, az {st['az_deg']}° now, not home; park first." if far else "")}

    def goto(self, target="", ra_hours=None, dec_deg=None):
        gate = self._home_ok()
        if gate:
            return gate
        label, ra, dec, name = self._resolve(target, ra_hours, dec_deg)
        chk = self._safety(label, ra, dec, name)
        if chk["verdict"] != "OK_TO_SLEW":
            return {"result": "refused", "target": chk["target"], "verdict": chk["verdict"], "reasons": chk["reasons"],
                    "altitude_deg": chk["altitude_deg"], **({"next_above_limit": chk["next_above_limit"]} if "next_above_limit" in chk else {}),
                    "say": chk.get("say") or ("Refused: " + " ".join(chk["reasons"]))}
        steps = [f"check_target {chk['target']}: OK ({chk['altitude_deg']}°)"]
        st = self.mount_state()
        if st["park"] in ("parked", "parking") or st["status"] == "parked":
            r = self.unpark()
            steps.append(f"unpark: {r['result']}")
            if r["result"] != "unparked":
                return {"result": "failed", "stage": "unpark", "steps": steps, "mount": r.get("mount"), "log": self._recent_log()}
            st = self.mount_state()
        goal = (chk["ra_hours_of_date"], chk["dec_deg_of_date"])
        try:
            jd = ct.julian_day(ct._when(self.bus.now()))
            lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
            _, gaz = ct.altaz(goal[0], goal[1], jd, lat, lon)
            after, over = ops.cable_check(st.get("az_deg") or 0.0, gaz)
            if over:
                return {"result": "refused", "stage": "cable wrap", "cable_turn_after_deg": round(after),
                        "say": f"Refused: this slew would wind the cables to {after:+.0f}° (limit ±{ops.CABLE_LIMIT_DEG:.0f}°). "
                               "Say unwind cables first, or straighten them by hand and say cables are straight."}
        except Exception:   # noqa: BLE001
            pass
        if self._leave_low_park():
            c = self._climb_out(st)
            steps.append(f"mount at alt {st['alt_deg']}° (below Ekos limit, e.g. after park): climbed to {c['alt_deg']}° "
                         f"at az {st['az_deg']}°, limit restored")
            st = self.mount_state()
        return self._goto_move(chk, name, ra, goal, st, steps)

    def _climb_out(self, st, alt=30.0):
        """limit already lifted: straight up at the current azimuth, our floor watching, then restore the limit"""
        try:
            jd = ct.julian_day(ct._when(self.bus.now()))
            wp = altaz_to_radec(alt, st["az_deg"], jd)
            self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", wp[0], wp[1])
            self._wait_started(st)
            final, _ = self._wait_settled(floor=HARD_FLOOR_DEG)
            return final
        finally:
            self._restore_limits({"enabled": True, "note": "climb-out"})

    def _goto_move(self, chk, name, ra, goal, st, steps):
        # Never Mount.gotoTarget: on the live rig it resolved "Vega" to RA 22h23m +9°20' (not Vega).
        # Slew by our own coordinates, cross-checked against KStars' position for the same object.
        xk = self._kstars_position(name) if name else None
        if xk and xk.get("ra_jnow") is not None:
            d = ct.separation(xk["ra_jnow"], xk["dec_jnow"], goal[0], goal[1])
            steps.append(f"cross-check KStars position for '{name}': {d:.2f}° from ours, KStars alt {xk.get('alt')}°")
            if d > 0.5 and chk["type"] not in ("planet", "moon"):
                return {"result": "refused", "stage": "target mismatch",
                        "reasons": [f"our catalog and KStars disagree by {d:.1f}° for '{name}'; not slewing"], "steps": steps}
        here = ct.separation(st["ra_hours"], st["dec_deg"], goal[0], goal[1])
        if here <= GOTO_TOL_DEG / 4 and st["status"] in ("tracking", "idle"):
            # already there: a zero-length slew never "starts", which used to look like "mount will not move"
            if st["status"] != "tracking":
                self.set_tracking(True)
                st = self.mount_state()
            steps.append(f"already {here:.3f}° from {chk['target']}: no slew needed")
            return {"target": chk["target"], "mount": st, "separation_deg": round(here, 3), "steps": steps,
                    "result": "on target", "tracking": st["status"] == "tracking",
                    "say": f"Already on {chk['target']}: {round(here, 3)}° from the target, {st['status']} at alt {st['alt_deg']}°."}
        ok = bool(self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", goal[0], goal[1]))
        steps.append(f"Mount.slew({goal[0]:.4f}h, {goal[1]:+.3f}°) JNow -> {ok}")
        if not ok:
            return {"result": "failed", "stage": "slew command rejected", "steps": steps, "log": self._recent_log()}
        started = self._wait_started(st)
        attempt = 0
        while not started and attempt < 2:
            # act -> measure -> correct: find out why it didn't move, fix it, retry by coordinates
            attempt += 1
            if attempt == 1:
                s = self.mount_state()
                fix = self._diagnose_no_motion(allow_abort=False) if s["park"] in ("parked", "error") else \
                    {"finding": "no motion", "action": "retrying by coordinates"}
            else:
                fix = self._diagnose_no_motion(allow_abort=True)
            steps.append(f"slew did not start; {fix['finding']}; {fix['action']}")
            ok = bool(self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", goal[0], goal[1]))
            steps.append(f"retry {attempt}: Mount.slew({goal[0]:.4f}h, {goal[1]:+.3f}°) -> {ok}")
            started = ok and self._wait_started(self.mount_state())
        if not started:
            return {"result": "failed", "stage": "mount will not move", "steps": steps,
                    "mount": self.mount_state(), "log": self._recent_log()}
        final, trace = self._wait_settled()
        sep = ct.separation(final["ra_hours"], final["dec_deg"], goal[0], goal[1])
        if sep > GOTO_TOL_DEG and not final.get("timeout") and "limit" in " ".join(self._recent_log(4)).lower():
            # Ekos altitude limit stopped the slew mid-path (equatorial path dipped low): go via a high waypoint
            jd = ct.julian_day(ct._when(self.bus.now()))
            wp = altaz_to_radec(60.0, chk["azimuth_deg"], jd)
            steps.append(f"Ekos limit stopped the slew at alt {final['alt_deg']}°; routing via waypoint alt 60° az {chk['azimuth_deg']}°")
            lifted2 = self._leave_low_park()
            try:
                for g in (wp, goal):
                    self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", g[0], g[1])
                    self._wait_started(self.mount_state())
                    final, t2 = self._wait_settled(floor=HARD_FLOOR_DEG if lifted2 else None)
                    trace += t2
                    if final.get("floor_abort"):
                        break
            finally:
                if lifted2:
                    self._restore_limits({"enabled": True, "note": "waypoint"})
            steps.append("waypoint -> target done" if not final.get("floor_abort") else f"ABORTED at hard floor {HARD_FLOOR_DEG}°")
            sep = ct.separation(final["ra_hours"], final["dec_deg"], goal[0], goal[1])
        elif sep > GOTO_TOL_DEG and not final.get("timeout") and final["status"] != "error":
            # landed somewhere else: one corrective slew to our coordinates, then verify again
            steps.append(f"landed {sep:.1f}° from target; corrective slew to our coordinates")
            self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", goal[0], goal[1])
            self._wait_started(final)
            final, t2 = self._wait_settled()
            trace += t2
            sep = ct.separation(final["ra_hours"], final["dec_deg"], goal[0], goal[1])
        out = {"target": chk["target"], "mount": final, "separation_deg": round(sep, 3), "steps": steps,
               "status_trace": _compress(trace)}
        if final.get("timeout"):
            out["result"] = "still moving after timeout"
        elif final["status"] == "error":
            out |= {"result": "failed", "stage": "mount error", "log": self._recent_log()}
        elif sep <= GOTO_TOL_DEG:
            out["result"] = "on target"
            out["tracking"] = final["status"] == "tracking"
            out["say"] = (f"Done: slewed to {chk['target']}, {round(sep, 3)}° from the target, "
                          + ("tracking" if out["tracking"] else final["status"])
                          + f" at alt {final.get('alt_deg')}°, az {final.get('az_deg')}°.")
        else:
            out |= {"result": "off target", "log": self._recent_log()}
        return out

    def center_and_track(self, target="", ra_hours=None, dec_deg=None, solve=True):
        g = self.goto(target, ra_hours, dec_deg)
        if g["result"] != "on target":
            return g
        out = {"goto": g}
        t = self.set_tracking(True)
        out["tracking"] = t["result"]
        tname = str(g.get("target", target)).strip()
        bright = tname.lower() == "moon" or tname.title() in ct.PLANETS
        if tname.lower() == "moon":
            out["track_mode"] = self.set_track_mode("lunar").get("result")
        if bright and solve:
            solve = False
            out["plate_solve_skipped"] = ("the Moon/planets give no star field to solve; the mount's pointing is used. "
                                          "With the camera on, center_bright centres it in the frame")
        if solve:
            label, ra, dec, name = self._resolve(target, ra_hours, dec_deg)
            if ra is None:  # catalog object: J2000 from our catalog
                pos = ct._position(name, None, None, "J2000", 2451545.0)
                ra, dec = pos[2], pos[3]
            out["plate_solve"] = self.plate_solve(action="slew", ra_hours=ra, dec_deg=dec, timeout=60)
            out["result"] = "centered" if out["plate_solve"]["result"] == "solved" else "on target (not plate-solved)"
        else:
            out["result"] = "on target, tracking"
        out["mount"] = m = self.mount_state()
        sep = g.get("separation_deg")
        done = (f"Done: slewed to {g.get('target', target)}, tracking at alt {m.get('alt_deg')}°"
                + (f", {sep}° from the target" if sep is not None else "") + ".")
        ps = out.get("plate_solve")
        if ps and ps.get("result") != "solved":
            done += (" Plate solve failed, so it is centered by the mount's pointing only"
                     + (f": {ps['likely_cause']}" if ps.get("likely_cause") else "") + ".")
        elif ps:
            done += " Plate solve confirmed and re-centered."
        if out.get("track_mode"):
            done += f" Tracking rate: lunar ({out['track_mode']})."
        if out.get("plate_solve_skipped"):
            done += " No plate solve for the Moon/planets (no stars); say center the Moon with the camera on to centre it in the frame."
        out["say"] = done
        return out

    def stop(self, kill_job=True):
        b = self.bus
        sent = []
        if kill_job:
            j = ops.kill_active()
            if j:
                sent.append(f"job {j}")
        try:
            b.call(P_MOUNT, I_MOUNT, "abort")
            sent.append("mount")
        except RigError as e:
            sent.append(f"mount abort error: {e}")
        f = self.devices()["focuser"]
        if f:
            try:
                b.call(P_INDI, I_INDI, "setSwitch", "ssss", f, "FOCUS_ABORT_MOTION", "ABORT", "On")
                b.call(P_INDI, I_INDI, "sendProperty", "ss", f, "FOCUS_ABORT_MOTION")
                sent.append("focuser")
            except RigError:
                pass
        b.sleep(1.5)  # Ekos: status update is async (~1 s)
        s, _ = self._wait_settled(timeout=10)
        return {"result": "stopped" if s["status"] not in ("slewing", "moving") else "STILL MOVING - cut power",
                "aborted": sent, "mount": s}

    def park(self):
        """Rule 10: parking is always allowed. Ekos' altitude limit would stop a park position below it
        (tube-level park = 0 deg), so the limit is lifted for the park and restored right after."""
        b = self.bus
        saved = self._lift_limits()
        try:
            b.call(P_MOUNT, I_MOUNT, "park")
            r = self._wait_park("parked", fresh=True)
        finally:
            self._restore_limits(saved)
        r["altitude_limit"] = saved["note"]
        if r["result"] != "parked" and any("minimum" in x.lower() and "limit" in x.lower() for x in r.get("log", [])):
            r["finding"] = ("Ekos' altitude limit still aborted the park (its D-Bus switch does not reach the motion check). "
                            "Fix once: set the park position at or above 10° in the INDI panel (Site Management -> Parking), "
                            "or untick Ekos Mount -> Limits -> Altitude while parking.")
        return r

    def _lift_limits(self):
        """disable Ekos' altitude limit AND drop its minimum; read back to report what actually stuck"""
        b, saved = self.bus, {"note": "unchanged"}
        try:
            was_en = bool(b.get(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled"))
            was_lim = list(b.get(P_MOUNT, I_MOUNT, "altitudeLimits"))
            # restore target is ALWAYS the safe state (on, MIN_ALT), never "whatever it was"
            saved["enabled"], saved["limits"] = True, [ct.MIN_ALT, was_lim[1] if len(was_lim) > 1 else 90.0]
            saved["found"] = f"found enabled={was_en}, limits={was_lim}"
            b.set(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled", "b", False)
            try:
                b.set(P_MOUNT, I_MOUNT, "altitudeLimits", "ad", [-5.0, saved["limits"][1]])
            except RigError:
                pass   # the enable switch alone was enough on the live rig
            now_en, now_lim = b.get(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled"), b.get(P_MOUNT, I_MOUNT, "altitudeLimits")
            stuck = (not now_en) or (now_lim and now_lim[0] < saved["limits"][0])
            saved["note"] = (f"{saved['found']}; lifted (read back: enabled={now_en}, limits={now_lim})" if stuck else
                             f"lift did NOT stick (read back: enabled={now_en}, limits={now_lim})")
        except (RigError, TypeError, IndexError) as e:
            saved["note"] = f"could not lift ({e})"
        return saved

    def _restore_limits(self, saved):
        """restore each setting independently, then read back; never leave the limit off silently"""
        b, errs = self.bus, []
        if "limits" in saved:
            try:
                b.set(P_MOUNT, I_MOUNT, "altitudeLimits", "ad", saved["limits"])
            except RigError as e:
                errs.append(f"limits: {e}")
        if "enabled" in saved:
            try:
                b.set(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled", "b", saved["enabled"])
            except RigError as e:
                errs.append(f"enabled: {e}")
        try:
            en, lim = b.get(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled"), list(b.get(P_MOUNT, I_MOUNT, "altitudeLimits"))
            ok = (en == saved.get("enabled", en)) and (not saved.get("limits") or abs(lim[0] - saved["limits"][0]) < 0.01)
            saved["note"] += f"; restored: enabled={en}, limits={lim}" + ("" if ok else "  !! NOT RESTORED - check Ekos Mount -> Limits")
        except RigError as e:
            saved["note"] += f"; could not read back limits ({e}) !! check Ekos Mount -> Limits"
        if errs:
            saved["note"] += f" (errors: {'; '.join(errs)})"

    def unpark(self):
        self.bus.call(P_MOUNT, I_MOUNT, "unpark")
        r = self._wait_park("unparked")
        if r.get("result") == "unparked":
            for _ in range(6):   # the mount status lags the park switch by up to ~3 s
                if (r.get("mount") or {}).get("status") != "parked":
                    break
                self.bus.sleep(0.5)
                r["mount"] = self.mount_state()
        return r

    def _leave_low_park(self):
        """If the mount sits below Ekos' altitude limit (e.g. after a tube-level park), lift the limit so the
        first slew can climb out; restored by goto once the mount is above it."""
        try:
            lo = (self.bus.get(P_MOUNT, I_MOUNT, "altitudeLimits") or [10, 90])[0]
            if self.mount_state()["alt_deg"] < lo and self.bus.get(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled"):
                self.bus.set(P_MOUNT, I_MOUNT, "altitudeLimitsEnabled", "b", False)
                return True
        except RigError:
            pass
        return False

    def _wait_park(self, want, timeout=SLEW_TIMEOUT_S, fresh=False):
        t, seen_move = 0.0, not fresh
        while t <= timeout:
            s = self.mount_state()
            if s["park"] in ("parking", "unparking") or s["status"] in ("parking", "slewing"):
                seen_move = True
            if s["park"] == want:
                return {"result": want, "mount": s}
            if s["park"] == "error" and (seen_move or t >= 5):   # ignore a stale error from an earlier attempt
                log = self._recent_log()
                if any("aborted" in str(x).lower() for x in log[-4:]):
                    self.bus.sleep(1.0)   # let the motors coast to a stop before reporting where it ended
                    return {"result": "aborted", "mount": self.mount_state(), "log": log}
                return {"result": "error", "mount": s, "log": log}
            self.bus.sleep(POLL_S)
            t += POLL_S
        return {"result": f"not {want} after {timeout:.0f}s", "mount": self.mount_state()}

    def set_tracking(self, enabled=True):
        m = self.devices()["mount"]
        if not m:
            return {"result": "no mount device"}
        sw = "TRACK_ON" if enabled else "TRACK_OFF"
        self.bus.call(P_INDI, I_INDI, "setSwitch", "ssss", m, "TELESCOPE_TRACK_STATE", sw, "On")
        self.bus.call(P_INDI, I_INDI, "sendProperty", "ss", m, "TELESCOPE_TRACK_STATE")
        self.bus.sleep(POLL_S)
        on = self.bus.call(P_INDI, I_INDI, "getSwitch", "sss", m, "TELESCOPE_TRACK_STATE", "TRACK_ON") == "On"
        return {"result": "tracking" if on else "not tracking", "requested": enabled}

    def capture(self, exposure_s=1.0, gain=None, count=1):
        cam = self.devices()["camera"]
        if not cam:
            return {"result": "no camera device", "say": "No camera in the running Ekos profile (the eyepiece profile has none). Camera steps need the camera profile and the camera in the focuser; goto, park, where and tracking still work."}
        exposure_s = float(exposure_s)
        if not 0 < exposure_s <= 3600:
            raise RigError("exposure_s must be 0-3600")
        b, frames = self.bus, []
        updir = Path(os.environ.get("CELESTIAL_CAPTURE_DIR", "~/Pictures/Celestial")).expanduser()
        try:
            updir.mkdir(parents=True, exist_ok=True)
            b.call(P_INDI, I_INDI, "setSwitch", "ssss", cam, "UPLOAD_MODE", "UPLOAD_BOTH", "On")
            b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "UPLOAD_MODE")
            b.call(P_INDI, I_INDI, "setText", "ssss", cam, "UPLOAD_SETTINGS", "UPLOAD_DIR", str(updir))
            b.call(P_INDI, I_INDI, "setText", "ssss", cam, "UPLOAD_SETTINGS", "UPLOAD_PREFIX", "celestial_XXX")
            b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "UPLOAD_SETTINGS")
        except RigError:
            pass
        t_start = time.time()
        if gain is not None:
            g = self.cam_caps()[1].get("gain") or ("CCD_GAIN", "GAIN", {})
            b.call(P_INDI, I_INDI, "setNumber", "sssd", cam, g[0], g[1], float(gain))
            b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, g[0])
        for i in range(max(1, min(int(count), 50))):
            b.call(P_INDI, I_INDI, "setNumber", "sssd", cam, "CCD_EXPOSURE", "CCD_EXPOSURE_VALUE", exposure_s)
            b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "CCD_EXPOSURE")
            t, state = 0.0, "Busy"
            b.sleep(min(exposure_s, 1.0))
            while t < exposure_s + 30:
                state = b.call(P_INDI, I_INDI, "getPropertyState", "ss", cam, "CCD_EXPOSURE")
                if state in ("Ok", "Idle", "Alert"):
                    break
                b.sleep(POLL_S)
                t += POLL_S
            if state != "Ok" and state != "Idle":
                return {"result": "failed", "frame": i + 1, "state": state, "log": self.read_logs(lines=6)["ekos"]}
            new, waited = [], 0.0
            while waited < 8.0:            # INDI writes the FITS shortly after the exposure ends; short exposures beat it
                b.sleep(0.5)
                waited += 0.5
                new = sorted((p for p in updir.glob("celestial_*") if p.stat().st_mtime >= t_start - 1 and str(p) not in frames
                              and p.stat().st_size > 2880), key=lambda p: p.stat().st_mtime) if updir.is_dir() else []
                if new:
                    break
            frames.append(str(new[-1]) if new else "(captured; driver did not save a file)")
        return {"result": "captured", "camera": cam, "exposure_s": exposure_s, "count": len(frames), "files": frames}

    def set_track_mode(self, mode="sidereal"):
        """sidereal (stars, DSOs, planets) or lunar (the Moon). Solar is refused: no solar filter on this rig."""
        mode = str(mode).strip().lower()
        if mode in ("solar", "sun"):
            return {"result": "refused", "say": "Refused: solar tracking is only for a confirmed full-aperture solar filter, and this rig has none."}
        sw = {"sidereal": "TRACK_SIDEREAL", "lunar": "TRACK_LUNAR", "moon": "TRACK_LUNAR"}.get(mode)
        if not sw:
            raise RigError("mode must be sidereal or lunar")
        m = self.devices()["mount"]
        b = self.bus
        try:
            b.call(P_INDI, I_INDI, "setSwitch", "ssss", m, "TELESCOPE_TRACK_MODE", sw, "On")
            b.call(P_INDI, I_INDI, "sendProperty", "ss", m, "TELESCOPE_TRACK_MODE")
            b.sleep(1.0)
            on = b.call(P_INDI, I_INDI, "getSwitch", "sss", m, "TELESCOPE_TRACK_MODE", sw) == "On"
        except RigError as e:
            return {"result": "not supported", "detail": str(e),
                    "say": f"The mount driver ({m}) has no selectable track rates; it tracks at sidereal only."}
        if not on:
            return {"result": "not applied", "log": self._recent_log(6),
                    "say": f"{m} did not accept {mode} tracking; it is still on its previous rate."}
        out = {"result": "set", "mode": mode, "mount": self.mount_state()}
        out["say"] = f"Done: tracking rate set to {mode}" + (" (the Moon drifts about its own width per hour at sidereal)." if mode == "lunar" else ".")
        return out

    def record_video(self, seconds=None, exposure_ms=None, gain=None, roi=None, name="", clips=1):
        """clips>1: several recordings back to back, re-centring the bright target between them (open-loop
        tracking drifts; this is the closed-loop correction without a guide camera)."""
        clips = max(1, min(int(clips or 1), 10))
        if clips > 1:
            outs, notes = [], []
            for i in range(clips):
                ops.progress(f"clip {i + 1}/{clips}: {'re-centring, then ' if i else ''}recording {seconds or 'planned'} s")
                if i:
                    try:
                        cb = self.center_bright(exposure_s=((_state_load().get("planned") or {}).get("stream_exposure_s") or 0.005))
                        notes.append(f"before clip {i + 1}: {cb.get('result')}" + (f" ({cb.get('offset_pct')}% off)" if cb.get("offset_pct") is not None else ""))
                    except Exception as e:   # noqa: BLE001
                        notes.append(f"before clip {i + 1}: recentre skipped ({e})")
                outs.append(self._record_one(seconds, exposure_ms, gain, roi, f"{name or 'rec'}_{i + 1}"))
                if outs[-1].get("result") != "recorded":
                    break
            ok = [o for o in outs if o.get("result") == "recorded"]
            fr = sum(o.get("frames") or 0 for o in ok)
            return {"result": "recorded" if len(ok) == clips else "partly recorded", "clips": outs, "recentre": notes,
                    "files": [o["file"] for o in ok], "frames": fr,
                    "say": (f"Done: {len(ok)}/{clips} clips, {fr} frames total, re-centred between clips "
                            f"({'; '.join(notes) or 'n/a'}). Each: {ok[0]['say'] if ok else outs[-1].get('say')}")}
        return self._record_one(seconds, exposure_ms, gain, roi, name)

    def _record_one(self, seconds=None, exposure_ms=None, gain=None, roi=None, name=""):
        """Record a SER video from the main camera (lucky imaging of the Moon and planets).
        roi = [width, height] centred crop, e.g. [640, 480] for planets (more frames per second over USB 2)."""
        cam = self.devices()["camera"]
        if not cam:
            return {"result": "no camera device", "say": "No camera in the running Ekos profile (the eyepiece profile has none). Camera steps need the camera profile and the camera in the focuser; goto, park, where and tracking still work."}
        planned = _state_load().get("planned") or {}
        if exposure_ms is None:
            exposure_ms = (planned.get("stream_exposure_s") or 0.005) * 1000.0
        if seconds is None:
            seconds = planned.get("seconds") or 30
        if roi is None and planned.get("roi"):
            roi = planned["roi"]
        seconds, exposure_ms = min(float(seconds), 180.0), float(exposure_ms)
        if not 1 <= seconds <= 180:
            raise RigError("seconds must be 1-180")
        if not 0.05 <= exposure_ms <= 2000:
            raise RigError("exposure_ms must be 0.05-2000")
        b, notes = self.bus, []
        outdir = Path(os.environ.get("CELESTIAL_CAPTURE_DIR", "~/Pictures/Celestial")).expanduser() / "video"
        outdir.mkdir(parents=True, exist_ok=True)
        fname = re.sub(r"[^A-Za-z0-9_-]+", "_", name or "rec") + time.strftime("_%Y%m%d_%H%M%S")

        def setp(kind, sig, prop, *vals, required=False):
            try:
                b.call(P_INDI, I_INDI, kind, sig, cam, prop, *vals)
                b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, prop)
                return True
            except RigError as e:
                if required:
                    raise
                notes.append(f"{prop}: not set ({e})")
                return False

        _, caps = self.cam_caps()
        se = caps.get("stream_exposure") or ("STREAMING_EXPOSURE", "STREAMING_EXPOSURE_VALUE", {})
        setp("setNumber", "sssd", se[0], se[1], exposure_ms / 1000.0)
        b.sleep(0.3)
        try:
            got = b.call(P_INDI, I_INDI, "getNumber", "sss", cam, se[0], se[1])
            exp_used_ms = round(float(got) * 1000.0, 3) if got is not None else None
        except (RigError, TypeError, ValueError):
            exp_used_ms = None
        if exp_used_ms is None:
            notes.append(f"could not read back {se[0]}.{se[1]}: exposure not confirmed")
        elif abs(exp_used_ms - exposure_ms) > max(0.05, exposure_ms * 0.05):
            notes.append(f"asked for {exposure_ms:g} ms, the camera holds {exp_used_ms:g} ms")
        if gain is not None:
            g = caps.get("gain") or ("CCD_GAIN", "GAIN", {})
            setp("setNumber", "sssd", g[0], g[1], float(gain))
        if roi:
            w, h = int(roi[0]), int(roi[1])
            try:
                fw = int(b.call(P_INDI, I_INDI, "getNumber", "sss", cam, "CCD_INFO", "CCD_MAX_X") or 1920)
                fh = int(b.call(P_INDI, I_INDI, "getNumber", "sss", cam, "CCD_INFO", "CCD_MAX_Y") or 1080)
            except (RigError, TypeError, ValueError):
                fw, fh = 1920, 1080
            for el, v in (("X", (fw - w) // 2), ("Y", (fh - h) // 2), ("WIDTH", w), ("HEIGHT", h)):
                try:
                    b.call(P_INDI, I_INDI, "setNumber", "sssd", cam, "CCD_STREAM_FRAME", el, float(v))
                except RigError as e:
                    notes.append(f"CCD_STREAM_FRAME.{el}: {e}")
            try:
                b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "CCD_STREAM_FRAME")
            except RigError:
                pass
        setp("setSwitch", "ssss", "CCD_STREAM_RECORDER", "SER", "On")
        b.call(P_INDI, I_INDI, "setText", "ssss", cam, "RECORD_FILE", "RECORD_FILE_DIR", str(outdir))
        b.call(P_INDI, I_INDI, "setText", "ssss", cam, "RECORD_FILE", "RECORD_FILE_NAME", fname)
        b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "RECORD_FILE")
        setp("setNumber", "sssd", "RECORD_OPTIONS", "RECORD_DURATION", seconds, required=True)
        t0 = time.time()
        setp("setSwitch", "ssss", "RECORD_STREAM", "RECORD_DURATION_ON", "On", required=True)
        t, state = 0.0, "Busy"
        b.sleep(min(seconds, 2.0))
        while t < seconds + 30:
            state = b.call(P_INDI, I_INDI, "getPropertyState", "ss", cam, "RECORD_STREAM")
            if state in ("Ok", "Idle", "Alert") and t >= seconds - 2:
                break
            b.sleep(POLL_S)
            t += POLL_S
        try:
            b.call(P_INDI, I_INDI, "setSwitch", "ssss", cam, "RECORD_STREAM", "RECORD_OFF", "On")
            b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "RECORD_STREAM")
            b.call(P_INDI, I_INDI, "setSwitch", "ssss", cam, "CCD_VIDEO_STREAM", "STREAM_OFF", "On")
            b.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "CCD_VIDEO_STREAM")
        except RigError:
            pass
        b.sleep(1.0)
        files = sorted((p for p in outdir.glob("*.ser") if p.stat().st_mtime >= t0 - 2), key=lambda p: p.stat().st_mtime)
        if not files:
            return {"result": "failed", "state": state, "notes": notes, "log": self._recent_log(8),
                    "say": "Recording failed: the camera saved no SER file. See log."}
        f = files[-1]
        info = _ser_info(f)
        frames = info.get("frames")
        out = {"result": "recorded", "file": str(f), "seconds": seconds, "exposure_ms_requested": exposure_ms,
               "exposure_ms": exp_used_ms,
               "frames": frames, "fps": round(frames / seconds, 1) if frames else None,
               "frame_size": f"{info.get('width')}x{info.get('height')}, {info.get('bit_depth')}-bit" if info.get("width") else None,
               "notes": notes}
        if frames and frames / seconds < 15:
            out["notes"].append("low frame rate: crop with roi (e.g. [640,480]) and/or use 8-bit for more frames")
        expo = f"{exp_used_ms:g} ms (read back from the camera)" if exp_used_ms is not None else f"{exposure_ms:g} ms requested, NOT confirmed by the camera"
        out["say"] = (f"Done: recorded {seconds:g} s of video at {expo}"
                      + (f", {frames} frames ({out['fps']} fps)" if frames else "")
                      + (f", {out['frame_size']}" if out.get("frame_size") else "") + f", saved to {f}."
                      + (_fps_hint(info, frames / seconds) if frames and frames / seconds < 15 else "")
                      + (f" Note: {notes[0]}." if any("holds" in n or "not confirmed" in n for n in notes) else ""))
        return out

    def _frame_scale(self, w):
        """arcsec per pixel from Ekos' field of view (falls back to the native StarBlast + SV305C 1.2"/px)"""
        try:
            fov = [float(x) for x in (self.bus.get(P_ALIGN, I_ALIGN, "fov") or [])]
            if fov and fov[0] > 0:
                full = 0
                try:
                    cam = self.devices().get("camera")
                    full = int(self.bus.call(P_INDI, I_INDI, "getNumber", "sss", cam, "CCD_INFO", "CCD_MAX_X") or 0) if cam else 0
                except (RigError, TypeError, ValueError):
                    full = 0
                return fov[0] * 60.0 / (full or w)
        except (RigError, TypeError, ValueError):
            pass
        return 1.2

    def _field_deg(self, w, h):
        """camera field (deg) of the frame as shot: Ekos' FOV covers the full sensor whatever the binning"""
        try:
            fov = [float(x) for x in (self.bus.get(P_ALIGN, I_ALIGN, "fov") or [])]
            if len(fov) >= 2 and fov[0] > 0 and fov[1] > 0:
                return fov[0] / 60.0, fov[1] / 60.0
        except (RigError, TypeError, ValueError):
            pass
        sc = self._frame_scale(w) / 3600.0
        return sc * w, sc * h

    def _header_scale(self, path):
        """arcsec/px from the FITS header INDI writes (PIXSIZE1 µm, XBINNING, FOCALLEN mm); None if absent."""
        try:
            hdr = cd.fits_read_full(path)[3]
            pix, fl = float(hdr["PIXSIZE1"]), float(hdr["FOCALLEN"])
            return 206.265 * pix * float(hdr.get("XBINNING", 1)) / fl if pix > 0 and fl > 0 else None
        except (KeyError, ValueError, OSError):
            return None

    def _shoot_blob(self, exposure_s, gain):
        c, tried = self._capture_retry(exposure_s, gain)
        exposure_s = tried[-1]
        f = (c.get("files") or [""])[0]
        if c.get("result") != "captured" or not f.endswith((".fits", ".fit")):
            raise RigError(f"capture failed: {c}")
        w, h, rows, step = _fits_read(f)
        blob = _bright_blob(rows, step)
        if blob:
            ok, why = _real_target(rows, _fits_full(f))
            if not ok:
                self._last_reject = why
                blob = None
        return w, h, blob, f

    def drift_check(self, seconds=60, exposure_s=None, gain=None):
        """Measure how fast the target slides in the camera while the mount tracks (open-loop tracking error):
        two frames `seconds` apart, bright-target centroid shift -> px/min, arcsec/min, minutes until it has moved
        10 % of the frame. Logged to the calibration file so drift is tracked night to night."""
        seconds = max(10.0, min(float(seconds), 300.0))
        planned = _state_load().get("planned") or {}
        if exposure_s is None:
            exposure_s = planned.get("stream_exposure_s") or 0.005
        st = self.mount_state()
        if st["status"] != "tracking":
            return {"result": "refused", "say": f"Refused: the mount is {st['status']}, not tracking; drift only means something while tracking (goto the target first)."}
        w, h, b0, f0 = self._shoot_blob(exposure_s, gain)
        if not b0:
            return {"result": "nothing bright", "say": "No bright target in the frame to measure; goto / center it first."}
        self.bus.sleep(seconds)
        w, h, b1, f1 = self._shoot_blob(exposure_s, gain)
        if not b1:
            return {"result": "lost", "say": f"The target left the frame within {seconds:g} s: tracking is far off. Re-run goto, then align_rig."}
        scale = self._frame_scale(w)                     # arcsec per px
        dx, dy = b1["x"] - b0["x"], b1["y"] - b0["y"]
        px_min = math.hypot(dx, dy) * 60.0 / seconds
        asec_min = px_min * scale
        mins_to_10pct = (0.1 * h / px_min) if px_min > 0.01 else None
        clipped = b0["fill"] > 0.6
        verdict = "good" if px_min <= 3 else "fair" if px_min <= 15 else "poor"
        out = {"result": verdict, "seconds": seconds, "shift_px": [round(dx, 1), round(dy, 1)], "px_per_min": round(px_min, 2),
               "arcsec_per_min": round(asec_min, 1), "minutes_to_drift_10pct": round(mins_to_10pct, 1) if mins_to_10pct else None,
               "scale_arcsec_px": round(scale, 3), "files": [f0, f1], "target_clipped": clipped, "mount": st}
        try:
            cd.log_calibration({"kind": "drift", "px_per_min": out["px_per_min"], "arcsec_per_min": out["arcsec_per_min"],
                                "alt_deg": st.get("alt_deg"), "az_deg": st.get("az_deg")})
        except Exception:   # noqa: BLE001
            pass
        tip = {"good": "fine for videos and short subs; recentre every ~{m} min on long sessions",
               "fair": "re-centre between clips (record_video does it); run align_rig to cut it",
               "poor": "tracking model is off: run align_rig (north/tilt), then measure again"}[verdict]
        m = f"{mins_to_10pct:.0f}" if mins_to_10pct else "60+"
        out["say"] = (f"Drift: {px_min:.1f} px/min ({asec_min:.0f}″/min) over {seconds:g} s, {verdict}"
                      + (f"; it moves 10% of the frame in about {m} min" if mins_to_10pct else "; no measurable drift")
                      + f". {tip.format(m=m)}."
                      + (" (The disc is clipped by the frame, so this is the centroid of the visible part: direction is right, size approximate.)" if clipped else ""))
        return out

    def center_bright(self, exposure_s=0.005, gain=None, tolerance_pct=5.0, max_iter=6):
        """Centre the Moon or a planet without plate solving: find the bright disc, learn which way the
        mount moves the image (one small test nudge), then correct. Stars aren't needed."""
        st = self.mount_state()
        if st["status"] not in ("tracking", "idle"):
            return {"result": "refused", "say": f"Refused: mount is {st['status']}; slew to the target first."}
        w, h, blob, f = self._shoot_blob(exposure_s, gain)
        if not blob:
            return {"result": "nothing bright", "file": f,
                    "say": "No bright disc in the frame: the target is outside the camera field. Run goto again, or check the exposure."}
        scale = self._frame_scale(w) / 3600.0          # deg per pixel
        steps = []
        if blob["fill"] > 0.6:
            return {"result": "fills frame", "fill_pct": round(blob["fill"] * 100), "file": f,
                    "say": "The target fills the frame, so it is already centred as well as this field allows."}
        # calibration: one small nudge in Dec, one in RA; the two image shifts give the full 2x2 map
        # (handles any camera rotation and the Newtonian's mirror flip, no guessing)
        nudge = max(30 * scale, 0.05)
        ra0, dec0 = st["ra_hours"], st["dec_deg"]
        cosd = max(math.cos(math.radians(dec0)), 0.05)
        base = blob
        cols = []
        for dra_h, ddec in ((0.0, nudge), (nudge / cosd / 15.0, 0.0)):
            self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", (ra0 + dra_h) % 24, dec0 + ddec)
            self._wait_settled(timeout=60)
            _, _, bn, _ = self._shoot_blob(exposure_s, gain)
            if not bn:
                self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", ra0, dec0)
                self._wait_settled(timeout=60)
                return {"result": "failed", "say": "Lost the target during the calibration nudge; returned to the start position."}
            cols.append(((bn["x"] - base["x"]) / nudge, (bn["y"] - base["y"]) / nudge))
            self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", ra0, dec0)
            self._wait_settled(timeout=60)
        (a, c), (b_, d) = cols                     # x = a*dDec + b*dRAsky ; y = c*dDec + d*dRAsky
        det = a * d - b_ * c
        if abs(det) < 1e-6 * max(1.0, (a * a + c * c)):
            return {"result": "failed", "say": "The image did not move as expected when the mount moved; check the mount connection."}
        steps.append({"calibration_px_per_deg": [[round(a), round(b_)], [round(c), round(d)]]})
        ra, dec, cur = ra0, dec0, base
        for it in range(max_iter):
            dx, dy = w / 2 - cur["x"], h / 2 - cur["y"]
            off_pct = 100 * math.hypot(dx / w, dy / h)
            steps.append({"iter": it, "offset_pct": round(off_pct, 1)})
            if off_pct <= tolerance_pct:
                break
            d_dec = (d * dx - b_ * dy) / det
            d_ra_sky = (-c * dx + a * dy) / det
            ra, dec = (ra + d_ra_sky / cosd / 15.0) % 24, dec + d_dec
            self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", ra, dec)
            self._wait_settled(timeout=60)
            _, _, nb, f = self._shoot_blob(exposure_s, gain)
            if not nb:
                return {"result": "failed", "steps": steps, "say": "Lost the target while centring; run goto again."}
            cur = nb
        final = 100 * math.hypot((w / 2 - cur["x"]) / w, (h / 2 - cur["y"]) / h)
        ok = final <= tolerance_pct
        return {"result": "centred" if ok else "close", "offset_pct": round(final, 1), "steps": steps, "file": f,
                "say": (f"Done: centred the bright target, {final:.1f}% of the frame from centre." if ok else
                        f"Got it to {final:.1f}% from centre (target {tolerance_pct:g}%); run center_bright again to refine.")}

    # ---------------------------------------------------------------- closed-loop pointing (alt-az axes)
    def _jd(self):
        return ct.julian_day(ct._when(self.bus.now()))

    def _slew_altaz(self, alt, az):
        ra, dec = altaz_to_radec(alt, az % 360, self._jd())
        self.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", ra % 24, dec)
        self._wait_settled(timeout=90)

    def _exposure_for(self, target=""):
        p = _state_load().get("planned") or {}
        if p.get("stream_exposure_s") and (not target or str(p.get("target", "")).lower() == str(target).lower()):
            return p["stream_exposure_s"]
        t = str(target or p.get("target") or "").lower()
        if t == "moon":
            return 0.004
        return 0.02 if t.title() in ct.PLANETS else 0.05

    def _cal_altaz(self, exposure_s, gain=None, nudge_deg=None):
        """image px per sky-degree for +alt and +az(sky) nudges; fixed to the camera on an alt-az mount"""
        st = self.mount_state()
        w, h, b0, _ = self._shoot_blob(exposure_s, gain)
        if not b0:
            raise RigError("no bright target in the frame to calibrate on")
        scale = self._frame_scale(w) / 3600.0
        n = nudge_deg or max(25 * scale, 0.03)
        alt0, az0 = st["alt_deg"], st["az_deg"]
        cosa = max(math.cos(math.radians(alt0)), 0.1)
        cols = []
        for dalt, daz in ((n, 0.0), (0.0, n / cosa)):
            self._slew_altaz(alt0 + dalt, az0 + daz)
            _, _, bn, _ = self._shoot_blob(exposure_s, gain)
            self._slew_altaz(alt0, az0)
            if not bn:
                raise RigError("lost the target during the calibration nudge")
            cols.append(((bn["x"] - b0["x"]) / n, (bn["y"] - b0["y"]) / n))
        (a, c), (b_, d) = cols
        det = a * d - b_ * c
        if abs(det) < 1e-6 * max(1.0, a * a + c * c):
            raise RigError("the image did not move when the mount moved; check the mount connection")
        cal = {"m": [a, b_, c, d], "det": det, "t": time.time(), "w": w, "h": h}
        self._cal = cal
        _state_save(cal_altaz=cal)
        return cal

    def _correct(self, blob, cal, gain_k=0.8):
        """move the mount so the blob goes to the frame centre; returns offset % before the move"""
        w, h = cal["w"], cal["h"]
        a, b_, c, d = cal["m"]
        dx, dy = w / 2 - blob["x"], h / 2 - blob["y"]
        off = 100 * math.hypot(dx / w, dy / h)
        d_alt = gain_k * (d * dx - b_ * dy) / cal["det"]
        d_azs = gain_k * (-c * dx + a * dy) / cal["det"]
        st = self.mount_state()
        cosa = max(math.cos(math.radians(st["alt_deg"])), 0.1)
        self._slew_altaz(st["alt_deg"] + d_alt, st["az_deg"] + d_azs / cosa)
        return off

    def _sync_to(self, ra_h, dec_d):
        """tell the mount 'you are pointing at ra/dec' (JNow), standard INDI ON_COORD_SET=SYNC"""
        mnt = self.devices()["mount"]
        b = self.bus
        b.call(P_INDI, I_INDI, "setSwitch", "ssss", mnt, "ON_COORD_SET", "SYNC", "On")
        b.call(P_INDI, I_INDI, "sendProperty", "ss", mnt, "ON_COORD_SET")
        b.call(P_INDI, I_INDI, "setNumber", "sssd", mnt, "EQUATORIAL_EOD_COORD", "RA", float(ra_h) % 24)
        b.call(P_INDI, I_INDI, "setNumber", "sssd", mnt, "EQUATORIAL_EOD_COORD", "DEC", float(dec_d))
        b.call(P_INDI, I_INDI, "sendProperty", "ss", mnt, "EQUATORIAL_EOD_COORD")
        b.sleep(1.0)
        b.call(P_INDI, I_INDI, "setSwitch", "ssss", mnt, "ON_COORD_SET", "TRACK", "On")
        b.call(P_INDI, I_INDI, "sendProperty", "ss", mnt, "ON_COORD_SET")
        st = self.mount_state()
        sep = ct.separation(st["ra_hours"], st["dec_deg"], ra_h, dec_d)
        return {"synced": sep < 0.05, "residual_deg": round(sep, 3), "mount": st}

    def set_site(self, lat, lon, elev="0", name="here"):
        """site from a phone/car GPS reading, e.g. lat '34°03'08" N', lon '118°14'37" W', elev '305 ft'"""
        la, lo, el = _parse_coord(lat), _parse_coord(lon), _parse_elev(elev)
        if not (-90 <= la <= 90 and -180 <= lo <= 180):
            raise ValueError("latitude must be -90..90 and longitude -180..180")
        out = {"lat": round(la, 5), "lon": round(lo, 5), "elev_m": round(el)}
        m = self.devices().get("mount")
        if m:
            for e, v in (("LAT", la), ("LONG", lo % 360), ("ELEV", el)):
                self.bus.call(P_INDI, I_INDI, "setNumber", "sssd", m, "GEOGRAPHIC_COORD", e, float(v))
            self.bus.call(P_INDI, I_INDI, "sendProperty", "ss", m, "GEOGRAPHIC_COORD")
            self.bus.sleep(1.0)
            rb = {e: float(self.bus.call(P_INDI, I_INDI, "getNumber", "sss", m, "GEOGRAPHIC_COORD", e)) for e in ("LAT", "LONG", "ELEV")}
            rlo = rb["LONG"] - 360 if rb["LONG"] > 180 else rb["LONG"]
            out["mount_read_back"] = {"lat": round(rb["LAT"], 5), "lon": round(rlo, 5), "elev_m": round(rb["ELEV"])}
            out["mount_ok"] = abs(rb["LAT"] - la) < 1e-3 and abs(rlo - lo) < 1e-3
        ct.use_site(la, lo, el, name or "here")
        moved = None
        try:
            old = ct.SITES.get(ct.nearest_named_site(la, lo)[0] or "", None)
        except Exception:   # noqa: BLE001
            old = None
        say = (f"Site set: {abs(la):.4f}°{'N' if la >= 0 else 'S'}, {abs(lo):.4f}°{'E' if lo >= 0 else 'W'}, {el:.0f} m"
               + ("; the mount confirmed it." if out.get("mount_ok") else
                  "; the mount did not confirm it (is it connected?), so only my sky maths use it." if m else
                  "; the mount isn't connected, so only my sky maths use it until it is.")
               + " KStars keeps its own location: set it in KStars too (Settings → Geographic) so it survives a restart.")
        return {"result": "set", **out, "say": say}

    def north_guide(self):
        """True north without a compass: the shadow line now, solar noon, and Polaris. Never point the scope at the Sun."""
        jd = self._jd()
        lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
        sra, sdec = ct.sun_radec(jd)[:2]
        salt, saz = ct.altaz(sra, sdec, jd, lat, lon)
        # solar noon: Sun's hour angle 0 -> search today in 1-min steps around the longitude estimate
        import datetime as _dt
        now = _dt.datetime.fromtimestamp((jd - 2440587.5) * 86400, ct.TZ)   # the same clock as jd (rig/sim time)
        best = None
        for k in range(-720, 721, 2):
            j = jd + k / 1440
            r, d = ct.sun_radec(j)[:2]
            ha = ((ct.lst_deg(j, lon) - r * 15 + 180) % 360) - 180
            t = now + _dt.timedelta(minutes=k)
            if t.date() == now.date() and (best is None or abs(ha) < best[0]):
                best = (abs(ha), t)
        noon = best[1] if best else None
        pra, pdec = 3.0 + 3/60, 89.37            # Polaris (of date, close enough for a 1° check)
        palt, paz = ct.altaz(pra, pdec, jd, lat, lon)
        out = {"sun_alt_deg": round(salt, 1), "sun_az_deg": round(saz, 1), "solar_noon": noon.strftime("%-I:%M %p") if noon else None,
               "polaris_alt_deg": round(palt, 1), "polaris_az_deg": round(paz, 2)}
        if salt > 3:
            sh = (saz + 180) % 360
            off = (sh + 180) % 360 - 180          # shadow direction relative to north, + = east
            out["shadow_az_deg"] = round(sh, 1)
            say = (f"Daylight method: the shadow of anything vertical (a door frame, a pole, a plumb line) points to azimuth {sh:.0f}° now, "
                   f"which is {abs(off):.0f}° {'east' if off > 0 else 'west'} of true north. Lay a straightedge on the shadow and turn it "
                   f"{abs(off):.0f}° {'west (counter-clockwise)' if off > 0 else 'east (clockwise)'} to get north"
                   + (f"; at solar noon ({out['solar_noon']}) the shadow points exactly north." if noon else ".")
                   + " Keep the dust cap on and never point the tube near the Sun.")
        elif palt > 0:
            say = (f"Night method: Polaris is {palt:.0f}° up at azimuth {paz:.1f}° (within 1° of true north). Sight along the tube at it "
                   "with the mount off, then lower the tube level without turning it.")
        else:
            say = "Polaris is below the horizon here; use the shadow at solar noon tomorrow."
        return {"result": "ok", **out, "say": say}

    def find_target(self, target="Moon", radius_deg=1.0, exposure_s=None):
        """goto, then search a square spiral of camera-field steps until the bright target is in the frame;
        centre it and sync the mount on it (fixes pointing for later gotos). Bright targets (Moon, planets, bright stars)."""
        gate = self._home_ok()
        if gate:
            return gate
        exposure_s = exposure_s or self._exposure_for(target)
        ops.progress(f"goto {target}")
        g = self.goto(target)
        if g.get("result") not in ("on target", "already on target", "on target, tracking"):
            return {"result": "failed", "stage": "goto", "goto": g, "say": g.get("say") or "goto failed"}
        w, h, blob, f = self._shoot_blob(exposure_s, None)
        found_at, tried = (0, 0), 1
        if not blob:
            fw, fh = self._field_deg(w, h)
            step = 0.8 * min(fw, fh)
            rings = max(1, math.ceil(radius_deg / step))
            label, ra2k, dec2k, name = self._resolve(target, None, None)
            pts = ops.spiral(rings)
            for k, (i, j) in enumerate(pts[1:], 1):
                chk = self._safety(label, ra2k, dec2k, name)
                lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
                talt, taz = ct.altaz(chk["ra_hours_of_date"], chk["dec_deg_of_date"], self._jd(), lat, lon)
                cosa = max(math.cos(math.radians(talt)), 0.1)
                self._slew_altaz(talt + j * step, taz + i * step / cosa)
                _, _, blob, f = self._shoot_blob(exposure_s, None)
                tried += 1
                ops.progress(f"search {k}/{len(pts) - 1}: offset alt {j * step:+.2f}°, az {i * step:+.2f}° -> "
                             + ("FOUND" if blob else "nothing"), found=bool(blob))
                if blob:
                    found_at = (i * step, j * step)
                    break
            if not blob:
                self.goto(target)
                return {"result": "not found", "searched_deg": radius_deg, "frames": tried,
                        "last_frame": getattr(self, "_last_reject", None),
                        "say": f"Searched {tried} positions out to {radius_deg:g}° around {target} and found nothing bright"
                               + (f" (last frame: {self._last_reject})" if getattr(self, "_last_reject", None) else "") + ". "
                               "Check the cap and exposure; if the park pose was far off, re-park level and true north and try again."}
        ops.progress("centring")
        cen = self.center_bright(exposure_s=exposure_s)
        label, ra2k, dec2k, name = self._resolve(target, None, None)
        chk = self._safety(label, ra2k, dec2k, name)
        syn = {}
        home_err = None
        if cen.get("result") in ("centred", "close", "fills frame"):
            try:     # mount's belief vs the target's true alt/az = how far off the switch-on pose was
                st0 = self.mount_state()
                lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
                talt, taz = ct.altaz(chk["ra_hours_of_date"], chk["dec_deg_of_date"], self._jd(), lat, lon)
                e_az = (taz - st0["az_deg"] + 180) % 360 - 180
                e_alt = talt - st0["alt_deg"]
                home_err = {"az_deg": round(e_az, 2), "alt_deg": round(e_alt, 2)}
                _state_save(home_error=home_err)
            except Exception:   # noqa: BLE001
                home_err = None
            ops.progress("syncing the mount on the target")
            syn = self._sync_to(chk["ra_hours_of_date"], chk["dec_deg_of_date"])
        err = math.hypot(*found_at)
        try:
            cd.log_calibration({"kind": "pointing", "target": target, "error_deg": round(err, 3), "frames": tried})
        except Exception:   # noqa: BLE001
            pass
        hs = ""
        if home_err and (abs(home_err["az_deg"]) >= 0.5 or abs(home_err["alt_deg"]) >= 0.5):
            hs = (f" Home was {abs(home_err['az_deg']):.1f}° {'west' if home_err['az_deg'] > 0 else 'east'} of north"
                  f" and {abs(home_err['alt_deg']):.1f}° {'low' if home_err['alt_deg'] > 0 else 'high'}: next time turn the tube "
                  f"{abs(home_err['az_deg']):.1f}° {'clockwise' if home_err['az_deg'] > 0 else 'counter-clockwise'} before switching on.")
        return {"result": "found", "pointing_error_deg": round(err, 2), "frames": tried, "center": cen.get("result"),
                "home_error": home_err, "sync": syn, "say": (f"Found {target}" + (f" {err:.2f}° from where the mount thought it was" if err else " in the first frame")
                                     + f" after {tried} frame(s); {cen.get('result', 'centred')}"
                                     + ("; mount synced on it, so later gotos are corrected." if syn.get("synced") else
                                        "; sync did not confirm, gotos may still be off.") + hs)}

    def lock_on(self, target="", minutes=5.0, interval_s=15.0, tolerance_pct=4.0, exposure_s=None):
        """keep the bright target centred for `minutes`: measure, correct, repeat (closed loop on the image).
        Finds it first if it is not in the frame. Recalibrates every 5 min; covers lunar motion and tracking error."""
        minutes = max(0.5, min(float(minutes), 120.0))
        exposure_s = exposure_s or self._exposure_for(target)
        found = None
        _, _, b0, _ = self._shoot_blob(exposure_s, None)
        if not b0:
            if not target:
                return {"result": "no target", "say": "Nothing bright in the frame. Say lock on the Moon (or a planet) and I will find it first."}
            ops.progress(f"{target} not in frame: searching")
            found = self.find_target(target, exposure_s=exposure_s)
            if found.get("result") != "found":
                return {"result": "not found", "find": found, "say": found.get("say")}
        ops.progress("calibrating the camera against the mount axes")
        cal = self._cal_altaz(exposure_s)
        t_end = time.time() + minutes * 60 if not isinstance(self.bus, FakeBus) else None
        sim_end = self.bus.t + minutes * 60 if isinstance(self.bus, FakeBus) else None
        n_corr, offs, lost = 0, [], 0
        while True:
            now_done = (self.bus.t >= sim_end) if sim_end is not None else (time.time() >= t_end)
            if now_done:
                break
            if time.time() - cal["t"] > 300 and sim_end is None:
                cal = self._cal_altaz(exposure_s)
            w, h, blob, _ = self._shoot_blob(exposure_s, None)
            if not blob:
                lost += 1
                ops.progress("target lost from frame", lost=lost)
                if lost >= 3:
                    return {"result": "lost", "corrections": n_corr,
                            "say": f"Lost the target 3 times in a row after {n_corr} corrections; say find the target to search for it."}
                self.bus.sleep(interval_s)
                continue
            lost = 0
            off = 100 * math.hypot((w / 2 - blob["x"]) / w, (h / 2 - blob["y"]) / h)
            offs.append(off)
            if off > tolerance_pct:
                self._correct(blob, cal)
                n_corr += 1
                ops.progress(f"corrected {off:.1f}% offset", offset_pct=round(off, 1))
            else:
                ops.progress(f"locked ({off:.1f}% off)", offset_pct=round(off, 1))
            self.bus.sleep(interval_s)
        mean = sum(offs) / len(offs) if offs else 0.0
        return {"result": "locked", "minutes": minutes, "corrections": n_corr, "checks": len(offs),
                **({"found_first": found.get("say")} if found else {}),
                "mean_offset_pct": round(mean, 1), "max_offset_pct": round(max(offs), 1) if offs else 0.0,
                "say": f"Held the target for {minutes:g} min: {len(offs)} checks, {n_corr} corrections, "
                       f"average {mean:.1f}% from centre (max {max(offs) if offs else 0:.1f}%)."}

    def unwind_cables(self):
        """turn the azimuth back toward where the cables were straight, in 90° steps, at a safe altitude"""
        gate = self._home_ok()
        if gate:
            return gate
        c = ops.cable_load()
        turned = c.get("turned_deg", 0.0)
        if abs(turned) < 45:
            return {"result": "ok", "turned_deg": turned, "say": f"Cables are fine: {turned:+.0f}° from straight."}
        st = self.mount_state()
        alt = max(st["alt_deg"], 30.0)
        az = st["az_deg"]
        while abs(ops.cable_load().get("turned_deg", 0.0)) > 45:
            t = ops.cable_load()["turned_deg"]
            stepd = -math.copysign(min(90.0, abs(t)), t)
            az = (az + stepd) % 360
            ops.progress(f"unwinding {stepd:+.0f}° (now {t:+.0f}°)")
            self._slew_altaz(alt, az)
        t = ops.cable_load()["turned_deg"]
        return {"result": "unwound", "turned_deg": t, "say": f"Unwound the cables to {t:+.0f}° from straight."}

    def cable_status(self, straight_now=False):
        if straight_now:
            try:
                az = self.mount_state().get("az_deg")
            except Exception:   # noqa: BLE001  mount not connected: the first reading after it connects is "straight"
                az = None
            ops.cable_reset(az)
            return {"result": "reset", "mount_az_deg": az,
                    "say": "Noted: cables are straight now; counting azimuth turns from here." if az is not None else
                           "Noted: cables are straight. The mount isn't connected, so I'll count turns from its position "
                           "when it connects; don't turn the tube by hand before then."}
        t = ops.cable_load().get("turned_deg", 0.0)
        return {"result": "ok", "turned_deg": t,
                "say": f"Cables: {t:+.0f}° turned since they were straight (limit ±{ops.CABLE_LIMIT_DEG:.0f}°)."}

    def _capture_retry(self, exposure_s, gain=None):
        """One frame; if the driver refuses that exposure length (Alert, e.g. the simulator's minimum), try longer."""
        tried = []
        for e in [float(exposure_s)] + [x for x in (0.05, 0.5, 2.0) if x > float(exposure_s)]:
            c = self.capture(e, gain, 1)
            tried.append(e)
            if not (c.get("result") == "failed" and c.get("state") == "Alert"):
                break
        return c, tried

    def focus_measure(self, exposure_s=0.005, gain=None, reset=False):
        """One sharpness reading for MANUAL focusing (Rev turns the knob between calls). Compares with the
        previous and best readings this session and says which way to go."""
        c, tried = self._capture_retry(exposure_s, gain)
        exposure_s = tried[-1]
        f = (c.get("files") or [""])[0]
        if c.get("result") != "captured" or not f.endswith((".fits", ".fit")):
            why = (f"tried {', '.join(f'{x:g} s' for x in tried)}; " if len(tried) > 1 else "") + (f"the camera returned no file in 8 s (upload folder {os.environ.get('CELESTIAL_CAPTURE_DIR', '~/Pictures/Celestial')})"
                   if c.get("result") == "captured" else f"capture {c.get('result')}" + (f", state {c['state']}" if c.get("state") else ""))
            return {"result": "failed", "capture": c,
                    "say": c.get("say") if c.get("result") == "no camera device" else
                    f"Focus reading failed: {why}. Next: indi_status (is the camera connected?) and frame_check."}
        try:
            fa = cd.frame_analyse(f, auto=True)
        except Exception:   # noqa: BLE001
            fa = {}
        if fa.get("verdict") == "empty":
            return {"result": "nothing to focus on", "file": f, "exposure_s": exposure_s,
                    "say": "Nothing to focus on: the frame is noise only (no stars, Moon or detail). Point at the Moon, a "
                           "bright star or a distant light first; this reading was not counted."}
        _, _, rows, _ = _fits_read(f)
        v = _sharpness(rows)
        st = _state_load()
        if reset:
            hist = []
        else:
            hist = getattr(self, "_focus_hist", None) or st.get("focus_hist", [])
            self._focus_last = getattr(self, "_focus_last", "") or st.get("focus_last", "")
        prev = hist[-1] if hist else None
        best = max(hist) if hist else None
        hist.append(v)
        self._focus_hist = hist
        if prev is None:
            verdict, say = "first", "First reading taken. Turn the focus knob a little (either way) and ask again."
        else:
            ch = 100 * (v - prev) / prev if prev else 0
            if v >= best * 0.995 and ch > 1:
                verdict, say = "better", f"Sharper (+{ch:.0f}%). Keep turning the same way, a little."
            elif abs(ch) <= 1:
                verdict, say = "same", "No change. Turn a bit more."
            elif v < best * 0.9:
                verdict, say = "past best", f"Softer than the best reading ({100 * (v - best) / best:.0f}%). You went past focus: turn back about half as far."
            else:
                verdict, say = "worse", f"Softer ({ch:.0f}%). Turn the other way."
            if len(hist) >= 3 and v >= best * 0.97 and min(hist[:-1]) < best * 0.9 and getattr(self, "_focus_last", "") == "past best":
                verdict, say = "in focus", "In focus: back at the best reading. Stop turning."
            elif len(hist) >= 4 and v >= best * 0.98 and max(hist[-3:]) - min(hist[-3:]) < 0.03 * best:
                verdict, say = "in focus", "In focus: the last readings are at the best value. Stop turning."
        self._focus_last = verdict
        _state_save(focus_hist=hist[-20:], focus_last=verdict)
        if len(tried) > 1:
            say += f" (Used {exposure_s:g} s: the camera refused {tried[0]:g} s.)"
        return {"result": verdict, "sharpness": round(v, 1), "best": round(max(hist), 1), "readings": len(hist),
                "exposure_s": exposure_s, "file": f, "say": say}

    def stack(self, path="", keep_pct=25.0, name=""):
        """Stack captured data. A .ser video -> lucky-imaging stack (Moon/planets). A folder of FITS lights
        (or empty = this session's frames) -> Siril: debayer, star registration, sigma-rejection stack, stretch."""
        cap = Path(os.environ.get("CELESTIAL_CAPTURE_DIR", "~/Pictures/Celestial")).expanduser()
        src = Path(path).expanduser() if path else None
        if src is None:      # newest video if one was recorded in the last 2 h, else today's FITS frames
            vids = sorted((cap / "video").glob("*.ser"), key=lambda p: p.stat().st_mtime) if (cap / "video").is_dir() else []
            src = vids[-1] if vids and time.time() - vids[-1].stat().st_mtime < 7200 else cap
        if not src.exists():
            return {"result": "failed", "say": f"Nothing to stack: {src} does not exist."}
        if src.suffix.lower() == ".ser":
            return self._stack_ser(src, keep_pct)
        return self._stack_fits(src, name)

    def _stack_ser(self, src, keep_pct):
        here = Path(__file__).resolve().parent
        pys = ["python3", str(Path("~/.unsloth/studio/unsloth_studio/bin/python").expanduser())]
        py = None
        for cand in pys:
            try:
                if subprocess.run([cand, "-c", "import numpy"], capture_output=True, timeout=30).returncode == 0:
                    py = cand
                    break
            except (FileNotFoundError, subprocess.TimeoutExpired):
                continue
        if not py:
            return {"result": "failed", "say": "Stacking video needs numpy: sudo dnf install python3-numpy"}
        out = src.parent.parent / "stacks"
        try:
            p = subprocess.run([py, str(here / "celestial_stack.py"), str(src), "--keep", str(keep_pct), "--out", str(out)],
                               capture_output=True, text=True, timeout=1800)
            r = json.loads(p.stdout.strip().splitlines()[-1])
        except (subprocess.TimeoutExpired, ValueError, IndexError) as e:
            return {"result": "failed", "say": f"Video stacking failed: {e}"}
        if r.get("result") == "stacked":
            r["say"] = (f"Done: stacked the sharpest {r['frames_used']} of {r['frames_total']} frames from {src.name}. "
                        f"Results: {r['sharpened_png']} (sharpened) and {r['stack_png']} (plain).")
        else:
            r["say"] = f"Video stacking failed: {r.get('reason')}."
        return r

    def _stack_fits(self, src, name=""):
        sc = _siril_cmd()
        if not sc:
            return {"result": "failed", "say": "Siril not found: flatpak install flathub org.siril.Siril"}
        files = sorted(p for p in src.glob("*") if p.suffix.lower() in (".fits", ".fit", ".fts"))
        if len(files) < 3:
            return {"result": "failed", "say": f"Need at least 3 FITS frames to stack; found {len(files)} in {src}."}
        tag = re.sub(r"[^A-Za-z0-9_-]+", "_", name or "stack") + time.strftime("_%Y%m%d_%H%M%S")
        work = src / "stacks" / tag if src.name != "stacks" else src / tag
        (work / "lights").mkdir(parents=True, exist_ok=True)
        (work / "process").mkdir(exist_ok=True)       # Siril's -out= does not create the folder
        for f in files:                                 # Siril converts everything in the folder: give it only these
            dst = work / "lights" / f.name
            if not dst.exists():
                try:
                    os.link(f, dst)
                except OSError:
                    import shutil
                    shutil.copy2(f, dst)
        bayer = False
        try:
            head = files[0].read_bytes()[:2880 * 4].decode("ascii", "replace")
            bayer = "BAYERPAT" in head
        except OSError:
            pass
        script = "\n".join([
            "requires 1.4.0",
            "cd lights",
            # -fitseq: write one FITS-sequence file (a real copy). Plain convert symlinks FITS inputs,
            # which fails inside the Flatpak sandbox ("making link ... conversion error").
            "convert light -fitseq" + (" -debayer" if bayer else "") + " -out=../process",
            "cd ../process",
            "register light",
            "stack r_light rej 3 3 -norm=addscale -output_norm -out=../result",
            "cd ..",
            "load result",
            "autostretch",
            "savepng result_preview",
            "savetif result",
            "close", ""])
        (work / "celestial.ssf").write_text(script)
        try:
            p = subprocess.run(sc + ["-d", str(work), "-s", str(work / "celestial.ssf")],
                               capture_output=True, text=True, timeout=3600)
        except subprocess.TimeoutExpired:
            return {"result": "failed", "say": "Siril took over an hour and was stopped."}
        log = (p.stdout + p.stderr).splitlines()
        (work / "siril.log").write_text("\n".join(log))
        reg = next((x for x in log if "registered" in x.lower() and "image" in x.lower()), "")
        png = work / "result_preview.png"
        if png.exists():
            return {"result": "stacked", "frames": len(files), "debayered": bayer, "registration": reg.strip(),
                    "preview_png": str(png), "tif": str(work / "result.tif"), "fits": str(work / "result.fit"),
                    "say": f"Done: Siril stacked {len(files)} frames. Preview: {png}; full result: {work / 'result.tif'}."}
        tail = [x for x in log if any(k in x.lower() for k in ("error", "fail", "not enough", "no star", "cannot"))][-6:]
        generic = ("script execution failed", "sequence processing failed", "g_unlink")
        cause = [x.replace("log: ", "").strip() for x in tail if not any(g in x.lower() for g in generic)]
        stage = "converted, then alignment failed" if any("conversion succeeded" in x.lower() for x in log) else "conversion failed"
        why = cause[-1] if cause else "see siril.log"
        if "not enough stars" in why.lower():
            why += " (frames too short, out of focus, clouded, or blank simulator frames without GSC)"
        return {"result": "failed", "stage": stage, "workdir": str(work), "siril_errors": tail or log[-8:],
                "say": f"Siril could not stack these frames ({stage}): {why}."}

    def plate_solve(self, action="sync", ra_hours=None, dec_deg=None, timeout=180):
        """action: sync (solve + sync mount), slew (solve, then re-slew to target until centred), solve (report only)"""
        code = {"sync": 0, "slew": 1, "solve": 2}[action]
        b = self.bus
        b.call(P_ALIGN, I_ALIGN, "setSolverAction", "i", code, noreply=True)
        if ra_hours is not None and dec_deg is not None:
            b.call(P_ALIGN, I_ALIGN, "setTargetCoords", "dd", float(ra_hours), float(dec_deg), noreply=True)
        if not b.call(P_ALIGN, I_ALIGN, "captureAndSolve"):
            return {"result": "could not start solve", "log": self.read_logs(module="Align", lines=6)}
        t, state, fails = 0.0, "progress", 0
        while t < timeout:
            b.sleep(2)
            t += 2
            state = ENUMS["align"].get(_unwrap(b.get(P_ALIGN, I_ALIGN, "status")), "?")
            if state in ("complete", "failed", "aborted"):
                break
            alog = " ".join((b.get(P_ALIGN, I_ALIGN, "logText") or [])[:3]).lower()
            if "solver failed." in alog or "please check you have sufficient stars" in alog:
                fails += 1
                if fails >= 2:       # Ekos retries once without position; two failures = give up now
                    b.call(P_ALIGN, I_ALIGN, "abort", noreply=True)
                    state = "failed"
                    break
        sol = b.call(P_ALIGN, I_ALIGN, "getSolutionResult") or []
        out = {"result": "solved" if state == "complete" else state, "action": action, "elapsed_s": t}
        if state != "complete":
            out["likely_cause"] = ("no stars in the frame or missing index files: the CCD Simulator needs the GSC catalog to draw "
                                   "stars; StellarSolver needs index files for this field (Align -> Options -> Index Files)")
        if sol and len(sol) >= 3 and all(abs(x) < 1e5 for x in sol[:3]):
            out["solution"] = {"orientation_deg": round(sol[0], 2), "ra_hours_j2000": round(sol[1] / 15 if sol[1] > 24 else sol[1], 4),
                               "dec_deg_j2000": round(sol[2], 3)}
        if state != "complete":
            out["log"] = self.read_logs(module="Align", lines=8)
        return out

    def autofocus(self, timeout=600):
        if not self.devices(refresh=True).get("focuser"):
            # Rev's StarBlast has a manual rack-and-pinion focuser: no motor, so measure while he turns the knob
            r = self.focus_measure(reset=True)
            r["manual_focuser"] = True
            m = (r.get("say") or "").rstrip(".")
            r["say"] = ("No motorized focuser, so I measured instead: " + m + "."
                        + ("" if "knob" in m else " Turn the focus knob a little, then ask again; I'll say better, worse or in focus."))
            return r
        tr = self.train()
        b = self.bus
        if not b.call(P_FOCUS, I_FOCUS, "start", "s", tr):
            return {"result": "autofocus did not start", "log": self.read_logs(module="Focus", lines=6)}
        t, state = 0.0, "progress"
        while t < timeout:
            b.sleep(3)
            t += 3
            state = ENUMS["focus"].get(_unwrap(b.call(P_FOCUS, I_FOCUS, "status", "s", tr)), "?")
            if state in ("complete", "failed", "aborted"):
                break
        out = {"result": state, "elapsed_s": t}
        if state != "complete":
            lg = [x for x in self._recent_log(20) if "focus" in x.lower()]
            out["log"] = lg[-8:]
            if any("failed to extract any stars" in x.lower() or "failed to detect any stars" in x.lower() for x in lg):
                out["likely_cause"] = "no stars in the frame (CCD Simulator needs the GSC catalog; real sky: clouds, cap on, or far out of focus)"
        f = self.devices()["focuser"]
        if f:
            out["focuser_position"] = b.call(P_INDI, I_INDI, "getNumber", "sss", f, "ABS_FOCUS_POSITION", "FOCUS_ABSOLUTE_POSITION")
        return out

    def focuser_move(self, steps=None, position=None):
        if not self.devices(refresh=True).get("focuser"):
            return {"result": "no focuser", "reason": "the focuser is manual (no motor): turn the knob by hand, "
                    "and use focus_measure to read sharpness after each turn"}
        f = self.devices()["focuser"]
        if not f:
            return {"result": "no focuser"}
        b = self.bus
        cur = b.call(P_INDI, I_INDI, "getNumber", "sss", f, "ABS_FOCUS_POSITION", "FOCUS_ABSOLUTE_POSITION")
        if position is None and steps is None:
            raise RigError("give steps (relative) or position (absolute)")
        tgt = int(position) if position is not None else int(cur + int(steps))
        mx = b.call(P_INDI, I_INDI, "getNumber", "sss", f, "FOCUS_MAX", "FOCUS_MAX_VALUE")
        if mx and (tgt < 0 or tgt > mx):
            return {"result": "refused", "reason": f"position {tgt} outside 0..{int(mx)}", "position": cur}
        b.call(P_INDI, I_INDI, "setNumber", "sssd", f, "ABS_FOCUS_POSITION", "FOCUS_ABSOLUTE_POSITION", float(tgt))
        b.call(P_INDI, I_INDI, "sendProperty", "ss", f, "ABS_FOCUS_POSITION")
        t = 0.0
        while t < 120:
            b.sleep(POLL_S)
            t += POLL_S
            if b.call(P_INDI, I_INDI, "getPropertyState", "ss", f, "ABS_FOCUS_POSITION") != "Busy":
                break
        now = b.call(P_INDI, I_INDI, "getNumber", "sss", f, "ABS_FOCUS_POSITION", "FOCUS_ABSOLUTE_POSITION")
        return {"result": "moved" if abs(now - tgt) <= 1 else "did not reach target", "from": cur, "to": tgt, "position": now}

    # ---------------------------------------------------------------- debugging (measure, never guess)
    def usb_check(self):
        r = cd.usb_scan(os.environ.get("CELESTIAL_ROOT", "/"))
        k = cd.kernel_usb_events(ports=[d.get("sysfs") for d in r.get("camera", []) + r.get("serial_adapters", [])])
        r["kernel"] = {x: k.get(x) for x in ("available", "usb_resets", "disconnects", "over_current", "recent", "note") if x in k}
        r["problems"] += k.get("problems", []) + cd.power_state(os.environ.get("CELESTIAL_ROOT", "/"))["problems"]
        r["result"] = "ok" if not r["problems"] else f"{len(r['problems'])} problem(s)"
        return r

    def serial_check(self):
        r = cd.serial_scan(os.environ.get("CELESTIAL_ROOT", "/"))
        m = None
        try:
            m = self.devices(refresh=True).get("mount")
        except RigError:
            pass
        if m:
            try:
                r["mount_driver_port"] = self.bus.call(P_INDI, I_INDI, "getText", "sss", m, "DEVICE_PORT", "PORT")
            except RigError:
                r["mount_driver_port"] = None
            ports = [x["port"] for x in r["ports"]]
            dp = r.get("mount_driver_port")
            if dp and ports and dp not in ports and not dp.startswith("/dev/serial/by-id") and "simulator" not in m.lower():
                r["problems"].append(cd._p(f"mount driver is set to {dp} but the adapter is at {', '.join(ports)}",
                                           "mount connection", f"INDI panel -> {m} -> Connection -> Port: pick {ports[0]} "
                                           "(or its /dev/serial/by-id name, which survives replugging), Connect, then Options -> Save"))
        r["mount"] = m
        r["result"] = "ok" if not r["problems"] else f"{len(r['problems'])} problem(s)"
        return r

    def indi_status(self):
        b = self.bus
        procs = cd.processes(os.environ.get("CELESTIAL_ROOT", "/"))
        devs, problems = [], []
        try:
            names = b.call(P_INDI, I_INDI, "getDevices") or []
        except RigError as e:
            names = []
            problems.append(cd._p(f"KStars INDI interface not answering: {e}", "all control", "start KStars, Ekos, then Connect"))
        for d in names:
            row = {"device": d}
            try:
                row["connected"] = b.call(P_INDI, I_INDI, "getSwitch", "sss", d, "CONNECTION", "CONNECT") == "On"
                row["connection_state"] = b.call(P_INDI, I_INDI, "getPropertyState", "ss", d, "CONNECTION")
            except RigError:
                row["connected"] = None
            try:
                row["driver"] = b.call(P_INDI, I_INDI, "getText", "sss", d, "DRIVER_INFO", "DRIVER_EXEC")
                row["version"] = b.call(P_INDI, I_INDI, "getText", "sss", d, "DRIVER_INFO", "DRIVER_VERSION")
            except RigError:
                pass
            if row.get("connected") is False:
                problems.append(cd._p(f"{d} is loaded but not connected", "everything that device does",
                                      f"Ekos -> Connect (or INDI panel -> {d} -> Connect); if it fails, serial_check / usb_check"))
            if row.get("connection_state") == "Alert":
                problems.append(cd._p(f"{d} connection is in Alert", "that device",
                                      "the driver tried and failed: read_logs, then usb_check (camera) or serial_check (mount)"))
            devs.append(row)
        if not procs and not names:
            problems.append(cd._p("indiserver is not running", "all control", "Ekos -> Start (your profile)"))
        errs = [l for l in self.read_logs(lines=200).get("ekos", [])
                if re.search(r"error|fail|timeout|timed out|disconnect|unable|cannot", l, re.I)][:8]
        return {"result": "ok" if not problems else f"{len(problems)} problem(s)", "indiserver_and_drivers": procs,
                "devices": devs, "recent_errors": errs, "problems": problems}

    def time_site_check(self):
        import datetime as _dt
        now = _dt.datetime.now(_dt.timezone.utc)
        loc = now.astimezone(ct.TZ)
        out = {"system_utc": now.strftime("%Y-%m-%d %H:%M:%S"), "system_local": loc.strftime("%Y-%m-%d %H:%M:%S %Z"),
               "timezone": str(ct.TZ)}
        problems = []
        rc, txt, _ = cd._run(["timedatectl", "show"], timeout=4)
        kv = dict(l.split("=", 1) for l in (txt or "").splitlines() if "=" in l) if rc == 0 else {}
        if kv:
            # read by name: `timedatectl show -p A -p B --value` prints in systemd's order, not the order asked
            out["ntp_synchronized"] = kv.get("NTPSynchronized") == "yes" if "NTPSynchronized" in kv else None
            out["system_timezone"] = kv.get("Timezone")
            out["rtc_in_local_time"] = kv.get("LocalRTC") == "yes"
            if out.get("ntp_synchronized") is False:
                problems.append(cd._p("system clock is not NTP-synchronised", "pointing (each 4 s of clock error = 1′ of RA)",
                                      "connect to the internet once so chrony syncs, or set the time by hand"))
        m = None
        try:
            m = self.devices(refresh=True).get("mount")
        except RigError:
            pass
        if m:
            g = {}
            for el in ("LAT", "LONG", "ELEV"):
                try:
                    g[el] = float(self.bus.call(P_INDI, I_INDI, "getNumber", "sss", m, "GEOGRAPHIC_COORD", el))
                except (RigError, TypeError, ValueError):
                    pass
            if g:
                mlon = g.get("LONG", 0.0)
                mlon = mlon - 360 if mlon > 180 else mlon
                lat = g.get("LAT", 0.0)
                name, d_mi = ct.nearest_named_site(lat, mlon)
                out["site"] = {"lat": round(lat, 4), "lon": round(mlon, 4), "elev_ft": round(g.get("ELEV", 0) * 3.281),
                               "near": name or f"custom ({d_mi} miles from the nearest saved site)",
                               "source": "KStars location, sent to the mount by Ekos"}
                tz_h = loc.utcoffset().total_seconds() / 3600
                if abs(lat) < 0.01 and abs(mlon) < 0.01:
                    problems.append(cd._p("mount site is 0, 0 (never set)", "every goto and the horizon rules",
                                          "KStars -> Settings -> Geographic: pick your location (or add one from the phone's "
                                          "GPS), then Ekos -> Mount -> Options 'Update time/location from KStars' and reconnect"))
                elif abs(mlon / 15 - tz_h) > 2.5:
                    problems.append(cd._p(f"site longitude {mlon:+.2f}° does not fit this laptop's time zone (UTC{tz_h:+g})",
                                          "gotos land hours of sky away (usually an east/west sign mistake)",
                                          "KStars -> Settings -> Geographic: longitude is NEGATIVE (west) in California"))
            try:
                mutc = self.bus.call(P_INDI, I_INDI, "getText", "sss", m, "TIME_UTC", "UTC")
                if mutc:
                    # TIME_UTC is what Ekos sent the mount at connect; most drivers never advance it, so it is not a
                    # running clock. Report it; judge only the UTC offset (a wrong offset = hours of pointing error).
                    out["mount_time_sent_at_connect_utc"] = str(mutc)
                moff = self.bus.call(P_INDI, I_INDI, "getText", "sss", m, "TIME_UTC", "OFFSET")
                if moff not in (None, ""):
                    sys_off = loc.utcoffset().total_seconds() / 3600
                    out["mount_utc_offset_h"] = float(moff)
                    out["system_utc_offset_h"] = sys_off
                    if abs(float(moff) - sys_off) > 0.01:
                        problems.append(cd._p(f"mount UTC offset is {float(moff):+g} h but this laptop is {sys_off:+g} h",
                                              "goto: the mount computes the sky for the wrong hour",
                                              "Ekos -> Mount -> Options: 'Update time/location from KStars' on, then reconnect"))
            except (RigError, ValueError):
                pass
        out["problems"] = problems
        out["result"] = "ok" if not problems else f"{len(problems)} problem(s)"
        return out

    def frame_check(self, path="", target="", exposure_s=None, gain=None, kind=""):
        """Measure a frame (given, or take one) against what the target's plan says a good frame looks like."""
        plan = None
        if target:
            try:
                plan = cp.target_plan(target, when=self.bus.now())
            except (LookupError, ValueError):
                plan = None
        cls = kind or (plan or {}).get("class") or "deep_sky"
        retry_note = ""
        if path in ("last", "latest", "newest"):
            d = Path(os.environ.get("CELESTIAL_CAPTURE_DIR", "~/Pictures/Celestial")).expanduser()
            fs = sorted(d.glob("*.fit*"), key=lambda f: f.stat().st_mtime) if d.exists() else []
            if not fs:
                return {"result": "error", "error": f"no FITS frames in {d} yet: take one first (capture or frame_check)"}
            path = str(fs[-1])
        adv = getattr(self, "_advised", None) or _state_load().get("advised", {})
        used_advice = False
        if not path and exposure_s is None and target and adv.get(target.strip().lower()):
            exposure_s, used_advice = adv[target.strip().lower()], True       # "do it" / "go": apply the last advice
        if not path:
            if exposure_s is None:
                s = (plan or {}).get("settings", {})
                e = s.get("exposure_s") or ([x / 1000 for x in s.get("exposure_ms", [])] or [None])
                exposure_s = (e[0] if isinstance(e, list) else e) or (0.005 if cls in ("moon", "planet") else 2.0)
            c, tried = self._capture_retry(exposure_s, gain)
            f0 = (c.get("files") or [""])[0]
            if c.get("result") != "captured" or not f0.endswith((".fits", ".fit")):
                why = (f"tried {', '.join(f'{x:g} s' for x in tried)}; " if len(tried) > 1 else "") + (
                    "the camera returned no file in 8 s" if c.get("result") == "captured"
                    else f"capture {c.get('result')}" + (f", state {c['state']}" if c.get("state") else ""))
                return {"result": "capture failed", "capture": c,
                        "say": c.get("say") if c.get("result") == "no camera device" else
                        f"Frame check could not run: {why}. Next: indi_status (is the camera connected?)."}
            path = f0
            if len(tried) > 1:
                retry_note = f" (Used {tried[-1]:g} s: the camera refused {tried[0]:g} s.)"
        w0 = None
        try:
            w0 = cd.fits_read_full(path)[0]
        except (OSError, ValueError, KeyError) as e:
            return {"result": "error", "error": f"cannot read {path}: {e}"}
        scale = self._header_scale(path) or self._frame_scale(w0)
        exp_px = None
        if plan and cls == "planet":
            exp_px = plan.get("size", {}).get("barlow_px") if scale < 0.8 else plan.get("size", {}).get("native_px")
        if plan and cls == "moon":
            exp_px = plan.get("size", {}).get("native_px")
        r = cd.frame_analyse(path, scale, cls, exp_px, auto=not (kind or plan))
        cls = r.get("kind_detected") or cls
        must = (plan or {}).get("preview_must_show") or {
            "moon": {"peak_pct": [60, 85], "clipped_pct_max": 0.05},
            "planet": {"peak_pct": [50, 80], "clipped_pct_max": 0.05},
            "star": {"fwhm_arcsec_max": 5.5, "elongation_max": 1.35},
            "deep_sky": {"background_pct": [10, 25], "elongation_max": 1.35, "fwhm_arcsec_max": 5.5}}.get(cls, {})
        fails = []
        if "peak_pct" in must and r.get("peak_pct") is not None and not (must["peak_pct"][0] <= r["peak_pct"] <= must["peak_pct"][1]):
            fails.append(f"peak {r['peak_pct']}% (want {must['peak_pct'][0]}-{must['peak_pct'][1]}%)")
        if "background_pct" in must and not (must["background_pct"][0] <= r["background_pct"] <= must["background_pct"][1]):
            fails.append(f"background {r['background_pct']}% (want {must['background_pct'][0]}-{must['background_pct'][1]}%)")
        if "elongation_max" in must and r.get("elongation") and r["elongation"] > must["elongation_max"]:
            fails.append(f"elongation {r['elongation']} (want <= {must['elongation_max']})")
        if "fwhm_arcsec_max" in must and r.get("fwhm_arcsec") and r["fwhm_arcsec"] > must["fwhm_arcsec_max"]:
            fails.append(f"FWHM {r['fwhm_arcsec']}\" (want <= {must['fwhm_arcsec_max']}\")")
        if "clipped_pct_max" in must and r.get("clipped_pct", 0) > must["clipped_pct_max"]:
            fails.append(f"clipped {r['clipped_pct']}% (want <= {must['clipped_pct_max']}%)")
        if "background_pct" in must and r.get("verdict") != "empty" and r.get("exposure_s"):
            lo, hi = must["background_pct"]
            b = max(r["background_pct"], 0.1)
            if not lo <= b <= hi:
                f = 15.0 / b
                se = ((plan or {}).get("settings") or {}).get("exposure_s")
                cap = se if isinstance(se, (int, float)) else 15
                new_e = min(r["exposure_s"] * f, cap)
                r["advised_exposure_s"] = round(new_e, 1)
                r["advice"].append(f"background {b}%: set exposure to {new_e:.1f} s (now {r['exposure_s']:g} s)"
                                   + (f" (capped by the {cap:g} s tracking/rotation limit; raise gain for the rest)" if new_e < r["exposure_s"] * f else ""))
        if r.get("verdict") == "empty":
            fails = ["frame is empty (noise only)"]
            r["advice"] = []
        r["target"] = (plan or {}).get("target") or target
        r["meets_plan"] = not fails and not r["problems"]
        r["judged_against"] = "target plan" if plan else f"standard {cls} targets"
        key = (target or r.get("target") or "").strip().lower()
        if key:
            self._advised = adv
            if r.get("advised_exposure_s") and not r["meets_plan"]:
                adv[key] = r["advised_exposure_s"]
            else:
                adv.pop(key, None)
            _state_save(advised=adv)
        if used_advice:
            retry_note = f" (Applied the advised {exposure_s:g} s.)" + retry_note
        r["retry_note"] = retry_note
        r["misses"] = fails
        r["result"] = "measured"
        import datetime as _dt
        cd.log_calibration({"when": self.bus.now() or _dt.datetime.now(ct.TZ).isoformat(timespec="seconds"),
                            "target": r["target"], "verdict": "good" if r["meets_plan"] else "adjust",
                            **{k: r.get(k) for k in ("exposure_s", "gain", "background_pct", "peak_pct", "clipped_pct",
                                                     "fwhm_arcsec", "elongation", "stars_found", "disc_px", "file")}})
        return r

    def pointing_check(self):
        """Plate-solve where the camera really points and compare with where the mount thinks it points."""
        st = self.mount_state()
        ps = self.plate_solve(action="solve")
        if ps.get("result") != "solved" or "solution" not in ps:
            return {"result": "solve failed", "mount": st, "plate_solve": ps,
                    "next": "frame_check (are there stars? in focus?) then rig_doctor (index files)"}
        sol = ps["solution"]
        jd = ct.julian_day(ct._when(self.bus.now()))
        ra_n, dec_n = ct.precess_j2000_to_date(sol["ra_hours_j2000"], sol["dec_deg_j2000"], jd)
        sep = ct.separation(st["ra_hours"], st["dec_deg"], ra_n, dec_n) * 60
        ddec = (dec_n - st["dec_deg"]) * 60
        sgn = 1 if ((ra_n - st["ra_hours"] + 12) % 24 - 12) >= 0 else -1
        dra = sgn * math.sqrt(max(0.0, sep * sep - ddec * ddec))     # exact on the sphere (also near the pole)
        if sep < 2:
            adv = "excellent: no action"
        elif sep < 60:
            adv = "normal for an unaligned mount: run plate_solve with action=sync, then goto again"
        else:
            adv = ("large: check time_site_check (clock/site), that the mount was level and pointed at its home/park "
                   "position at power-on, then sync on a solve")
        return {"result": "measured", "mount": st, "solved": {"ra_hours_jnow": round(ra_n, 4), "dec_deg_jnow": round(dec_n, 3),
                "camera_angle_deg": sol.get("orientation_deg")}, "error_arcmin": round(sep, 1),
                "error_ra_arcmin": round(dra, 1), "error_dec_arcmin": round(ddec, 1), "advice": adv}

    # ---------------------------------------------------------------- pre-check and alignment
    PHYSICAL_STEPS = ["base bubble centred (base level)",
                      "tube level at park (phone level app on the tube)",
                      "tube pointing TRUE north at park (phone compass set to True North; magnetic north is ~11-12° east here)",
                      "lens cap off, camera seated and locked in the focuser",
                      "mount powered, FTDI cable in the HC port, camera USB straight into the laptop"]

    def precheck(self):
        """Everything that can be measured before the first goto, plus the physical steps only Rev can confirm."""
        out, problems = {}, []
        sections = [("devices and INDI", self.indi_status), ("camera USB and power", self.usb_check),
                    ("mount serial", self.serial_check), ("clock and site", self.time_site_check),
                    ("software", self.rig_doctor)]
        dev = {}
        try:
            dev = self.devices(refresh=True)
        except RigError:
            pass
        sim = any("simulator" in str(v).lower() for v in dev.values() if v)
        if sim:
            sections = [x for x in sections if x[0] not in ("camera USB and power", "mount serial")]
            out["note"] = "simulator profile: real camera USB and mount serial checks skipped"
            try:
                problems += [dict(p, section="power") for p in cd.power_state(os.environ.get("CELESTIAL_ROOT", "/"))["problems"]]
            except OSError:
                pass
        for name, fn in sections:
            try:
                r = fn()
            except Exception as e:   # noqa: BLE001  one broken section must not hide the others
                r = {"problems": [cd._p(f"{name} check could not run: {type(e).__name__}: {e}", name,
                                        "start KStars and Ekos, then run precheck again; if it repeats, run "
                                        "celestial_control.py --tool precheck in a terminal and send the traceback")]}
            pr = r.get("problems", [])
            if not sim:   # the GSC catalog only matters for the CCD Simulator
                pr = [p for p in pr if "GSC" not in p.get("what", "")]
            out[name] = {"problems": len(pr)}
            problems += [dict(p, section=name) for p in pr]
        try:
            st = self.mount_state()
            out["mount"] = st
            if st.get("park") != "parked":
                problems.append(dict(cd._p(f"mount is {st.get('park')}, not parked", "the park pose is what gotos count from",
                                           "park, then set the physical park pose (level, true north) before unparking"),
                                     section="mount"))
        except RigError as e:
            problems.append(dict(cd._p(f"mount not answering: {e}", "everything", "Ekos -> Connect, then serial_check"),
                                 section="mount"))
        jd = ct.julian_day(ct._when(self.bus.now()))
        lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
        sra, sdec = ct.sun_radec(jd)
        salt, _ = ct.altaz(sra, sdec, jd, lat, lon)
        out["sun_alt_deg"] = round(salt, 1)
        stars = ca.pick_stars(jd, lat, lon, 3)
        out["alignment_stars"] = stars
        dark = salt < -10
        if not dark:
            problems.append(dict(cd._p(f"Sun is at {salt:.0f}°: too bright for stars", "plate solving and align_rig",
                                       "wait until the Sun is below -10° (late twilight); planning and Moon work are fine now"),
                                 section="sky"))
        out["physical_steps_to_confirm"] = self.PHYSICAL_STEPS
        out["problems"] = problems
        out["ready"] = not problems
        out["result"] = "ready" if not problems else f"{len(problems)} problem(s)"
        out["next"] = ("confirm the physical steps, unpark, then align_rig" if dark else
                       "confirm the physical steps; align_rig once the Sun is below -10°")
        return out

    def _solve_error(self):
        """Plate-solve where the camera points (no sync) -> (true alt, true az, mount state, solve result)."""
        st = self.mount_state()
        ps = self.plate_solve(action="solve")
        if ps.get("result") != "solved" or "solution" not in ps:
            return None, st, ps
        jd = ct.julian_day(ct._when(self.bus.now()))
        lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
        sol = ps["solution"]
        ra_n, dec_n = ct.precess_j2000_to_date(sol["ra_hours_j2000"], sol["dec_deg_j2000"], jd)
        alt_t, az_t = ct.altaz(ra_n, dec_n, jd, lat, lon)
        return {"alt": st["alt_deg"], "az": st["az_deg"], "d_alt": alt_t - st["alt_deg"],
                "d_az": ca.wrap180(az_t - st["az_deg"]),
                "error_arcmin": round(ct.separation(st["ra_hours"], st["dec_deg"], ra_n, dec_n) * 60, 1)}, st, ps

    def align_rig(self, stars=3, sync=True):
        """Measure the setup on 2-3 bright stars (goto + plate solve, no sync), work out north / tube-level / base-tilt
        errors, then sync on each star and verify with a fresh goto. Needs the camera and a dark sky."""
        if not self.devices(refresh=True).get("camera"):
            return {"result": "no camera device", "say": "Alignment needs the camera to plate-solve: switch to the camera "
                    "profile with the camera in the focuser. Without it, align by eye: goto a bright star, centre it "
                    "with the controller, then Sync in KStars."}
        jd = ct.julian_day(ct._when(self.bus.now()))
        lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
        sra, sdec = ct.sun_radec(jd)
        salt, _ = ct.altaz(sra, sdec, jd, lat, lon)
        if salt > -10:
            return {"result": "too bright", "sun_alt_deg": round(salt, 1),
                    "say": f"Not yet: the Sun is at {salt:.0f}°, so the camera sees no stars to solve. Alignment works once "
                           "the Sun is below -10°. Until then: precheck, planning, and Moon work."}
        mra, mdec, *_ = ct.moon_radec(jd)
        picks = ca.pick_stars(jd, lat, lon, max(2, min(int(stars), 4)), avoid=[(mra, mdec, 15)])
        if len(picks) < 2:
            return {"result": "no stars", "say": "Fewer than two bright stars are between 25° and 70° up, spread around "
                    "the sky, right now: alignment needs at least two. Try again later in the night."}
        st0 = self.mount_state()
        if st0.get("park") == "parked":
            self.unpark()
        points, log = [], []
        for p in picks:
            g = self.goto(p["name"])
            if g.get("result") not in ("on target", "arrived", "slewed") and "Done" not in str(add_say("goto", dict(g)).get("say", "")):
                log.append({"star": p["name"], "goto": g.get("result"), "error": g.get("error") or g.get("reasons")})
                continue
            e, st, ps = self._solve_error()
            if e is None:
                log.append({"star": p["name"], "solve": ps.get("result"), "cause": ps.get("likely_cause")})
                continue
            e["star"] = p["name"]
            points.append(e)
            log.append({"star": p["name"], "error_arcmin": e["error_arcmin"]})
        if len(points) < 2:
            return {"result": "failed", "stars": picks, "log": log,
                    "say": "Alignment failed: fewer than two stars solved (" + "; ".join(
                        f"{x['star']}: {x.get('solve') or x.get('goto')}" for x in log if "error_arcmin" not in x)
                    + "). Next: frame_check on a star (exposure, focus, cap off), then rig_doctor (index files)."}
        f = ca.fit(points)
        fixes = ca.advice(f)
        synced = []
        if sync:
            for e in reversed(points):          # sync on each measured star, ending on the first
                if synced:
                    self.goto(e["star"])
                ps = self.plate_solve(action="sync")
                synced.append({"star": e["star"], "result": ps.get("result")})
        verify = None
        if sync and len(points) >= 2:
            self.goto(points[1]["star"])
            v, _, _ = self._solve_error()
            verify = {"star": points[1]["star"], "error_arcmin": v["error_arcmin"] if v else None}
        return {"result": "aligned" if sync else "measured", "stars": [p["star"] for p in points],
                "errors_arcmin": {p["star"]: p["error_arcmin"] for p in points}, "fit": f, "fixes_for_next_setup": fixes,
                "synced": synced, "verify": verify, "log": log}

    def read_logs(self, lines=30, module="", contains=""):
        b, out = self.bus, {}
        mods = {"Ekos": (P_EKOS, I_EKOS), "Mount": (P_MOUNT, I_MOUNT), "Align": (P_ALIGN, I_ALIGN),
                "Capture": (P_CAPTURE, I_CAPTURE), "Focus": (P_FOCUS, I_FOCUS)}
        pick = [module.title()] if module else ["Ekos", "Mount", "Align", "Capture", "Focus"]
        for m in pick:
            if m not in mods:
                continue
            try:
                txt = b.get(*mods[m], "logText") or []
            except RigError:
                continue
            if contains:
                txt = [x for x in txt if contains.lower() in x.lower()]
            if txt:
                out[m.lower()] = txt[:lines]   # newest first
        out.setdefault("ekos", [])
        f = _latest_log_file()
        if f and not module:
            tail = f.read_text(errors="replace").splitlines()[-400:]
            if contains:
                tail = [x for x in tail if contains.lower() in x.lower()]
            out["file"] = {"path": str(f), "tail": tail[-lines:]}
        return out



def _parse_coord(txt):
    """'34°03'08" N', '-118.244', '118 14 37 W' -> signed decimal degrees"""
    t = str(txt).strip().upper().replace("″", '"').replace("′", "'").replace("’", "'").replace("”", '"')
    sign = -1 if (t.startswith("-") or t.endswith(("S", "W")) or " S" in t or " W" in t) else 1
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", t)]
    if not nums:
        raise ValueError(f"no number in '{txt}'")
    v = nums[0] + (nums[1] / 60 if len(nums) > 1 else 0) + (nums[2] / 3600 if len(nums) > 2 else 0)
    return sign * v


def _parse_elev(txt):
    t = str(txt or "0").lower()
    n = float((re.findall(r"-?\d+(?:\.\d+)?", t) or ["0"])[0])
    return n * 0.3048 if ("ft" in t or "feet" in t or "'" in t) else n


def _fits_full(path):
    """full-scale value of a FITS file (255 for 8-bit, 65535 for 16-bit)"""
    try:
        with open(path, "rb") as fh:
            head = fh.read(2880).decode("ascii", "replace")
        for i in range(0, 2880, 80):
            if head[i:i + 8].strip() == "BITPIX":
                return 255.0 if int(head[i + 10:i + 80].split("/")[0]) == 8 else 65535.0
    except (OSError, ValueError):
        pass
    return 65535.0


def _real_target(rows, full):
    """Is the brightest region a real bright object (Moon, planet, bright star) and not cloud glow, a gradient or
    scattered moonlight? Night of Dec 25: glow frames peaked at 4-8 % of full scale with a 1-2 % background and
    fooled the blob finder. A real target at its planned exposure is far brighter than the sky around it."""
    vals = sorted(v for r in rows for v in r)
    n = len(vals)
    if not n or full <= 0:
        return False, "empty frame"
    bg = vals[n // 2]
    top = vals[int(n * 0.9995):] or vals[-1:]
    peak = sum(top) / len(top)
    peak_pct, contrast_pct = 100 * peak / full, 100 * (peak - bg) / full
    bg_pct = 100 * bg / full
    if bg_pct >= 10 and peak_pct >= 10:
        return True, f"object fills the frame ({bg_pct:.0f}% of full scale)"
    if peak_pct < 10 or contrast_pct < 6:
        kind = "dark" if peak_pct < 1 else "glow (cloud or scattered light, no object)"
        return False, f"{kind}: brightest {peak_pct:.1f}% of full scale over a {100 * bg / full:.1f}% background"
    return True, f"object at {peak_pct:.0f}% of full scale"

def altaz_to_radec(alt, az, jd):
    lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
    dec = ct.asind(ct.sind(lat) * ct.sind(alt) + ct.cosd(lat) * ct.cosd(alt) * ct.cosd(az))
    ha = ct.atan2d(-ct.sind(az) * ct.cosd(alt), ct.cosd(lat) * ct.sind(alt) - ct.sind(lat) * ct.cosd(alt) * ct.cosd(az))
    return ((ct.lst_deg(jd, lon) - ha) % 360) / 15, dec


def _latest_log_file():
    if not LOG_DIR.is_dir():
        return None
    files = sorted(LOG_DIR.glob("*/*.txt"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def _parse_sexa(s):
    m = re.match(r"\s*([+-]?)(\d+)[:hd°\s]+(\d+)[:m'\s]+(\d+(?:\.\d+)?)", s or "")
    if not m:
        return None
    v = int(m.group(2)) + int(m.group(3)) / 60 + float(m.group(4)) / 3600
    return -v if m.group(1) == "-" else v


def _compress(trace):
    out = []
    for s in trace:
        if not out or out[-1][0] != s:
            out.append([s, 1])
        else:
            out[-1][1] += 1
    return " -> ".join(f"{s}×{n}" if n > 1 else s for s, n in out)


# --------------------------------------------------------------------------------------------- fake rig
class FakeBus:
    """Behaves like Ekos + simulators: finite slew speed, async status, park position at the pole."""

    def indi_defs(self, dev):
        """what an indiserver would report (SV305C-style names, incl. the STREAMING_EXPOSURE trap)"""
        if getattr(self, "no_indiserver", False):
            raise OSError("connection refused")
        N = lambda **els: {"type": "Number", "label": "", "rule": None, "perm": "rw",
                           "elements": {k: {"label": k, "value": v[0], "min": v[1], "max": v[2], "step": v[3]} for k, v in els.items()}}
        S = lambda *els: {"type": "Switch", "label": "", "rule": "OneOfMany", "perm": "rw",
                          "elements": {k: {"label": k, "value": "Off"} for k in els}}
        if dev == "CCD Simulator":
            return {"CCD_CAPTURE_FORMAT": S("SVB_IMG_RAW8", "SVB_IMG_RAW16", "SVB_IMG_Y8", "SVB_IMG_RGB24"),
                    "CCD_CONTROLS": N(Gain=(120, 0, 720, 1), Offset=(0, 0, 255, 1), Gamma=(100, 0, 1000, 1)),
                    "STREAMING_EXPOSURE": N(STREAMING_EXPOSURE_VALUE=(0.1, 0.000001, 60, 0.0001), STREAMING_DIVISOR_VALUE=(1, 1, 15, 1)),
                    "CCD_STREAM_FRAME": N(X=(0, 0, 1920, 1), Y=(0, 0, 1080, 1), WIDTH=(1920, 10, 1920, 1), HEIGHT=(1080, 10, 1080, 1)),
                    "CCD_FRAME": N(X=(0, 0, 1919, 1), Y=(0, 0, 1079, 1), WIDTH=(1920, 1, 1920, 1), HEIGHT=(1080, 1, 1080, 1)),
                    "CCD_BINNING": N(HOR_BIN=(1, 1, 4, 1), VER_BIN=(1, 1, 4, 1)),
                    "CCD_INFO": N(CCD_MAX_X=(1920, 1, 16000, 0), CCD_MAX_Y=(1080, 1, 16000, 0), CCD_PIXEL_SIZE=(2.9, 0, 40, 0)),
                    "SCOPE_INFO": N(FOCAL_LENGTH=(500, 10, 10000, 1), APERTURE=(114, 10, 3000, 1)),
                    "CCD_EXPOSURE": N(CCD_EXPOSURE_VALUE=(1, 0.000032, 3600, 0.0001))}
        if dev == "Telescope Simulator":
            modes = getattr(self, "track_modes", ("TRACK_SIDEREAL", "TRACK_SOLAR", "TRACK_LUNAR", "TRACK_CUSTOM"))
            d = {"TELESCOPE_TRACK_MODE": S(*modes)}
            if "TRACK_CUSTOM" in modes:
                d["TELESCOPE_TRACK_RATE"] = N(TRACK_RATE_RA=(15.041067, -16384, 16384, 0.000001),
                                              TRACK_RATE_DE=(0, -16384, 16384, 0.000001))
            return d
        return {}

    def _fake_fits(self, w=320, h=180):
        """16-bit FITS frame: noise + a bright disc where self.bright (ra_h, dec, radius_deg) falls,
        rotated by self.cam_rot deg; blurred by distance from self.focus_best."""
        import array
        fov_w = 45.76 / 60.0
        sc = fov_w / w                                    # deg per pixel
        img = array.array("h", [0]) * (w * h)
        bright = getattr(self, "bright", None)
        blur = abs(self.focus_pos - getattr(self, "focus_best", self.focus_pos)) / 2000.0
        if bright:
            bra, bdec, rad = bright
            bra += getattr(self, "bright_rate", 0.0) * self.t     # e.g. the Moon's own eastward motion (h/s)
            o_ra, o_dec = getattr(self, "off", (0.0, 0.0))      # mount pointing error: true sky = reported + off
            tra, tdec = self.ra + o_ra, self.dec + o_dec
            dra = ((bra - tra + 12) % 24 - 12) * 15 * math.cos(math.radians(tdec))
            ddec = bdec - tdec
            th = math.radians(getattr(self, "cam_rot", 30.0))
            ix = (dra * math.cos(th) - ddec * math.sin(th)) / sc + w / 2
            iy = (dra * math.sin(th) + ddec * math.cos(th)) / sc + h / 2
            rp = rad / sc
            for y in range(h):
                for x in range(w):
                    d = math.hypot(x - ix, y - iy)
                    edge = max(0.0, min(1.0, (rp - d) / (1.0 + blur) + 0.5))
                    tex = 1500 * ((x // 6 + y // 6) % 2) if blur < 0.5 else int(1500 / (1 + blur))
                    img[y * w + x] = int(edge * (20000 + tex))
        for i in range(0, w * h, 7):
            img[i] = img[i] + self.rng.randint(0, 40)
        img.byteswap()
        cards = [f"{'SIMPLE':<8}= {'T':>20}", f"{'BITPIX':<8}= {16:>20}", f"{'NAXIS':<8}= {2:>20}",
                 f"{'NAXIS1':<8}= {w:>20}", f"{'NAXIS2':<8}= {h:>20}", f"{'BZERO':<8}= {0:>20}", "END"]
        hdr = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
        data = img.tobytes()
        return hdr + data + b"\0" * (-len(data) % 2880)

    def __init__(self, when="2026-12-18T19:00:00", parked=True, seed=0, slew_deg_s=3.0, fail=None):
        import random
        self.rng = random.Random(seed)
        self.store = {}   # generic INDI property values (set by setNumber/setSwitch, read back by get*)
        self.when = when
        self.jd0 = ct.julian_day(ct._when(when))
        self.t = 0.0
        self.slew = slew_deg_s
        self.fail = set(fail or [])          # e.g. {"gotoTarget"}, {"park"}, {"solve"}
        lat = ct.SITES[ct.DEFAULT_SITE][0]
        self.pole = (0.0, 90.0)
        self.ra, self.dec = self.pole
        self.goal = None
        self._init_parked = parked
        self.status = 5 if parked else 0
        self.park = 1 if parked else 4
        self.park_goal = None
        self.tracking = False
        self.focus_pos, self.focus_max = 30000, 100000
        self.exp_end = None
        self.align_end = None
        self.log = ["Telescope Simulator is online.", "CCD Simulator is online.", "Focuser Simulator focuser is online."]
        self.lat = lat
        self.limits_on, self.min_alt = True, 10.0
        self.park_altaz = (0.0, 0.0)          # tube level, pointing north (Rev's AutoTracker)
        self.ignore_next_goto = False         # observed on the live simulator: first goto after abort is ignored
        if self._init_parked:
            self.ra, self.dec = self._park_radec()

    # time
    def now(self):
        from datetime import timedelta
        return (ct._when(self.when) + timedelta(seconds=self.t)).isoformat(timespec="seconds")

    def sleep(self, s):
        steps = max(1, int(s / 0.5))
        for _ in range(steps):
            self._step(s / steps)

    def _park_radec(self):
        return altaz_to_radec(*self.park_altaz, self.jd0 + self.t / 86400)

    def _step(self, dt):
        self.t += dt
        if self.limits_on and self.status in (1, 2, 4) and self._altaz()[1] < self.min_alt - 0.5:
            # Ekos altitude limit: stops motion below the limit (this is what broke the live park)
            parking = self.status == 4
            self.goal, self.status = None, 0
            if parking:
                self.park = 5
            self.log.insert(0, "Telescope altitude is below minimum altitude limit of 10. Aborting motion...")
            return
        if self.goal and self.status in (1, 2, 4):
            gr, gd = self.goal
            dra = ((gr - self.ra + 12) % 24 - 12) * 15
            ddec = gd - self.dec
            dist = math.hypot(dra, ddec)
            mv = self.slew * dt
            if dist <= mv:
                self.ra, self.dec = gr, gd
                self.goal = None
                if self.status == 4:
                    self.status, self.park = 5, 1
                    self.log.insert(0, "Mount is parked.")
                else:
                    self.status = 3
                    self.tracking = True
                    self.log.insert(0, "Slew complete. Tracking.")
            else:
                self.ra = (self.ra + dra / dist * mv / 15) % 24
                self.dec += ddec / dist * mv
        if self.park_goal == "unpark" and self.t >= self._unpark_at:
            self.park, self.status, self.park_goal = 4, 0, None
            self.log.insert(0, "Mount is unparked.")

    def _altaz(self):
        jd = self.jd0 + self.t / 86400
        lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
        alt, az = ct.altaz(self.ra, self.dec, jd, lat, lon)
        return az, alt

    def get(self, path, iface, prop):
        if path == P_MOUNT:
            return {"status": [self.status], "parkStatus": [self.park], "equatorialCoords": [self.ra, self.dec],
                    "horizontalCoords": list(self._altaz()), "opticalTrain": "Simulator", "altitudeLimits": [self.min_alt, 90.0],
                    "altitudeLimitsEnabled": self.limits_on, "logText": []}[prop]
        if path == P_EKOS:
            return {"indiStatus": [2], "ekosStatus": [2], "logText": self.log[:30]}[prop]
        if path == P_CAPTURE:
            return {"camera": "CCD Simulator", "logText": []}[prop]
        if path == P_ALIGN:
            if prop == "logText":
                return ["Solver Failed.", "Please check you have sufficient stars in the image"] \
                    if ("solve" in self.fail and self.align_end is not None and self.t > self.align_end - 6) else []
            if prop == "status":
                if self.align_end is None:
                    return [0]
                if self.t < self.align_end or "solve" in self.fail:
                    return [4]
                return [1]
            if prop == "fov":
                return [45.76, 36.61, 2.145]
            return []
        if path == P_FOCUS:
            return []
        raise RigError(f"fake: no property {prop}")

    def set(self, path, iface, prop, sig, value):
        if "limit_ignored" in self.fail:      # live rig: setter accepted but Ekos' motion check ignores it
            return
        if prop == "altitudeLimitsEnabled":
            self.limits_on = bool(value)
            return
        if prop == "altitudeLimits":
            self.min_alt = float(value[0])
            return
        raise RigError(f"fake: cannot set {prop}")

    def call(self, path, iface, method, sig="", *a, noreply=False, timeout=30):
        if path == P_MOUNT:
            if method in ("gotoTarget", "slew"):
                if self.park == 1:
                    self.log.insert(0, "Mount is parked. Unpark first.")
                    return False
                if method in self.fail:
                    self.log.insert(0, f"{method} rejected by driver.")
                    return False
                if self.ignore_next_goto:
                    self.ignore_next_goto = False
                    return True     # accepted, but the mount never moves
                if method == "gotoTarget":
                    name = a[0].replace("M ", "M")
                    pos = ct._position(name, None, None, "J2000", self.jd0 + self.t / 86400)
                    ra, dec = pos[2], pos[3]
                else:
                    ra, dec = float(a[0]), float(a[1])
                self.goal, self.status = (ra, dec), 2
                self.log.insert(0, f"Slewing to RA {ra:.3f} DE {dec:.2f}")
                return True
            if method == "abort":
                self.ignore_next_goto = "ignore_after_abort" in self.fail
                self.goal = None
                self.status = 0
                self.log.insert(0, "Slew/Track aborted.")
                return True
            if method == "park":
                if "park" in self.fail:
                    self.park = 5
                    return True
                self.goal, self.status, self.park = self._park_radec(), 4, 2
                return True
            if method == "unpark":
                self.park, self.park_goal, self._unpark_at = 3, "unpark", self.t + 1.0
                return True
        if path == P_INDI:
            if method == "getDevices":
                return ["Telescope Simulator", "CCD Simulator", "Focuser Simulator"]
            if method == "getProperties":
                return {"Telescope Simulator": ["Telescope Simulator.EQUATORIAL_EOD_COORD", "Telescope Simulator.TELESCOPE_TRACK_STATE"],
                        "CCD Simulator": ["CCD Simulator.CCD_EXPOSURE", "CCD Simulator.CCD_GAIN"],
                        "Focuser Simulator": ["Focuser Simulator.ABS_FOCUS_POSITION", "Focuser Simulator.FOCUS_MAX"]}[a[0]]
            if method == "setSwitch" and a[1] == "ON_COORD_SET":
                for e in ("SLEW", "TRACK", "SYNC"):
                    self.store[(a[0], a[1], e)] = "On" if e == a[2] else "Off"
                return True
            if method == "setSwitch":
                d = self.indi_defs(a[0]).get(a[1]) if not getattr(self, "no_indiserver", False) else None
                if d and a[2] in d["elements"] and a[3] == "On":
                    for e in d["elements"]:
                        self.store[(a[0], a[1], e)] = "On" if e == a[2] else "Off"
                elif getattr(self, "no_indiserver", False) and a[3] == "On":
                    for k in [k for k in self.store if k[:2] == (a[0], a[1])]:
                        self.store[k] = "Off"
                    self.store[(a[0], a[1], a[2])] = "On"
                if a[1] == "TELESCOPE_TRACK_MODE" and a[3] == "On":
                    self.track_mode = a[2]
                if a[1] == "RECORD_STREAM" and a[2] == "RECORD_DURATION_ON":
                    self.rec_end = self.t + getattr(self, "_rec_dur", 5)
                if a[1] == "TELESCOPE_TRACK_STATE":
                    self.tracking = a[2] == "TRACK_ON"
                    if not self.tracking and self.status == 3:
                        self.status = 0
                    elif self.tracking and self.status == 0:
                        self.status = 3
                return True
            if method == "getSwitch" and a[1] == "CONNECTION":
                return "Off" if a[0] in getattr(self, "disconnected", set()) else "On"
            if method == "getText":
                dev, prop, el = a
                if prop == "DEVICE_PORT":
                    return getattr(self, "mount_port", "/dev/ttyUSB0")
                if prop == "DRIVER_INFO":
                    return {"DRIVER_EXEC": {"Telescope Simulator": "indi_simulator_telescope", "CCD Simulator": "indi_simulator_ccd",
                                            "Focuser Simulator": "indi_simulator_focus"}.get(dev, "indi_x"), "DRIVER_VERSION": "1.0"}[el]
                if prop == "TIME_UTC" and el == "OFFSET":
                    return str(getattr(self, "utc_offset", -8))
                if prop == "TIME_UTC":
                    from datetime import datetime, timedelta, timezone
                    return (datetime.now(timezone.utc) + timedelta(seconds=getattr(self, "clock_skew", 0))).strftime("%Y-%m-%dT%H:%M:%S")
            if method == "getNumber" and a[1] == "GEOGRAPHIC_COORD":
                lat, lon, el = getattr(self, "geo", ct.SITES[ct.DEFAULT_SITE])
                return {"LAT": lat, "LONG": lon % 360, "ELEV": el}[a[2]]
            if method == "getSwitch":
                if (a[0], a[1], a[2]) in self.store:
                    return self.store[(a[0], a[1], a[2])]
                if a[1] == "CCD_VIDEO_STREAM":
                    return "Off"
                if a[1] == "TELESCOPE_TRACK_MODE":
                    return "On" if getattr(self, "track_mode", "TRACK_SIDEREAL") == a[2] else "Off"
                return "On" if self.tracking else "Off"
            if method == "setText" and a[1] == "RECORD_FILE":
                setattr(self, "_rec_" + a[2], a[3])
                return True
            if method == "setNumber" and a[1] == "GEOGRAPHIC_COORD":
                g = list(getattr(self, "geo", ct.SITES[ct.DEFAULT_SITE]))
                g[{"LAT": 0, "LONG": 1, "ELEV": 2}[a[2]]] = float(a[3]) if a[2] != "LONG" else (float(a[3]) + 180) % 360 - 180
                self.geo = tuple(g)
                return True
            if method == "setNumber" and a[1] == "EQUATORIAL_EOD_COORD":
                self.store[(a[0], a[1], a[2])] = float(a[3])
                return True
            if method == "setNumber":
                dev, prop, el, v = a
                d = self.indi_defs(dev).get(prop) if not getattr(self, "no_indiserver", False) else None
                if d and el in d["elements"] and not (prop in getattr(self, "sticky", ()) and el in self.sticky[prop]):
                    m = d["elements"][el]
                    self.store[(dev, prop, el)] = max(m["min"], min(m["max"], float(v))) if m.get("min") is not None else float(v)
                elif getattr(self, "no_indiserver", False):
                    self.store[(dev, prop, el)] = float(v)
                if prop == "CCD_EXPOSURE":
                    self._exp = v
                elif prop == "ABS_FOCUS_POSITION":
                    self._focus_goal = int(v)
                elif prop == "RECORD_OPTIONS" and el == "RECORD_DURATION":
                    self._rec_dur = v
                return True
            if method == "sendProperty":
                if a[1] == "EQUATORIAL_EOD_COORD" and self.store.get((a[0], "ON_COORD_SET", "SYNC")) == "On":
                    R = self.store.get((a[0], "EQUATORIAL_EOD_COORD", "RA"), self.ra)
                    D = self.store.get((a[0], "EQUATORIAL_EOD_COORD", "DEC"), self.dec)
                    o = getattr(self, "off", (0.0, 0.0))
                    self.off = (self.ra + o[0] - R, self.dec + o[1] - D)
                    self.ra, self.dec = R, D
                    self.syncs = getattr(self, "syncs", 0) + 1
                    return True
                if a[1] == "ON_COORD_SET":
                    return True
                if a[1] == "CCD_EXPOSURE":
                    self.exp_end = self.t + self._exp
                if a[1] == "ABS_FOCUS_POSITION":
                    self.focus_pos = self._focus_goal
                return True
            if method == "getPropertyState":
                if a[1] == "CCD_EXPOSURE":
                    if self.exp_end and self.t >= self.exp_end and getattr(self, "updir", None):
                        self._nfile = getattr(self, "_nfile", 0) + 1
                        while (self.updir / f"celestial_{self._nfile:03d}.fits").exists():   # never overwrite a real capture
                            self._nfile += 1
                        (self.updir / f"celestial_{self._nfile:03d}.fits").write_bytes(self._fake_fits())
                        self.exp_end = None
                    return "Busy" if self.exp_end and self.t < self.exp_end else "Ok"
                if a[1] == "RECORD_STREAM" and getattr(self, "rec_end", None):
                    if self.t >= self.rec_end:
                        d = Path(getattr(self, "_rec_RECORD_FILE_DIR", "/tmp"))
                        d.mkdir(parents=True, exist_ok=True)
                        hdr = b"LUCAM-RECORDER" + (0).to_bytes(4, "little") * 6 + int(self._rec_dur * 100).to_bytes(4, "little")
                        (d / (getattr(self, "_rec_RECORD_FILE_NAME", "rec") + ".ser")).write_bytes(hdr + b"\0" * 140)
                        self.rec_end = None
                        return "Ok"
                    return "Busy"
                return "Ok"
            if method == "getNumber":
                if (a[0], a[1], a[2]) in self.store:
                    return self.store[(a[0], a[1], a[2])]
                d = self.indi_defs(a[0]).get(a[1]) if not getattr(self, "no_indiserver", False) else None
                if d and a[2] in d["elements"] and isinstance(d["elements"][a[2]]["value"], (int, float)):
                    return float(d["elements"][a[2]]["value"])
                if a[1] == "ABS_FOCUS_POSITION":
                    return float(self.focus_pos)
                if a[1] == "FOCUS_MAX":
                    return float(self.focus_max)
            if method == "setText":
                if a[2] == "UPLOAD_DIR":
                    self.updir = Path(a[3])
                return True
            if method == "getBLOBFile":
                return ["", "", 0]
        if path == P_ALIGN:
            if method == "setSolverAction":
                self.solver_action = a[0]
                return None
            if method == "captureAndSolve":
                self.align_end = self.t + 8
                if getattr(self, "solver_action", 0) == 0 and getattr(self, "setup_err", None):
                    self.syncs = getattr(self, "syncs", 0) + 1
                    if self.syncs >= 2:          # 2+ sync points: the mount's model absorbs most of the setup error
                        self.setup_err = tuple(x * 0.05 for x in self.setup_err)
                return True
            if method == "getSolutionResult":
                if "solve" in self.fail:
                    return [-1e6, -1e6, -1e6]
                err = getattr(self, "setup_err", None)      # (tube_index, north_offset, tilt_c, tilt_s) degrees
                if not err:
                    return [12.3, self.ra * 15, self.dec, 2.15]
                jd = self.jd0 + self.t / 86400
                lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
                az_m, alt_m = self._altaz()
                d_alt, d_az = ca.model_error(alt_m, az_m, *err)
                ra_n, dec_n = ca.altaz_to_radec(alt_m + d_alt, (az_m + d_az) % 360, jd, lat, lon)
                ra0, dec0 = ca.date_to_j2000(ra_n, dec_n, jd)
                return [12.3, ra0 * 15, dec0, 2.15]
            if method == "abort":
                return None
            return None
        if path == P_FOCUS:
            if method == "start":
                self._focus_done = self.t + 15
                return True
            if method == "status":
                return [5] if self.t < self._focus_done else [1]
        if path == P_KSTARS and method == "getObjectDataXML":
            return ""
        if path == P_KSTARS and method == "getObjectPositionInfo":
            try:
                jd = self.jd0 + self.t / 86400
                pos = ct._position(a[0], None, None, "J2000", jd)
                lat, lon, _ = ct.SITES[ct.DEFAULT_SITE]
                alt, _az = ct.altaz(pos[2], pos[3], jd, lat, lon)
                return (f"<object><RA_Degrees>{pos[2] * 15}</RA_Degrees><Dec_Degrees>{pos[3]}</Dec_Degrees>"
                        f"<Altitude_Degrees>{alt}</Altitude_Degrees></object>")
            except (LookupError, ValueError):
                return ""
        raise RigError(f"fake: no method {method} on {path}")



def _m(m):
    return (f"{m.get('status')}, RA {m.get('ra_hours')}h Dec {m.get('dec_deg'):+}°, alt {m.get('alt_deg')}°, az {m.get('az_deg')}°"
            if isinstance(m, dict) and m.get("dec_deg") is not None else "")


def add_say(tool, r):
    """Every result carries one plain sentence of what was measured/done (models repeat it; nothing is invented)."""
    if not isinstance(r, dict) or r.get("say"):
        return r
    res = r.get("result")
    if res == "error" and r.get("error"):
        r["say"] = f"Error: {r.get('error')}"
        return r
    if tool == "where":
        r["say"] = f"Mount: {_m(r.get('mount'))}. {r.get('summary', '')}".strip()
    elif tool == "unpark":
        r["say"] = (f"Done: unparked; mount {_m(r.get('mount'))}." if res == "unparked" else f"Unpark failed: {res}.")
    elif tool == "park" and res == "aborted":
        r["say"] = (f"Park stopped: the motion was aborted (A button or Stop) and the mount is now {_m(r.get('mount'))}. "
                    "It is NOT parked; say park to finish parking.")
    elif tool == "unpark" and res == "aborted":
        r["say"] = f"Unpark stopped: aborted (A button or Stop); mount {_m(r.get('mount'))}."
    elif tool == "park":
        r["say"] = (f"Done: parked at alt {r['mount'].get('alt_deg')}°, az {r['mount'].get('az_deg')}°; altitude limit restored."
                    if res == "parked" else
                    (f"Park failed: the mount reports park state '{(r.get('mount') or {}).get('park')}' and is "
                     f"{_m(r.get('mount'))}. Last log: {(r.get('log') or ['none'])[-1].rstrip('.')}. {r.get('finding', '')}").strip())
    elif tool == "stop":
        r["say"] = (f"Stopped ({', '.join(r.get('aborted', []))}); mount {_m(r.get('mount'))}." if res == "stopped"
                    else f"{res}: the mount is still moving. Cut power to the mount now.")
    elif tool == "set_tracking":
        r["say"] = f"Done: tracking is {'on' if res == 'tracking' else 'off'}."
    elif tool == "capture":
        if res == "captured":
            fs = r.get("files", [])
            r["say"] = (f"Done: captured {r.get('count')} frame(s) of {r.get('exposure_s'):g} s"
                        + (f", saved as {fs[0]}" + (f" ... {fs[-1]}" if len(fs) > 1 else "") if fs else "") + ".")
        else:
            r["say"] = r.get("say") or f"Capture failed at frame {r.get('frame')} (state {r.get('state')})."
    elif tool == "plate_solve":
        if res == "solved":
            sol = r.get("solution", {})
            r["say"] = (f"Done: plate solved in {r.get('elapsed_s')} s (RA {sol.get('ra_hours_j2000')}h, Dec {sol.get('dec_deg_j2000')}°)"
                        + {"sync": ", mount synced to it.", "slew": ", re-centred on the target.", "solve": "."}.get(r.get("action"), "."))
        else:
            r["say"] = f"Plate solve failed: {r.get('likely_cause') or res}."
    elif tool == "autofocus":
        r["say"] = (f"Done: autofocus complete, focuser at {r.get('focuser_position')}." if res == "complete"
                    else f"Autofocus {res}: {r.get('likely_cause', 'see log')}.")
    elif tool == "focuser_move":
        r["say"] = (f"Done: focuser moved from {r.get('from')} to {r.get('position')}." if res == "moved"
                    else f"Focuser not moved: {r.get('reason', res)}.")
    elif tool == "rig_status":
        d = r.get("devices", {})
        r["say"] = (f"Connected: mount {d.get('mount') or 'none'}, camera {d.get('camera') or 'none'}, focuser {d.get('focuser') or 'none'}. "
                    f"Mount {_m(r.get('mount'))}.")
    elif tool in ("usb_check", "serial_check", "indi_status", "time_site_check"):
        pr = r.get("problems") or []
        label = {"usb_check": "USB check", "serial_check": "Serial check", "indi_status": "INDI check",
                 "time_site_check": "Time and site check"}[tool]
        if not pr:
            extra = ""
            if tool == "usb_check":
                c = (r.get("camera") or [{}])[0]
                extra = (f" Camera {c.get('product') or 'SVBONY'} at {c.get('speed_mbps')} Mb/s." if r.get("camera") else "")
            elif tool == "serial_check":
                extra = f" Ports: {', '.join(p['port'] for p in r.get('ports', [])) or 'none'}."
            elif tool == "indi_status":
                extra = " Connected: " + (", ".join(d["device"] for d in r.get("devices", []) if d.get("connected")) or "none") + "."
            elif tool == "time_site_check":
                st_ = r.get("site") or {}
                extra = (f" Mount UTC offset {r.get('mount_utc_offset_h', 'n/a')} h (laptop {r.get('system_utc_offset_h', 'n/a')} h)."
                         + (f" Site in use: {st_['lat']}, {st_['lon']}, {st_['elev_ft']} ft ({st_['near']})." if st_ else ""))
            r["say"] = f"{label}: no problems found.{extra}"
        else:
            r["say"] = f"{label} found {len(pr)} problem(s): " + " ".join(
                f"{i + 1}) {p['what']} (affects: {p['breaks']}). Fix: {p['fix']}." for i, p in enumerate(pr[:4]))
    elif tool == "frame_check":
        if res == "measured":
            core = (f"peak {r.get('peak_pct')}%, clipped {r.get('clipped_pct')}%" + (f", disc {r.get('disc_px')} px" if r.get("disc_px") else "")
                    if r.get("disc_px") is not None else
                    f"background {r.get('background_pct')}%, {r.get('stars_found', 0)} stars"
                    + (f", FWHM {r.get('fwhm_arcsec')}\", elongation {r.get('elongation')}" if r.get("fwhm_arcsec") else ""))
            if r.get("verdict") == "empty":
                core = "noise only, nothing in the frame"
            fix = [p["fix"] for p in r.get("problems", [])] + r.get("advice", [])
            r["say"] = (f"Frame{' of ' + r['target'] if r.get('target') else (' (looks like ' + {'moon': 'the Moon', 'planet': 'a planet'}[r['kind_detected']] + ')' if r.get('kind_detected') else '')}: {core}. "
                        + (("Meets the plan" if r.get("judged_against") == "target plan" else "Looks right") + ": keep these settings." if r.get("meets_plan") else
                           "Not there yet: " + "; ".join(r.get("misses", []) or [p["what"] for p in r.get("problems", [])])
                           + (". Do: " + "; ".join(dict.fromkeys(fix)) if fix else "") + "."))
            r["say"] += r.get("retry_note", "")
        else:
            r["say"] = r.get("say") or f"Frame check could not run: {res}."
    elif tool == "pointing_check":
        r["say"] = (f"Pointing error {r.get('error_arcmin')}′ (RA {r.get('error_ra_arcmin'):+}′, Dec {r.get('error_dec_arcmin'):+}′): {r.get('advice')}."
                    if res == "measured" else
                    f"Pointing check failed: the plate solve did not solve ({(r.get('plate_solve') or {}).get('likely_cause', 'see log')}). "
                    "Next: frame_check, then rig_doctor.")
    elif tool == "precheck":
        pr = r.get("problems") or []
        steps = "; ".join(r.get("physical_steps_to_confirm", [])[:3])
        if not pr:
            r["say"] = (f"Pre-check: everything measurable is ready (Sun {r.get('sun_alt_deg')}°). Confirm by hand: {steps}. "
                        f"Then unpark and run align_rig on {', '.join(s['name'] for s in r.get('alignment_stars', [])) or 'bright stars'}.")
        else:
            r["say"] = (f"Pre-check found {len(pr)} problem(s): " + " ".join(
                f"{i + 1}) {p['what']}. Fix: {p['fix']}." for i, p in enumerate(pr[:5]))
                + f" Also confirm by hand: {steps}.")
    elif tool == "align_rig":
        if res in ("aligned", "measured"):
            f = r.get("fit") or {}
            errs = ", ".join(f"{k} {v}′" for k, v in (r.get("errors_arcmin") or {}).items())
            v = r.get("verify") or {}
            r["say"] = (f"Done: {'aligned' if res == 'aligned' else 'measured'} on {len(r.get('stars', []))} stars "
                        f"(raw errors {errs}). Setup: north off {f.get('north_offset_deg')}°, tube {f.get('tube_index_deg')}°"
                        + (f", base tilt {f.get('base_tilt_deg')}°" if f.get("base_tilt_deg") is not None else "") + ". "
                        + (f"Verified on {v['star']}: {v['error_arcmin']}′ after syncing. " if v.get("error_arcmin") is not None else "")
                        + "Next time: " + " ".join(x[0].upper() + x[1:] + "." for x in r.get("fixes_for_next_setup", [])))
    elif tool == "read_logs":
        lines = r.get("ekos") or []
        r["say"] = "Latest log lines: " + (" | ".join(lines[:4]) if lines else "none.")
    return r

# --------------------------------------------------------------------------------------------- MCP server
_FAULTS = (
    (("SVB_ERROR_INVALID_INDEX", "Error Initializing the CCD", "Camera is offline"),
     "The camera was unplugged or moved to another USB port while its driver was running, so the driver lost it. "
     "Fix: keep it plugged in, then in Ekos press Stop INDI and Start INDI (Disconnect/Connect is not enough), and try again."),
    (("Failed to connect to port", "Error connecting to", "No such file or directory: '/dev/ttyUSB", "Port failure"),
     "The mount's serial cable was unplugged or changed port while the driver was running. "
     "Fix: plug it in, then in Ekos press Stop INDI and Start INDI, and try again."),
)


def _known_fault(r):
    """recognise driver errors with one known cause and put the plain fix first"""
    if not isinstance(r, dict) or r.get("result") in ("ok", "applied", "recorded", "captured", "on target"):
        return r
    blob = json.dumps({k: r.get(k) for k in ("log", "notes", "error", "state", "problems")}, default=str)
    for keys, fix in _FAULTS:
        if any(k in blob for k in keys):
            r["finding"] = fix
            r["say"] = fix + " (" + (r.get("say") or "").rstrip(".") + ".)"
            break
    return r


def build_server(rig=None):
    try:
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:
        from mcp.server.fastmcp import FastMCP as Server
    try:
        from mcp.types import ToolAnnotations
        ro = {"annotations": ToolAnnotations(readOnlyHint=True)}
        rw = {"annotations": ToolAnnotations(readOnlyHint=False, destructiveHint=False)}
    except Exception:  # noqa: BLE001
        ro = rw = {}
    mcp = Server("celestial-control")
    R = rig or Rig()

    MOTION = {"goto", "center_and_track", "park", "unpark", "center_bright", "capture", "record_video", "focus_measure",
              "frame_check", "plate_solve", "apply_settings", "set_track_mode", "set_tracking", "focuser_move", "autofocus",
              "drift_check"}

    def safe(fn, *a, **k):
        name = getattr(fn, "__name__", "")
        if name in MOTION:
            act = ops.active_job()
            if act:
                return {"result": "busy", "job": act["id"],
                        "say": f"A background job is running ({act.get('tool')}): say job status to follow it, or stop to abort it first."}
        try:
            R.sync_site()
        except Exception:   # noqa: BLE001
            pass
        try:
            r = fn(*a, **k)
        except (RigError, LookupError, ValueError) as e:
            r = {"result": "error", "error": str(e)}
        except Exception as e:   # noqa: BLE001  never a bare tool failure: say what broke
            import traceback as _tb
            r = {"result": "error", "error": f"{type(e).__name__}: {e}",
                 "where": _tb.format_exc().strip().splitlines()[-3:]}
        return _known_fault(add_say(getattr(fn, "__name__", ""), r))

    @mcp.tool(**ro)
    def rig_status() -> dict:
        """Connected devices, optical train, mount state, focuser position and recent Ekos log lines."""
        return safe(R.rig_status)

    @mcp.tool(**ro)
    def rig_doctor() -> dict:
        """Check the whole setup (devices, GSC for the simulator, plate-solve index files for the current camera field,
        Siril, altitude limit, capture folder). Call it when a solve, focus or stack fails, or when asked if all is ready."""
        return safe(R.rig_doctor)

    @mcp.tool(**ro)
    def where() -> dict:
        """Where the mount is actually pointing (measured) and the nearest catalog objects."""
        return safe(R.where)

    @mcp.tool(**rw)
    def goto(target: str = "", ra_hours: float | None = None, dec_deg: float | None = None) -> dict:
        """Slew to a target (name like Vega, M42, Jupiter, Draco) or J2000 RA/Dec. Enforces the Sun and 10° rules,
        unparks if needed, waits until the mount settles and verifies it is on target. Report its result as-is."""
        r = safe(R.goto, target, ra_hours, dec_deg)
        return _auto_apply(r, target)

    @mcp.tool(**rw)
    def center_and_track(target: str = "", ra_hours: float | None = None, dec_deg: float | None = None,
                         solve: bool = True, verify: bool = True) -> dict:
        """goto + tracking on + plate-solve and re-center (solve=true). Use for 'center and track X'.
        Then (verify=true, camera connected) takes a frame and confirms the target: shortens the exposure if it is
        overexposed or runs autofocus if it is soft, at most 2 fixes. Never moves the mount for this."""
        r = _auto_apply(safe(R.center_and_track, target, ra_hours, dec_deg, solve), target)
        return _visual_confirm(r, target, verify)

    def _visual_confirm(r, target, verify):
        """closed-loop frame check after a successful acquisition (CELESTIAL_VISUAL_GATE=0 turns it off)"""
        if not (verify and target and isinstance(r, dict)) or os.environ.get("CELESTIAL_VISUAL_GATE", "1") == "0":
            return r
        if r.get("result") not in ("on target", "centered", "on target, tracking", "on target (not plate-solved)"):
            return r
        try:
            import visual_gate as vg
            v = vg.acquire_confirm(R, safe, target)
        except Exception as e:   # noqa: BLE001  the gate must never turn a good acquisition into a crash
            v = {"result": "error", "error": f"{type(e).__name__}: {e}", "say": ""}
        r["visual_confirm"] = v
        if v.get("say"):
            r["say"] = (r.get("say") or add_say("center_and_track", dict(r)).get("say", "")).rstrip() + " " + v["say"]
        return r

    @mcp.tool(**ro)
    def verify_frame(fits_path: str, target: str = "", expected_fov_arcmin: float | None = None,
                     altitude_deg: float | None = None, moon_separation_deg: float | None = None,
                     vlm_url: str = "") -> dict:
        """Check one FITS frame: target visible, exposure (SNR, clipping) and focus, measured; optionally also asks
        a vision model (vlm_url, else CELESTIAL_VLM_URL). Falls back to the measured verdict if the model is offline.
        Reports verdict ON_TARGET/OVEREXPOSED/UNDEREXPOSED/DEFOCUSED/TRAILED/OFF_TARGET/EMPTY and the action."""
        import visual_gate as vg

        def run():
            meta = vg.target_meta_for(R, target) if target else {}
            meta.update({k: v for k, v in (("expected_fov_arcmin", expected_fov_arcmin), ("altitude_deg", altitude_deg),
                                           ("moon_separation_deg", moon_separation_deg)) if v is not None})
            return vg.verify_frame(fits_path, meta, vlm_url or os.environ.get("CELESTIAL_VLM_URL", vg.DEFAULT_VLM_URL))
        run.__name__ = "verify_frame"
        return safe(run)

    def _auto_apply(r, target):
        """after a successful goto to a NAMED target, set the camera/mount for it (CELESTIAL_AUTO_APPLY=0 turns off)"""
        if not target or os.environ.get("CELESTIAL_AUTO_APPLY", "1") == "0" or not isinstance(r, dict):
            return r
        if r.get("result") not in ("on target", "centered", "on target, tracking", "on target (not plate-solved)"):
            return r
        try:
            a = add_say("apply_settings", R.apply_settings(target, after_goto=True))
            r["settings"] = {k: a.get(k) for k in ("result", "items", "hands_steps")}
            r["say"] = (r.get("say") or add_say("goto", dict(r)).get("say", "")).rstrip() + " " + a.get("say", "")
        except Exception as e:   # noqa: BLE001
            r["settings"] = {"result": "error", "error": f"{type(e).__name__}: {e}"}
        return r

    @mcp.tool(**rw)
    def apply_settings(target: str, barlow: bool | None = None) -> dict:
        """Set camera, mount, focuser and KStars for a target tonight from its plan (site, date, altitude, Moon phase):
        bit depth, gain, exposure, video crop, binning, focal length, tracking rate. Reads every value back.
        goto already does this for named targets; use it when Rev says 'set up for X' / 'settings for X'.
        barlow=true/false overrides the plan's Barlow choice."""
        return safe(R.apply_settings, target, barlow)

    @mcp.tool(**rw)
    def stop() -> dict:
        """EMERGENCY: abort all mount and focuser motion, then confirm the mount has stopped."""
        return safe(R.stop)

    @mcp.tool(**rw)
    def park() -> dict:
        """Park the mount and wait until it reports parked."""
        return safe(R.park)

    @mcp.tool(**rw)
    def unpark() -> dict:
        """Unpark the mount and wait until it reports unparked."""
        return safe(R.unpark)

    @mcp.tool(**rw)
    def set_tracking(enabled: bool = True) -> dict:
        """Turn sidereal tracking on or off and confirm the new state."""
        return safe(R.set_tracking, enabled)

    @mcp.tool(**rw)
    def capture(exposure_s: float = 1.0, gain: float | None = None, count: int = 1) -> dict:
        """Take light frames with the main camera; waits for each and returns the file paths."""
        return safe(R.capture, exposure_s, gain, count)

    @mcp.tool(**rw)
    def center_bright(exposure_s: float = 0.005, gain: float | None = None) -> dict:
        """Centre the Moon or a planet in the camera without plate solving (bright-disc centroid + nudges).
        Use after goto Moon/planet. exposure_s ~0.002-0.01 for the Moon, ~0.01-0.05 for planets."""
        return safe(R.center_bright, exposure_s, gain)

    @mcp.tool(**rw)
    def focus_measure(exposure_s: float = 0.005, gain: float | None = None, reset: bool = False) -> dict:
        """Manual focus helper: takes one frame, measures sharpness, compares with earlier readings and says
        which way to turn the knob. reset=true starts a new focus session (new target or exposure)."""
        return safe(R.focus_measure, exposure_s, gain, reset)

    @mcp.tool(**rw)
    def stack(path: str = "", keep_pct: float = 25.0, name: str = "") -> dict:
        """Stack images. path = a .ser video (Moon/planets: keeps the sharpest keep_pct %, aligns, sharpens) or a
        folder of FITS frames (deep sky: Siril debayer + register + stack + stretch). Empty path = the newest video
        from the last 2 h, otherwise the frames in ~/Pictures/Celestial."""
        return safe(R.stack, path, keep_pct, name)

    @mcp.tool(**rw)
    def set_track_mode(mode: str = "sidereal") -> dict:
        """Tracking rate: sidereal (stars, DSOs, planets) or lunar (the Moon). Solar is always refused."""
        return safe(R.set_track_mode, mode)

    @mcp.tool(**rw)
    def record_video(seconds: float | None = None, exposure_ms: float | None = None, gain: float | None = None,
                     roi: list[int] | None = None, name: str = "", clips: int = 1) -> dict:
        """Record a SER video for lucky imaging of the Moon or a planet. Leave exposure_ms/roi empty to use the
        current target's applied settings. roi=[w,h] crops the centre. Returns file, frames, fps and the
        exposure read back from the camera."""
        if (clips or 1) > 1 or (seconds or 0) > 40:
            return _job("record_video", {"seconds": seconds, "exposure_ms": exposure_ms, "gain": gain, "roi": roi,
                                         "name": name, "clips": clips})
        return safe(R.record_video, seconds, exposure_ms, gain, roi, name, clips)

    @mcp.tool(**rw)
    def drift_check(seconds: float = 60, exposure_s: float | None = None) -> dict:
        """Measure tracking drift: two frames `seconds` apart, how far the bright target moved (px/min, arcsec/min)
        and how long until it slides 10% of the frame. Use for 'is it drifting / check tracking / how good is tracking'."""
        if (seconds or 0) > 25:
            return _job("drift_check", {"seconds": seconds, "exposure_s": exposure_s})
        return safe(R.drift_check, seconds, exposure_s)

    @mcp.tool(**rw)
    def plate_solve(action: str = "sync", ra_hours: float | None = None, dec_deg: float | None = None) -> dict:
        """Capture and plate-solve. action: sync (correct the mount model), slew (re-center on ra/dec), solve (report only)."""
        return safe(R.plate_solve, action, ra_hours, dec_deg)

    @mcp.tool(**rw)
    def autofocus() -> dict:
        """Run Ekos autofocus on the active optical train and report the result and focuser position."""
        return safe(R.autofocus)

    @mcp.tool(**rw)
    def focuser_move(steps: int | None = None, position: int | None = None) -> dict:
        """Move the focuser by steps (relative) or to position (absolute), within its limits, and confirm."""
        return safe(R.focuser_move, steps, position)

    @mcp.tool(**ro)
    def usb_check() -> dict:
        """Debug the camera link: is the SVBONY camera on USB, link speed, permissions, udev rule, autosuspend,
        USB resets/over-current in the kernel log, laptop power. Use when the camera won't connect or drops out."""
        return safe(R.usb_check)

    @mcp.tool(**ro)
    def serial_check() -> dict:
        """Debug the mount link: /dev/ttyUSB*/ttyACM* ports, your dialout access, which program holds the port,
        ModemManager/brltty, and whether the mount driver's port matches. Use when the mount won't connect."""
        return safe(R.serial_check)

    @mcp.tool(**ro)
    def indi_status() -> dict:
        """INDI health: indiserver and drivers running, each device connected or not, driver versions,
        recent errors from the Ekos log. Use when a device is missing, greyed out or in Alert."""
        return safe(R.indi_status)

    @mcp.tool(**ro)
    def time_site_check() -> dict:
        """System clock (NTP) and timezone, mount clock error in seconds, mount site vs the observing site in km.
        Use when gotos land off target or objects show at the wrong altitude."""
        return safe(R.time_site_check)

    @mcp.tool(**rw)
    def frame_check(path: str = "", target: str = "", exposure_s: float | None = None, gain: float | None = None,
                    kind: str = "") -> dict:
        """Take a test frame (or measure `path`; path="last" = newest captured frame) and judge it. To apply its
        advice ("do it", "go", "try that"), call frame_check again with the same target and NO exposure_s: the tool uses
        the exposure it advised. Only pass exposure_s when Rev says a number. Judges: background, noise, peak, clipping, star count,
        FWHM in arcsec, star elongation (trailing), disc size for Moon/planets, against the target's plan.
        Says what to change (exposure, gain, focus, tracking). Use for 'is this exposure right?', 'is it in focus?',
        'why is my picture bad?'. kind: moon, planet, star, deep_sky (taken from the target if omitted)."""
        return safe(R.frame_check, path, target, exposure_s, gain, kind)

    @mcp.tool(**rw)
    def pointing_check() -> dict:
        """Plate-solve where the camera really points and compare with the mount's position: error in arcmin
        and what to do (sync, or check time/site/level). Use when a goto misses the target."""
        return safe(R.pointing_check)

    @mcp.tool(**ro)
    def target_plan(target: str, when: str = "") -> dict:
        """Will the rig get a good picture of this target tonight, and how: best time and altitude, Moon interference,
        size on the sensor (native or 3x Barlow, mosaic panels), longest sub (alt-az field rotation) or video
        (planet rotation), starting settings, what a good preview must measure, and a verdict
        (excellent/good/fair/poor/not tonight) with reasons. Use before imaging anything, or for 'can I photograph X?'."""
        return safe(cp.target_plan, target, when)

    @mcp.tool(**ro)
    def precheck() -> dict:
        """Before the first goto of a night: runs every readiness check at once (INDI devices, camera USB and power,
        mount serial, clock and site, index files and altitude limit, park state, is it dark enough) and lists the
        physical steps Rev confirms by hand (base level, tube level, true north). Use for 'pre-check', 'are we ready
        to start', 'before we begin'."""
        return safe(R.precheck)

    @mcp.tool(**rw)
    def align_rig(stars: int = 3, sync: bool = True) -> dict:
        """Automatic alignment with the camera: picks 2-4 bright stars spread around the sky, slews to each and
        plate-solves to measure the pointing error, works out what was off in the setup (park not on true north,
        tube not level, base tilted, with how much and which way), then syncs on each star and verifies with a
        fresh goto. Use for 'align', 'calibrate the mount', 'how good is my setup'. Needs a dark sky and the camera."""
        return _job("align_rig", {"stars": stars, "sync": sync})

    def _job(tool, kw):
        act = ops.active_job()
        if act:
            return {"result": "busy", "job": act["id"], "say": f"Another job is running ({act.get('tool')}): say job status, or stop to abort it."}
        try:
            r = ops.start(tool, kw, __file__, inline_rig=R if isinstance(R.bus, FakeBus) else None)
        except Exception as e:   # noqa: BLE001
            r = {"result": "error", "error": f"{type(e).__name__}: {e}", "say": f"Could not start {tool}: {e}"}
        return r

    @mcp.tool(**rw)
    def find_target(target: str = "Moon", radius_deg: float = 1.0) -> dict:
        """Point at a bright target even when pointing is off: goto, then search a spiral of camera-field steps until
        it appears, centre it and sync the mount on it so later gotos are corrected. Runs in the background.
        Use for 'find the Moon', 'I can't see it', 'search for Jupiter', 'it's not in the frame'."""
        return _job("find_target", {"target": target, "radius_deg": radius_deg})

    @mcp.tool(**rw)
    def lock_on(target: str = "", minutes: float = 5, interval_s: float = 15) -> dict:
        """Keep the bright target centred for N minutes: measure, correct, repeat (closed loop on the camera image).
        Finds the target first if it is not in the frame. Covers lunar motion and tracking drift. Runs in the background.
        Use for 'lock on the Moon', 'keep it centred', 'hold Jupiter', 'follow the Moon for 10 minutes'."""
        return _job("lock_on", {"target": target, "minutes": minutes, "interval_s": interval_s})

    @mcp.tool(**rw)
    def set_site(lat: str, lon: str, elev: str = "0", name: str = "here") -> dict:
        """Set the observing site from a phone or car GPS reading. Accepts 34°03'08" N / -118.244 / 118 14 37 W and
        '305 ft' or metres. Writes it to the mount (read back) and to all sky maths. Use for 'we're at ...', 'set the site', 'new location'."""
        return safe(R.set_site, lat, lon, elev, name)

    @mcp.tool(**ro)
    def north_guide() -> dict:
        """How to find true north without a compass right now: the shadow direction (daytime), solar noon, or Polaris (night).
        Use for 'where is true north', 'how do I point north', 'is my compass right'."""
        return safe(R.north_guide)

    @mcp.tool(**rw)
    def home_confirm() -> dict:
        """Rev confirms the tube was level and pointing north when the mount was switched on (needed once per
        Start INDI before any goto). Use for 'mount is home', 'it's level and north', 'home is set'."""
        return safe(R.home_confirm)

    @mcp.tool(**ro)
    def job_status(job_id: str = "") -> dict:
        """Progress or result of the background job (alignment, search, lock-on, long video). Empty = the latest job."""
        return add_say("job_status", ops.status(job_id))

    @mcp.tool(**rw)
    def unwind_cables() -> dict:
        """Turn the mount back toward where the cables were straight (90° steps). Use for 'unwind the cables'."""
        return _job("unwind_cables", {})

    @mcp.tool(**rw)
    def cable_status(straight_now: bool = False) -> dict:
        """How far the cables are wound (azimuth turned since straight). straight_now=true after straightening them by hand."""
        return safe(R.cable_status, straight_now)

    @mcp.tool(**ro)
    def read_logs(lines: int = 30, module: str = "", contains: str = "") -> dict:
        """Recent KStars/Ekos log lines (newest first). module: Ekos, Mount, Align, Capture, Focus. Use to diagnose failures."""
        return safe(R.read_logs, lines, module, contains)

    @mcp.tool(**rw)
    def run_session(target: str, total_integration_s: float = 120.0,
                    sub_exposure_s: float | None = None, gain: int | None = None,
                    sharpness_floor_ratio: float = 0.70, recenter_threshold_pct: float = 25.0,
                    max_consecutive_rejects: int = 5, verify: bool = True,
                    output_dir: str | None = None) -> dict:
        """Drift-guarded live stacking session: closed-loop capture with lucky-frame rejection, automatic
        recentering on drift, and live alignment+stacking. Alt-az field rotation caps the sub-exposure.
        Aborts on altitude floor, cloud-out, or acquisition failure. Returns the stacked FITS and PNG."""
        import session_engine as se
        return se.run_session(target, total_integration_s, sub_exposure_s, gain,
                              sharpness_floor_ratio, recenter_threshold_pct,
                              max_consecutive_rejects, verify, output_dir,
                              _rig=R, _safe=safe)

    @mcp.tool(**rw)
    def set_optical_profile(profile: str) -> dict:
        """Switch the active optical profile: wide_dso (0.5x reducer, 250mm f/2.2), native_dso (prime focus,
        500mm f/4.4), or planetary_3x (3x Barlow, 1500mm f/13.2). Updates focal length, FOV, pixel scale,
        field-rotation exposure cap, and INDI TELESCOPE_INFO if connected. Reports the new profile's numbers."""
        import rig_profiles as rp

        def _switch():
            prof = rp.set_active(profile)
            dev = R.devices()
            cam = dev.get("camera")
            if cam:
                try:
                    R.bus.call(P_INDI, I_INDI, "setNumber", "sssd",
                               cam, "SCOPE_INFO", "FOCAL_LENGTH", float(prof["focal_mm"]))
                    R.bus.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "SCOPE_INFO")
                except (RigError, Exception):
                    pass
                try:
                    R.bus.call(P_INDI, I_INDI, "setNumber", "sssd",
                               cam, "TELESCOPE_INFO", "TELESCOPE_FOCAL_LENGTH", float(prof["focal_mm"]))
                    R.bus.call(P_INDI, I_INDI, "setNumber", "sssd",
                               cam, "TELESCOPE_INFO", "TELESCOPE_APERTURE", float(prof["aperture_mm"]))
                    R.bus.call(P_INDI, I_INDI, "sendProperty", "ss", cam, "TELESCOPE_INFO")
                except (RigError, Exception):
                    pass
            finder = rp.finder_compute()
            finder_connected = rp.finder_available(R.bus)
            say = (f"Optical profile switched to {prof['label']}: {prof['focal_mm']}mm f/{prof['f_ratio']}, "
                   f"{prof['pixel_scale_arcsec']}\"/px, FOV {prof['fov_deg'][0]}° × {prof['fov_deg'][1]}°.")
            if prof.get("exposure_cap_s"):
                say += f" Exposure capped at {prof['exposure_cap_s'] * 1000:g} ms for planetary."
            if finder:
                say += f" Finder ({finder['camera']}) is {'connected' if finder_connected else 'not connected'}."
            return {"result": "switched", "profile": prof, "finder": finder,
                    "finder_connected": finder_connected, "say": say}
        _switch.__name__ = "set_optical_profile"
        return safe(_switch)

    return mcp


# --------------------------------------------------------------------------------------------- CLI
def _probe():
    b, r = DBus(), Rig()
    print("devices:", r.devices())
    for dev in b.call(P_INDI, I_INDI, "getDevices") or []:
        props = b.call(P_INDI, I_INDI, "getProperties", "s", dev) or []
        print(f"  {dev}: {len(props)} properties, e.g. {props[:8]}")
    print("mount raw:", {p: b.get(P_MOUNT, I_MOUNT, p) for p in ("status", "parkStatus", "equatorialCoords", "horizontalCoords", "slewStatus", "opticalTrain")})
    print("mount decoded:", r.mount_state())
    print("align status raw:", b.get(P_ALIGN, I_ALIGN, "status"), "fov:", b.get(P_ALIGN, I_ALIGN, "fov"))
    print("kstars getObjectDataXML('Vega'):", (b.call(P_KSTARS, I_KSTARS, "getObjectDataXML", "s", "Vega") or "")[:800])
    print("kstars getObjectPositionInfo('Vega'):", (b.call(P_KSTARS, I_KSTARS, "getObjectPositionInfo", "s", "Vega") or "")[:800])
    print("lookup parsed:", r._kstars_lookup("Vega"))
    print("log file:", _latest_log_file())


def _probe_motion():
    b, r = DBus(), Rig()
    devs = r.devices()
    if not all("Simulator" in (d or "") for d in (devs["mount"], devs["camera"])):
        sys.exit(f"refusing: --probe-motion is simulator-only, devices are {devs}")

    def watch(label, secs):
        for _ in range(int(secs)):
            print(f"  {label:10s} status={b.get(P_MOUNT, I_MOUNT, 'status')} park={b.get(P_MOUNT, I_MOUNT, 'parkStatus')} "
                  f"eq={[round(x, 3) for x in b.get(P_MOUNT, I_MOUNT, 'equatorialCoords')]}")
            time.sleep(1)
    print("unpark ->", b.call(P_MOUNT, I_MOUNT, "unpark")); watch("unpark", 4)
    print("gotoTarget Vega ->", b.call(P_MOUNT, I_MOUNT, "gotoTarget", "s", "Vega")); watch("slew", 6)
    print("abort ->", b.call(P_MOUNT, I_MOUNT, "abort")); watch("abort", 3)
    print("gotoTarget Vega ->", b.call(P_MOUNT, I_MOUNT, "gotoTarget", "s", "Vega")); watch("slew", 40)
    eq = b.get(P_MOUNT, I_MOUNT, "equatorialCoords")
    j2000 = (18.6156, 38.7837)
    jnow = ct.precess_j2000_to_date(*j2000, ct.julian_day(ct._when("")))
    print(f"EPOCH CHECK: mount reports {eq[0]:.4f}h {eq[1]:+.3f}  |  Vega J2000 {j2000[0]:.4f}h {j2000[1]:+.3f}  "
          f"|  Vega JNow {jnow[0]:.4f}h {jnow[1]:+.3f}  -> closer to "
          + ("JNow" if ct.separation(eq[0], eq[1], *jnow) < ct.separation(eq[0], eq[1], *j2000) else "J2000"))
    print("park ->", b.call(P_MOUNT, I_MOUNT, "park")); watch("park", 40)
    print("Now run: python celestial_control.py --tool goto Vega   (full guarded path)")


def _selftest():
    def show(name, res):
        print(f"\n## {name}\n" + json.dumps(res, indent=1, default=str)[:900])
    r = Rig(FakeBus(when="2026-12-18T19:00:00", parked=True))
    show("status", r.rig_status())
    show("goto Vega (parked first)", r.goto("Vega"))
    show("where", r.where())
    show("goto M42 at 19:00 (low)", r.goto("M42"))
    show("goto Sun", r.goto("Sun"))
    show("center_and_track Draco", r.center_and_track("Draco"))
    show("capture 2x5s gain 120", r.capture(5, gain=120, count=2))
    show("focuser +500", r.focuser_move(steps=500))
    show("autofocus", r.autofocus())
    show("park", r.park())
    r2 = Rig(FakeBus(parked=False, fail={"gotoTarget"}))
    show("goto Vega when gotoTarget is rejected (falls back to coordinates)", r2.goto("Vega"))
    r4 = Rig(FakeBus(parked=False))
    r4.bus.limits_on = True
    show("park with Ekos 10° limit on (live failure)", r4.park())
    show("goto Vega from a tube-level park (below the limit)", r4.goto("Vega"))
    r5 = Rig(FakeBus(parked=False, fail={"ignore_after_abort"}))
    r5.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", 14.0, 60.0); r5.bus.sleep(3); r5.stop()
    show("goto Vega right after an abort (live failure: first goto ignored)", r5.goto("Vega"))
    r6 = Rig(FakeBus(parked=False, fail={"limit_ignored"}))
    show("park when Ekos ignores the limit switch (live)", r6.park())
    r7 = Rig(FakeBus(parked=False, fail={"solve"}))
    show("center_and_track Vega with no stars in frame (live)", r7.center_and_track("Vega"))
    r3 = Rig(FakeBus(parked=False))
    r3.bus.call(P_MOUNT, I_MOUNT, "slew", "dd", 18.6, 38.8)
    r3.bus.sleep(2)
    show("stop mid-slew", r3.stop())


if __name__ == "__main__":
    if "--job" in sys.argv:
        ops._run(sys.argv[sys.argv.index("--job") + 1], Rig())
        sys.exit(0)
    if "--selftest" in sys.argv:
        STATE_FILE = Path("/tmp/celestial-selftest-session.json")   # never touch the real focus/advice state
        STATE_FILE.unlink(missing_ok=True)
        ops.JOBS_DIR = Path("/tmp/celestial-selftest-jobs")              # nor the real job list / cable counter
        ops.CABLE_FILE = Path("/tmp/celestial-selftest-cable.json")
        ops.CABLE_FILE.unlink(missing_ok=True)
        HOME_FILE = Path("/tmp/celestial-selftest-home.json")
        _selftest()
    elif "--probe" in sys.argv:
        _probe()
    elif "--probe-motion" in sys.argv:
        _probe_motion()
    elif "--tool" in sys.argv:
        i = sys.argv.index("--tool")
        name, args = sys.argv[i + 1], sys.argv[i + 2:]

        def num(x):
            for f in (int, float):
                try:
                    return f(x)
                except ValueError:
                    pass
            return {"true": True, "false": False}.get(x.lower(), x)
        args = [num(x) for x in args]
        print(json.dumps(getattr(Rig(), name)(*args), indent=1, default=str))
    else:
        build_server().run()
