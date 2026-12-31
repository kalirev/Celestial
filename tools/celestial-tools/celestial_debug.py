#!/usr/bin/env python3
"""
celestial_debug: measurements for when something on the rig doesn't work (stdlib only, read-only).

  usb_scan(root)          SVBONY camera + USB-serial adapters from /sys: speed, autosuspend, node permissions, udev rule
  serial_scan(root)       /dev/ttyUSB*/ttyACM*: exists, by-id name, your access (dialout), which process holds it, ModemManager/brltty
  kernel_usb_events()     recent USB resets / disconnects / over-current from the kernel log (cable and power problems)
  power_state(root)       laptop on AC or battery, battery %
  processes(root)         indiserver and indi_* drivers that are running
  frame_analyse(path, scale, kind)   background, noise, peak, clipping, stars, FWHM, elongation -> verdict + exposure advice

Each returns plain numbers plus `problems` (what / breaks / fix). celestial_control turns them into tools with a `say` line.
"""
import array
import grp
import json
import math
import os
import pwd
import re
import struct
import subprocess
from pathlib import Path

SVBONY_VID = "f266"
SERIAL_VIDS = {"067b": "Prolific PL2303", "0403": "FTDI", "1a86": "QinHeng CH340", "10c4": "Silicon Labs CP210x",
               "2341": "Arduino", "1546": "u-blox GPS"}
CAL_LOG = Path(os.environ.get("CELESTIAL_CAL_LOG", "~/.local/share/celestial/calibration.jsonl")).expanduser()


_access = os.access      # data generation swaps this for a mode-bit check (the sandbox runs as root)
_user = lambda: pwd.getpwuid(os.getuid()).pw_name          # noqa: E731
_groups = lambda: sorted({grp.getgrgid(g).gr_name for g in os.getgroups()})   # noqa: E731


def _rd(p):
    try:
        return Path(p).read_text().strip()
    except OSError:
        return None


def _run(cmd, timeout=8):
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.TimeoutExpired) as e:
        return 127, "", str(e)


def _disp(p, root):
    """show /dev/... paths as the user sees them, even when reading a test root"""
    p, r = str(p), str(root).rstrip("/")
    return "/" + p[len(r):].lstrip("/") if r and p.startswith(r + "/") else p


def _p(what, breaks, fix):
    return {"what": what, "breaks": breaks, "fix": fix}


# ------------------------------------------------------------------------------------------------ USB
def _usb_devices(root):
    out = []
    base = Path(root, "sys/bus/usb/devices")
    for d in sorted(base.glob("*")) if base.exists() else []:
        vid = _rd(d / "idVendor")
        if not vid:
            continue
        bus, dev = _rd(d / "busnum"), _rd(d / "devnum")
        out.append({"sysfs": d.name, "vid": vid, "pid": _rd(d / "idProduct"), "maker": _rd(d / "manufacturer"),
                    "product": _rd(d / "product"), "speed_mbps": _rd(d / "speed"),
                    "autosuspend": _rd(d / "power/control"),
                    "node": str(Path(root, f"dev/bus/usb/{int(bus):03d}/{int(dev):03d}")) if bus and dev else None})
    for d in out:
        d["node_path"] = _disp(d["node"], root) if d["node"] else None
    return out


def _udev_rules(root, words):
    hits = []
    for d in ("etc/udev/rules.d", "usr/lib/udev/rules.d", "lib/udev/rules.d"):
        p = Path(root, d)
        for f in sorted(p.glob("*.rules")) if p.exists() else []:
            try:
                txt = f.read_text(errors="replace").lower()
            except OSError:
                continue
            if any(w in txt or w in f.name.lower() for w in words):
                hits.append(str(f))
    return hits


