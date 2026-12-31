#!/usr/bin/env python3
"""
celestial_stack.py - lucky-imaging stacker for SER videos (Moon, planets).

  1. grade every frame for sharpness (Laplacian energy on a downsampled copy)
  2. keep the best N %
  3. align each kept frame to the best one (FFT phase correlation, whole-pixel)
  4. average, then a gentle unsharp mask
  5. write 16-bit PNGs: <name>_stack.png (plain) and <name>_sharp.png (sharpened)

Colour SER (Bayer RGGB/GRBG/GBRG/BGGR) is debayered by 2x2 super-pixel (half size, no colour artefacts).
Needs numpy only. Prints one JSON object on stdout.

usage: celestial_stack.py FILE.ser [--keep 25] [--out DIR]
"""
import argparse
import json
import struct
import sys
import zlib
from pathlib import Path

import numpy as np

BAYER = {8: "RGGB", 9: "GRBG", 10: "GBRG", 11: "BGGR"}


def ser_open(path):
    with open(path, "rb") as fh:
        h = fh.read(178)
    _, color, _, w, hgt, depth, n = struct.unpack("<7i", h[14:42])
    planes = 3 if color in (100, 101) else 1
    dt = np.dtype("<u2") if depth > 8 else np.dtype("u1")
    per = w * hgt * planes
    avail = (Path(path).stat().st_size - 178) // (per * dt.itemsize)
    n = min(n, avail) if n > 0 else avail
    mm = np.memmap(path, dtype=dt, mode="r", offset=178, shape=(n, hgt, w, planes) if planes == 3 else (n, hgt, w))
    return mm, {"width": w, "height": hgt, "bit_depth": depth, "frames": int(n), "color_id": color}


def to_rgb_or_gray(fr, color):
    f = fr.astype(np.float32)
    pat = BAYER.get(color)
    if pat:
        a, b, c, d = f[0::2, 0::2], f[0::2, 1::2], f[1::2, 0::2], f[1::2, 1::2]
        q = dict(zip(pat, (a, b, c, d))) if pat in ("RGGB", "BGGR") else None
        if pat == "RGGB":
            r, g, bl = a, (b + c) / 2, d
        elif pat == "BGGR":
            r, g, bl = d, (b + c) / 2, a
        elif pat == "GRBG":
            r, g, bl = b, (a + d) / 2, c
        else:  # GBRG
            r, g, bl = c, (a + d) / 2, b
        del q
        return np.dstack([r, g, bl])
    if f.ndim == 3:            # RGB / BGR SER
        return f[..., ::-1] if color == 101 else f
    return f


def lum(img):
    return img.mean(axis=2) if img.ndim == 3 else img


def sharpness(gray):
    s = gray[::2, ::2]
    lap = 4 * s[1:-1, 1:-1] - s[:-2, 1:-1] - s[2:, 1:-1] - s[1:-1, :-2] - s[1:-1, 2:]
    bright = s[1:-1, 1:-1] > np.percentile(s, 50)
    return float((lap[bright] ** 2).mean()) if bright.any() else 0.0


def phase_shift(ref_f, img):
    F = np.fft.rfft2(img - img.mean())
    R = ref_f * np.conj(F)
    R /= np.abs(R) + 1e-9
    corr = np.fft.irfft2(R, s=img.shape)
    y, x = np.unravel_index(np.argmax(corr), corr.shape)
    h, w = img.shape
    return (y - h if y > h // 2 else y), (x - w if x > w // 2 else x)


def gauss_blur(img, sigma):
    h, w = img.shape[:2]
    fy, fx = np.fft.fftfreq(h)[:, None], np.fft.rfftfreq(w)[None, :]
    k = np.exp(-2 * (np.pi * sigma) ** 2 * (fx ** 2 + fy ** 2))
    if img.ndim == 3:
        return np.dstack([np.fft.irfft2(np.fft.rfft2(img[..., i]) * k, s=(h, w)) for i in range(img.shape[2])])
    return np.fft.irfft2(np.fft.rfft2(img) * k, s=(h, w))


def write_png16(path, img):
    a = np.clip(img, 0, 1)
    a = (a * 65535 + 0.5).astype(">u2")
    h, w = a.shape[:2]
    ctype = 2 if a.ndim == 3 else 0
    raw = b"".join(b"\0" + a[y].tobytes() for y in range(h))

    def chunk(t, d):
        return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 16, ctype, 0, 0, 0)) \
        + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("ser")
    ap.add_argument("--keep", type=float, default=25.0, help="percent of sharpest frames to stack")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    mm, info = ser_open(a.ser)
    n = info["frames"]
    if n < 2:
        print(json.dumps({"result": "failed", "reason": "fewer than 2 frames", "info": info}))
        return
    scores = np.array([sharpness(lum(to_rgb_or_gray(mm[i], info["color_id"]))) for i in range(n)])
    if not np.isfinite(scores).all() or scores.max() <= 0:
        print(json.dumps({"result": "failed", "reason": "no detail in the frames (blank or saturated)", "info": info}))
        return
    probe = lum(to_rgb_or_gray(mm[n // 2], info["color_id"]))
    span = float(np.percentile(probe, 99.9) - np.percentile(probe, 50))
    if span < (40 if info["bit_depth"] > 8 else 10):
        print(json.dumps({"result": "failed", "reason": "the frames contain only noise (no Moon or planet in the video)",
                          "info": info}))
        return
    keep = max(2, int(round(n * a.keep / 100)))
    order = np.argsort(scores)[::-1][:keep]
    ref = to_rgb_or_gray(mm[order[0]], info["color_id"])
    ref_l = lum(ref)
    ref_f = np.fft.rfft2(ref_l - ref_l.mean())
    acc = np.zeros_like(ref, dtype=np.float64)
    shifts = []
    for i in order:
        img = to_rgb_or_gray(mm[i], info["color_id"])
        dy, dx = phase_shift(ref_f, lum(img))
        shifts.append((int(dy), int(dx)))
        acc += np.roll(img, (dy, dx), axis=(0, 1))
    stack = acc / len(order)
    lo, hi = np.percentile(stack, 0.1), np.percentile(stack, 99.95)
    norm = (stack - lo) / max(hi - lo, 1e-9)
    sharp = norm + 1.2 * (norm - gauss_blur(norm, 2.0))
    out = Path(a.out) if a.out else Path(a.ser).parent
    out.mkdir(parents=True, exist_ok=True)
    stem = Path(a.ser).stem
    p1, p2 = out / f"{stem}_stack.png", out / f"{stem}_sharp.png"
    write_png16(p1, norm)
    write_png16(p2, sharp)
    mx = max(max(abs(s[0]), abs(s[1])) for s in shifts)
    print(json.dumps({"result": "stacked", "frames_total": n, "frames_used": len(order), "keep_pct": a.keep,
                      "sharpness_best_vs_median": round(float(scores.max() / max(np.median(scores), 1e-9)), 2),
                      "max_shift_px": mx, "colour": BAYER.get(info["color_id"], "mono" if info["color_id"] < 100 else "rgb"),
                      "stack_png": str(p1), "sharpened_png": str(p2)}))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:  # noqa: BLE001 - report, never traceback into the tool result
        print(json.dumps({"result": "failed", "reason": f"{type(e).__name__}: {e}"}))
        sys.exit(0)
