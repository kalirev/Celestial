#!/usr/bin/env python3
"""moon_check.py — does a SER video or FITS frame actually contain a bright object (Moon/planet)?

Usage:  ~/.venvs/pss/bin/python moon_check.py FILE_OR_FOLDER [...]
Prints, per file: brightness of the brightest 0.05 % of pixels and the median (as % of full scale),
how many pixels are above 10 %, and a verdict: OBJECT, FILLS FRAME, GLOW or DARK.
Same rule as celestial_control._real_target, so the answer matches what the tools would decide.
"""
import struct
import sys
from pathlib import Path

import numpy as np


def ser_frames(path, take=5):
    with open(path, "rb") as fh:
        h = fh.read(178)
    lu, col, le, w, hh, depth, n = struct.unpack("<7i", h[14:42])
    bpp = 2 if depth > 8 else 1
    dt = "<u2" if bpp == 2 else "u1"
    planes = 3 if col in (100, 101) else 1
    raw = np.memmap(path, dtype=dt, mode="r", offset=178, shape=(n, hh, w * planes))
    idx = np.linspace(0, n - 1, min(take, n)).astype(int)
    return [np.asarray(raw[i]) for i in idx], (65535.0 if bpp == 2 else 255.0), f"{w}x{hh} {depth}-bit {n} frames"


def fits_frame(path):
    with open(path, "rb") as fh:
        hdr = {}
        while True:
            block = fh.read(2880)
            done = False
            for i in range(0, 2880, 80):
                card = block[i:i + 80].decode("ascii", "replace")
                if card[:8].strip() == "END":
                    done = True
                    break
                if card[8:10] == "= ":
                    hdr[card[:8].strip()] = card[10:].split("/")[0].strip().strip("'").strip()
            if done:
                break
        bp, w, h = int(hdr["BITPIX"]), int(hdr["NAXIS1"]), int(hdr["NAXIS2"])
        dt = {8: "u1", 16: ">i2"}[bp]
        a = np.frombuffer(fh.read(w * h * abs(bp) // 8), dtype=dt).astype(np.float64) + float(hdr.get("BZERO", 0))
    return [a.reshape(h, w)], (255.0 if bp == 8 else 65535.0), f"{w}x{h} {bp}-bit exp {hdr.get('EXPTIME', '?')} s"


def verdict(frame, full):
    v = np.sort(frame.ravel().astype(np.float64))
    bg = v[v.size // 2]
    peak = v[int(v.size * 0.9995):].mean()
    pk, bgp = 100 * peak / full, 100 * bg / full
    above = int((frame > 0.10 * full).sum())
    if bgp >= 10 and pk >= 10:
        kind = "FILLS FRAME"
    elif pk >= 10 and pk - bgp >= 6:
        kind = "OBJECT"
    elif pk < 1:
        kind = "DARK"
    else:
        kind = "GLOW"
    return kind, pk, bgp, above


def main(args):
    files = []
    for a in args:
        p = Path(a).expanduser()
        files += sorted(p.glob("*.ser")) + sorted(p.glob("*.fits")) + sorted(p.glob("*.fit")) if p.is_dir() else [p]
    for f in files:
        try:
            frames, full, info = ser_frames(f) if f.suffix.lower() == ".ser" else fits_frame(f)
        except Exception as e:  # noqa: BLE001
            print(f"{f.name}: cannot read ({e})")
            continue
        res = [verdict(fr, full) for fr in frames]
        kinds = {r[0] for r in res}
        best = max(res, key=lambda r: r[1])
        print(f"{f.name}: {' / '.join(sorted(kinds))} | brightest {best[1]:.1f}% · median {best[2]:.1f}% · "
              f"{best[3]} px > 10% | {info}")


if __name__ == "__main__":
    main(sys.argv[1:] or ["."])