def usb_scan(root="/"):
    devs = _usb_devices(root)
    cams = [d for d in devs if d["vid"] == SVBONY_VID]
    serial = [dict(d, chip=SERIAL_VIDS[d["vid"]]) for d in devs if d["vid"] in SERIAL_VIDS]
    rules = _udev_rules(root, ["f266", "svbony"])
    problems = []
    for c in cams:
        node = c.get("node")
        c["node_access"] = bool(node and _access(node, os.R_OK | os.W_OK))
        if node and Path(node).exists() and not c["node_access"]:
            problems.append(_p(f"camera USB node {c['node_path']} is not read/write for you", "INDI can see the camera but not open it",
                               "install the SVBONY udev rule (indi-svbony / libsvbony package), then unplug and replug the camera"))
        if c.get("autosuspend") == "auto":
            problems.append(_p("USB autosuspend is on for the camera", "video and long sessions can drop the camera mid-capture",
                               f"echo on | sudo tee /sys/bus/usb/devices/{c['sysfs']}/power/control (run it yourself; lasts until unplug)"))
        if c.get("speed_mbps") and float(c["speed_mbps"]) < 480:
            problems.append(_p(f"camera linked at {c['speed_mbps']} Mb/s (below USB 2.0 high speed)", "frame rate, video",
                               "use a different cable/port, plug straight into the laptop (no unpowered hub)"))
    if not cams:
        problems.append(_p("no SVBONY camera on USB (vendor f266)", "everything the camera does",
                           "check the cable at both ends, try another port; then run usb_check again"))
    elif not rules:
        problems.append(_p("no udev rule mentioning SVBONY/f266", "camera access without root",
                           "install the indi-svbony (or libsvbony) package, which ships the rule"))
    for s in serial:
        if s.get("autosuspend") == "auto":
            s["note"] = "autosuspend on (usually fine for serial)"
    for c in cams + serial:
        c.pop("node", None)
    rules = [_disp(r, root) for r in rules]
    return {"camera": cams, "serial_adapters": serial, "udev_rules": rules, "problems": problems,
            "all_usb": [f"{d['vid']}:{d['pid']} {d.get('maker') or ''} {d.get('product') or ''}".strip() for d in devs]}


# ------------------------------------------------------------------------------------------------ serial
def _holders(root, dev_paths):
    held = {p: [] for p in dev_paths}
    proc = Path(root, "proc")
    for pd in proc.glob("[0-9]*") if proc.exists() else []:
        try:
            fds = list((pd / "fd").iterdir())
        except OSError:
            continue
        for fd in fds:
            try:
                tgt = os.readlink(fd)
            except OSError:
                continue
            if tgt in held:
                comm = _rd(pd / "comm") or "?"
                if comm not in held[tgt]:
                    held[tgt].append(f"{comm} (pid {pd.name})")
    return held


def _service_active(name):
    rc, out, _ = _run(["systemctl", "is-active", name], timeout=4)
    return out.strip() == "active"


def serial_scan(root="/"):
    ports = sorted(str(p) for pat in ("dev/ttyUSB*", "dev/ttyACM*") for p in Path(root).glob(pat))
    byid = {}
    bid = Path(root, "dev/serial/by-id")
    for link in sorted(bid.iterdir()) if bid.exists() else []:
        try:
            byid[str(Path(root, "dev", os.readlink(link).split("/")[-1]))] = link.name
        except OSError:
            pass
    user, groups = _user(), _groups()
    try:
        in_dialout_db = user in grp.getgrnam("dialout").gr_mem or "dialout" in groups
    except KeyError:
        in_dialout_db = "dialout" in groups
    held = _holders(root, ports)
    out_ports, problems = [], []
    for p in ports:
        acc = _access(p, os.R_OK | os.W_OK)
        dp = _disp(p, root)
        out_ports.append({"port": dp, "by_id": byid.get(p), "you_can_open": acc, "held_by": held.get(p, [])})
        if not acc:
            problems.append(_p(f"{dp} is not read/write for you", "the mount driver cannot talk to the mount",
                               ("you are in dialout in /etc/group but this login session predates it: log out and back in"
                                if in_dialout_db and "dialout" not in groups else
                                f"sudo usermod -aG dialout {user}  (run it yourself), then log out and back in")))
        others = [h for h in held.get(p, []) if not h.startswith("indi")]
        if others:
            problems.append(_p(f"{dp} is held by {', '.join(others)}", "the mount driver gets 'port busy' or garbage",
                               "close that program; if it is ModemManager: sudo systemctl stop ModemManager (run it yourself)"))
    if not ports:
        problems.append(_p("no /dev/ttyUSB* or /dev/ttyACM* port", "mount control over serial",
                           "plug in the mount's USB-serial cable, power the mount, then run serial_check again"))
    mm = _service_active("ModemManager")
    if mm and ports:
        problems.append(_p("ModemManager is running", "it probes new serial ports and can grab the mount's port for seconds",
                           "sudo systemctl disable --now ModemManager (run it yourself) if you use no mobile modem"))
    if _service_active("brltty"):
        problems.append(_p("brltty is running", "it claims CH340/CP210x serial adapters as braille displays",
                           "sudo systemctl disable --now brltty (run it yourself) unless you use a braille display"))
    return {"ports": out_ports, "user": user, "session_groups": groups, "dialout_in_session": "dialout" in groups,
            "dialout_in_group_file": in_dialout_db, "modemmanager_active": mm, "problems": problems}


def kernel_usb_events(lines=300, ports=None):
    """USB resets / disconnects / over-current from this boot's kernel log, counted ONLY for the given USB ports
    (sysfs names like '1-2' of the camera and serial adapter). Other devices' events (keyboard, suspend) are ignored."""
    ports = [p for p in (ports or []) if p]
    if not ports:
        return {"available": True, "usb_resets": 0, "disconnects": 0, "over_current": 0, "recent": [],
                "note": "no camera or serial adapter plugged in, so no USB events to judge", "problems": []}
    rc, out, err = _run(["journalctl", "-k", "-b", "-n", str(lines), "--no-pager", "-o", "short-monotonic"])
    if rc != 0 or not out:
        return {"available": False, "note": (err or "kernel log not readable as this user").strip()[:200], "problems": []}
    mine = re.compile(r"usb (" + "|".join(re.escape(p) for p in ports) + r")(?![\d.])", re.I)
    ev = [l.strip() for l in out.splitlines() if mine.search(l) or "over-current" in l.lower()]
    def _t(l):
        m = re.match(r"\[\s*([\d.]+)\]", l)
        return float(m.group(1)) if m else None
    rts = [_t(l) for l in ev if re.search(r"reset .*speed", l, re.I)]
    resets = len(rts)
    discs = sum(1 for l in ev if "disconnect" in l.lower())
    oc = sum(1 for l in ev if "over-current" in l.lower())
    # a driver opening the camera resets it several times within seconds: one burst = one connect, not a fault.
    # Bursts = resets more than 30 s apart. A fault shows as repeated bursts while the session is running.
    bursts, last = [], None
    for t in rts:
        if t is None or last is None or t - last > 30:
            bursts.append(t)
        last = t if t is not None else last
    try:
        up = float(open("/proc/uptime").read().split()[0])
    except (OSError, ValueError):
        up = None
    recent = [b for b in bursts if b is not None and up is not None and up - b <= 1800] if up else bursts
    probs = []
    if len(recent) >= 3 or oc:
        probs.append(_p(f"kernel log: {len(recent)} separate USB reset bursts in the last 30 min on the camera/mount ports "
                        f"({', '.join(ports)}), {oc} over-current events",
                        "camera/mount drop-outs",
                        "power: use a powered hub or the laptop's other side; replace the cable; keep the laptop charged"))
    return {"available": True, "ports": ports, "usb_resets": resets, "reset_bursts": len(bursts),
            "reset_bursts_last_30min": len(recent), "disconnects": discs, "over_current": oc,
            "note": "a burst of resets within seconds is the driver opening the device (normal); repeated bursts mean drop-outs",
            "recent": ev[-12:], "problems": probs}


def power_state(root="/"):
    ps = Path(root, "sys/class/power_supply")
    ac = bat = None
    for d in ps.iterdir() if ps.exists() else []:
        t = _rd(d / "type")
        if t == "Mains":
            ac = _rd(d / "online") == "1"
        elif t == "Battery":
            pct = None
            try:
                pct = int(_rd(d / "capacity"))
            except (TypeError, ValueError):
                pct = None
            if not pct:   # missing/empty/0 capacity (seen on ASUS): derive from energy or charge counters
                for now, full in (("energy_now", "energy_full"), ("charge_now", "charge_full")):
                    try:
                        n, f = float(_rd(d / now)), float(_rd(d / full))
                        if f > 0:
                            pct = round(100 * n / f)
                            break
                    except (TypeError, ValueError):
                        continue
            bat = {"percent": pct, "status": _rd(d / "status")}
    probs = []
    if bat and not bat.get("percent"):
        bat["percent"] = None          # 0/empty on ASUS is a bad read, not an empty battery: never alarm on it
    on_batt = (bat or {}).get("status") == "Discharging" or (ac is False and (bat or {}).get("status") != "Not charging")
    if on_batt and bat and bat["percent"] is not None and bat["percent"] < 30:
        probs.append(_p(f"laptop on battery at {bat['percent']}%", "the whole session; USB power drops as the battery sags",
                        "plug the laptop in, or end the session soon"))
    return {"on_ac": ac, "battery": bat, "problems": probs}


def processes(root="/"):
    out = []
    proc = Path(root, "proc")
    for pd in proc.glob("[0-9]*") if proc.exists() else []:
        try:
            cmd = (pd / "cmdline").read_bytes().split(b"\0")
        except OSError:
            continue
        exe = os.path.basename(cmd[0].decode(errors="replace")) if cmd and cmd[0] else ""
        if exe == "indiserver" or exe.startswith("indi_"):
            out.append({"pid": int(pd.name), "exe": exe})
    return sorted(out, key=lambda x: x["pid"])


# ------------------------------------------------------------------------------------------------ frames
def fits_read_full(path):
    """-> (w, h, values array('d'), header dict). Primary HDU, first plane."""
    with open(path, "rb") as fh:
        hdr = {}
        while True:
            block = fh.read(2880)
            if len(block) < 2880:
                raise ValueError(f"{path}: not a FITS file")
            end = False
            for i in range(0, 2880, 80):
                card = block[i:i + 80].decode("ascii", "replace")
                k = card[:8].strip()
                if k == "END":
                    end = True
                    break
                if card[8:10] == "= ":
                    hdr[k] = card[10:].split("/")[0].strip().strip("'").strip()
            if end:
                break
        bitpix, w, h = int(hdr["BITPIX"]), int(hdr["NAXIS1"]), int(hdr.get("NAXIS2", 1))
        code = {8: "B", 16: "h", 32: "i", -32: "f", -64: "d"}[bitpix]
        raw = array.array(code)
        raw.frombytes(fh.read(w * h * raw.itemsize))
    if code != "B":
        raw.byteswap()
    bz, bs = float(hdr.get("BZERO", 0)), float(hdr.get("BSCALE", 1))
    vals = array.array("d", (v * bs + bz for v in raw)) if (bz or bs != 1) else array.array("d", raw)
    return w, h, vals, hdr


def _superpixel(w, h, v):
    """2x2 sum for colour (Bayer) frames: removes the CFA pattern; image is half size."""
    w2, h2 = w // 2, h // 2
    out = array.array("d", bytes(8 * w2 * h2))
    for y in range(h2):
        r0, r1 = 2 * y * w, (2 * y + 1) * w
        o = y * w2
        for x in range(w2):
            a = 2 * x
            out[o + x] = v[r0 + a] + v[r0 + a + 1] + v[r1 + a] + v[r1 + a + 1]
    return w2, h2, out


def _full_scale(hdr, vals, bayer):
    bp = int(hdr["BITPIX"])
    top = {8: 255, 16: 65535, 32: 4294967295}.get(bp, max(vals) or 1)
    if bp == 16 and float(hdr.get("BZERO", 0)) == 0:
        top = 32767            # signed 16-bit without BZERO (simulators)
    return top * (4 if bayer else 1)


def _stars(w, h, v, bg, sigma, max_stars=60):
    """Local maxima > bg + 8 sigma, measured with background-subtracted second moments in a 15x15 box."""
    thr = bg + 8 * sigma
    seen, cand = set(), []
    for y in range(8, h - 8, 2):
        row = y * w
        for x in range(8, w - 8, 2):
            if v[row + x] <= thr:
                continue
            cx, cy = x, y                      # climb to the true local maximum (peaks can sit between grid points)
            while True:
                bx, by, bv = cx, cy, v[cy * w + cx]
                for dy in (-1, 0, 1):
                    for dx in (-1, 0, 1):
                        nx, ny = cx + dx, cy + dy
                        if 8 <= nx < w - 8 and 8 <= ny < h - 8 and v[ny * w + nx] > bv:
                            bx, by, bv = nx, ny, v[ny * w + nx]
                if (bx, by) == (cx, cy):
                    break
                cx, cy = bx, by
            if (cx, cy) not in seen:
                seen.add((cx, cy))
                cand.append((bv, cx, cy))
    cand.sort(reverse=True)
    stars, taken = [], []
    for p, x0, y0 in cand:
        if len(stars) >= max_stars:
            break
        if any(abs(x0 - a) < 10 and abs(y0 - b) < 10 for a, b in taken):
            continue
        taken.append((x0, y0))
        s = sx = sy = 0.0
        for dy in range(-7, 8):
            r = (y0 + dy) * w
            for dx in range(-7, 8):
                f = v[r + x0 + dx] - bg
                if f > 3 * sigma:
                    s += f
                    sx += f * dx
                    sy += f * dy
        if s <= 0:
            continue
        cx, cy = sx / s, sy / s
        mxx = myy = mxy = 0.0
        for dy in range(-7, 8):
            r = (y0 + dy) * w
            for dx in range(-7, 8):
                f = v[r + x0 + dx] - bg
                if f > 3 * sigma:
                    mxx += f * (dx - cx) ** 2
                    myy += f * (dy - cy) ** 2
                    mxy += f * (dx - cx) * (dy - cy)
        mxx, myy, mxy = mxx / s, myy / s, mxy / s
        tr, det = mxx + myy, mxx * myy - mxy * mxy
        disc = math.sqrt(max(0.0, tr * tr / 4 - det))
        l1, l2 = tr / 2 + disc, max(1e-6, tr / 2 - disc)
        stars.append({"x": x0 + cx, "y": y0 + cy, "peak": p - bg, "fwhm_px": 2.3548 * math.sqrt((l1 + l2) / 2),
                      "elong": math.sqrt(l1 / l2), "angle_deg": 0.5 * math.degrees(math.atan2(2 * mxy, mxx - myy))})
    return stars


def _median(xs):
    s = sorted(xs)
    return s[len(s) // 2] if s else 0.0


def frame_analyse(path, scale_arcsec_px=1.2, kind="deep_sky", expect_px=None, seeing_arcsec=2.5, auto=False):
    """kind: moon | planet | star | deep_sky. expect_px: expected disc diameter in px (moon/planet)."""
    w, h, v, hdr = fits_read_full(path)
    bayer = bool(hdr.get("BAYERPAT"))
    full = _full_scale(hdr, v, bayer)
    raw_top = full / (4 if bayer else 1)
    clip = sum(1 for i in range(0, len(v), 3) if v[i] >= 0.98 * raw_top) / max(1, len(v) // 3)
    if bayer:
        w, h, v = _superpixel(w, h, v)
        scale_arcsec_px *= 2
    sample = sorted(v[i] for i in range(0, len(v), 7))
    n = len(sample)
    bg, p999, top = sample[n // 2], sample[int(n * 0.999)], sample[-1]
    mad = _median([abs(x - bg) for x in sample[::5]])
    sigma = max(1.0, 1.4826 * mad)
    out = {"file": str(path), "width": w, "height": h, "colour": bayer, "exposure_s": _f(hdr.get("EXPTIME")),
           "gain": _f(hdr.get("GAIN")), "scale_arcsec_px": round(scale_arcsec_px, 3),
           "background_pct": round(100 * bg / full, 1), "noise_adu": round(sigma, 1),
           "peak_pct": round(100 * p999 / full, 1), "max_pct": round(100 * top / full, 1), "clipped_pct": round(100 * clip, 3)}
    problems, advice = [], []
    if p999 - bg < 6 * sigma:
        out["verdict"] = "empty"
        problems.append(_p("the frame is only noise: no star, Moon or planet in it",
                           "everything downstream (solve, focus, stack)",
                           "check the lens cap / dew, that the target is in the field (goto + where), and raise exposure 5-10x"))
        return _finish(out, problems, advice)
    if auto:      # no target given: a big bright disc means Moon/planet rules, otherwise stars
        thr0 = bg + 0.4 * (p999 - bg)
        fill = sum(1 for x in sample if x > thr0) / n
        if fill > 0.004:
            kind = "moon" if fill > 0.08 else "planet"
            out["kind_detected"] = kind
    if kind in ("moon", "planet"):
        thr = bg + 0.4 * (p999 - bg)
        cnt = sx = sy = 0
        for y in range(0, h, 2):
            r = y * w
            for x in range(0, w, 2):
                if v[r + x] > thr:
                    cnt += 1
                    sx += x
                    sy += y
        area = cnt * 4
        diam = 2 * math.sqrt(area / math.pi)
        out.update({"disc_px": round(diam, 1), "disc_centre_px": [round(sx / cnt * 1, 1), round(sy / cnt * 1, 1)] if cnt else None,
                    "fill_pct": round(100 * area / (w * h), 1)})
        if expect_px:
            out["expected_disc_px"] = round(expect_px, 1)
            ratio = diam / expect_px
            if kind == "planet" and ratio > 2.5:
                problems.append(_p(f"disc is {diam:.0f} px, expected about {expect_px:.0f} px", "focus and the plan",
                                   "badly out of focus (a big soft blob) or it isn't the planet: run focus_measure"))
            elif kind == "planet" and ratio < 0.4:
                problems.append(_p(f"disc is {diam:.0f} px, expected about {expect_px:.0f} px", "the plan",
                                   "is the 3x Barlow in? Without it the disc is a third of the size"))
        peak = 100 * p999 / full
        e0 = out.get("exposure_s")

        def _set(f, why):
            # state the new exposure as a number (a small model must not multiply), and keep it for "do it"
            if e0:
                ne = round(e0 * f, 6)
                out["advised_exposure_s"] = ne
                advice.append(f"{why}: set exposure to {ne:g} s (now {e0:g} s), then check again")
            else:
                advice.append(f"{why}: change exposure to {f:g}x of the current value, then check again")
        if out["clipped_pct"] > 0.05:
            _set(0.5 if out["clipped_pct"] > 1 else 0.75, f"clipped highlights ({out['clipped_pct']}% of pixels)")
        elif peak < 35:
            _set(round(min(4.0, 70 / max(peak, 1)), 1), f"peak only {peak:.0f}%")
        elif peak > 85:
            _set(0.8, "peak above 85%")
        out["verdict"] = "good exposure" if not advice and not problems else "adjust"
        return _finish(out, problems, advice)
    stars = _stars(w, h, v, bg, sigma)
    out["stars_found"] = len(stars)
    if stars:
        unsat = [s for s in stars if s["peak"] + bg < 0.9 * full] or stars
        fw = _median([s["fwhm_px"] for s in unsat])
        el = _median([s["elong"] for s in unsat])
        ang = _median([s["angle_deg"] for s in unsat if s["elong"] > 1.25]) if el > 1.25 else None
        out.update({"fwhm_px": round(fw, 2), "fwhm_arcsec": round(fw * scale_arcsec_px, 2), "elongation": round(el, 2),
                    "trail_angle_deg": round(ang, 0) if ang is not None else None,
                    "saturated_stars": sum(1 for s in stars if s["peak"] + bg >= 0.9 * full)})
        best = max(seeing_arcsec, 2 * scale_arcsec_px)
        if el > 1.35:
            problems.append(_p(f"stars are elongated {el:.2f}:1 (trailing)", "sharpness; stacking rejects these frames",
                               "exposure is longer than the mount tracks: halve it (alt-az also has field rotation; see target_plan's max sub)"))
        if fw * scale_arcsec_px > 2.2 * best and el <= 1.35:
            problems.append(_p(f"stars are round but wide: FWHM {fw * scale_arcsec_px:.1f}\" vs about {best:.1f}\" expected",
                               "detail and plate solving", "out of focus: run autofocus or focus_measure (or dew on the mirror/camera)"))
    elif kind == "deep_sky" or kind == "star":
        problems.append(_p("no stars detected", "plate solving, focus, stacking",
                           "out of focus (huge donuts), clouds, or exposure too short: try 2-5 s and focus"))
    b = out["background_pct"]
    if out["clipped_pct"] > 0.5 and kind == "deep_sky":
        advice.append("more than 0.5% of pixels clipped: shorter subs or lower gain")
    if kind == "deep_sky":
        if b > 35:
            advice.append(f"background {b}%: sky glow/Moon is eating dynamic range; shorten subs ~{30 / b:.1f}x, stack more")
        elif b < 3 and out.get("stars_found", 0) < 15:
            advice.append(f"background only {b}%: lengthen subs or raise gain (aim 10-25%) if tracking allows")
    out["verdict"] = "good" if not problems and not advice else "adjust"
    return _finish(out, problems, advice)


def _f(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def _finish(out, problems, advice):
    out["problems"] = problems
    out["advice"] = advice
    return out


def log_calibration(entry):
    try:
        CAL_LOG.parent.mkdir(parents=True, exist_ok=True)
        with CAL_LOG.open("a") as fh:
            fh.write(json.dumps(entry) + "\n")
    except OSError:
        pass


def last_calibration(target):
    """Most recent measured frame for this target that passed ('good'), else the most recent one."""
    if not CAL_LOG.exists() or not target:
        return None
    best = last = None
    t = target.strip().lower()
    for line in CAL_LOG.read_text().splitlines():
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if str(e.get("target", "")).lower() == t:
            last = e
            if str(e.get("verdict", "")).startswith("good"):
                best = e
    return best or last
