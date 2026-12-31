#!/usr/bin/env python3
"""
celestial_align: turn plate-solve errors on a few stars into what was physically wrong with the setup (stdlib maths).

An alt-az GoTo mount does dead reckoning from its park pose: base level, tube level, pointing true north.
Each plate solve says where the camera REALLY points; the difference from where the mount THINKS it points,
on 2-3 stars spread around the sky, separates the three setup errors:

  alt error  dAlt = a0 + c*cos(az) + s*sin(az)
  az error   dAz  = b0 + (c*sin(az) - s*cos(az)) * tan(alt)

  a0  tube not level at park (index error, degrees; + = tube was above level)
  b0  park not on true north (degrees; + = pointed east of north)
  c,s base tilt: theta = hypot(c, s) degrees, high side toward azimuth atan2(s, c)

2 stars fit a0 and b0; 3 or more also fit the tilt, with a residual that says how well the model explains them.
"""
import math

import celestial_tools as ct


def altaz_to_radec(alt, az, jd, lat, lon):
    """-> (ra_hours, dec_deg) of date, for the site."""
    a, z, p = math.radians(alt), math.radians(az), math.radians(lat)
    sd = math.sin(a) * math.sin(p) + math.cos(a) * math.cos(p) * math.cos(z)
    dec = math.asin(max(-1.0, min(1.0, sd)))
    ha = math.atan2(-math.sin(z) * math.cos(a), math.cos(p) * math.sin(a) - math.sin(p) * math.cos(a) * math.cos(z))
    ra = (ct.lst_deg(jd, lon) - math.degrees(ha)) % 360
    return ra / 15.0, math.degrees(dec)


def date_to_j2000(ra_h, dec, jd):
    """Inverse of ct.precess_j2000_to_date, by fixed-point iteration (precession is small)."""
    r, d = ra_h, dec
    for _ in range(4):
        r2, d2 = ct.precess_j2000_to_date(r, d, jd)
        r = (r - ((r2 - ra_h + 12) % 24 - 12)) % 24
        d = d - (d2 - dec)
    return r, d


def wrap180(x):
    return (x + 180.0) % 360.0 - 180.0


def model_error(alt, az, a0, b0, c, s):
    """-> (dAlt, dAz) the setup errors add at this mount position (degrees)."""
    za, ca = math.sin(math.radians(az)), math.cos(math.radians(az))
    t = math.tan(math.radians(min(alt, 85.0)))
    return a0 + c * ca + s * za, b0 + (c * za - s * ca) * t


def _solve(A, y):
    """Least squares A x = y (normal equations, Gaussian elimination, small ridge for stability)."""
    n = len(A[0])
    M = [[sum(r[i] * r[j] for r in A) + (1e-9 if i == j else 0) for j in range(n)] for i in range(n)]
    v = [sum(r[i] * yy for r, yy in zip(A, y)) for i in range(n)]
    for i in range(n):
        p = max(range(i, n), key=lambda k: abs(M[k][i]))
        M[i], M[p], v[i], v[p] = M[p], M[i], v[p], v[i]
        if abs(M[i][i]) < 1e-12:
            return None
        for k in range(n):
            if k != i:
                f = M[k][i] / M[i][i]
                M[k] = [a - f * b for a, b in zip(M[k], M[i])]
                v[k] -= f * v[i]
    return [v[i] / M[i][i] for i in range(n)]


def fit(points):
    """points: [{"alt": mount alt, "az": mount az, "d_alt": true-mount, "d_az": true-mount} ...] (degrees)."""
    n = len(points)
    if n < 2:
        return None
    A, y = [], []
    tilt = n >= 3
    for p in points:
        za, ca = math.sin(math.radians(p["az"])), math.cos(math.radians(p["az"]))
        t = math.tan(math.radians(min(p["alt"], 85.0)))
        A.append([1, 0, ca, za] if tilt else [1, 0])
        y.append(p["d_alt"])
        A.append([0, 1, za * t, -ca * t] if tilt else [0, 1])
        y.append(p["d_az"])
    x = _solve(A, y)
    if x is None:
        return None
    a0, b0 = x[0], x[1]
    c, s = (x[2], x[3]) if tilt else (0.0, 0.0)
    res = [yy - sum(a * b for a, b in zip(row, x)) for row, yy in zip(A, y)]
    rms = math.sqrt(sum(r * r for r in res) / len(res)) * 60
    theta = math.hypot(c, s)
    return {"tube_index_deg": round(a0, 2), "north_offset_deg": round(b0, 2),
            "base_tilt_deg": round(theta, 2) if tilt else None,
            "base_high_side_az_deg": round(math.degrees(math.atan2(s, c)) % 360, 0) if tilt and theta > 0.05 else None,
            "residual_arcmin": round(rms, 1) if n * 2 > len(x) else None, "stars": n}


def advice(f):
    """Plain fixes for the next setup, from the fit."""
    out = []
    if f is None:
        return ["not enough solved stars to work out the setup errors"]
    b0, a0, th = f["north_offset_deg"], f["tube_index_deg"], f.get("base_tilt_deg")
    if abs(b0) >= 0.5:
        out.append(f"park pointed {abs(b0):.1f}° {'east' if b0 > 0 else 'west'} of true north: next time turn the tube "
                   f"{abs(b0):.1f}° {'west' if b0 > 0 else 'east'} before power-on (phone compass set to TRUE north; "
                   "magnetic north is about 11-12° east of true north in Southern California)")
    if abs(a0) >= 0.5:
        out.append(f"tube was {abs(a0):.1f}° {'above' if a0 > 0 else 'below'} level at park: check the tube with a level "
                   "(phone level app on the tube) before power-on")
    if th is not None and th >= 0.3:
        side = ct.compass(f["base_high_side_az_deg"] or 0)
        out.append(f"base tilted {th:.1f}°, high on the {side} side: lower that leg (or raise the opposite one) "
                   "until the base bubble is centred")
    if not out:
        out.append("setup was good: north, tube level and base level all within tolerance")
    if f.get("base_tilt_deg") is None:
        out.append("only 2 stars solved, so base tilt is not separated out (it can bias the numbers above): "
                   "align on 3 for the full diagnosis")
    return out


def pick_stars(jd, lat, lon, n=3, min_alt=22.0, max_alt=75.0, avoid=None):
    """Bright stars between min_alt and max_alt, spread in azimuth (greedy farthest-first). avoid: [(ra_h, dec, sep_deg)]."""
    cands = []
    for o in ct.CATALOG:
        if o["type"] != "star" or o["mag"] > 2.6 or o["name"] == "Polaris":
            continue
        ra, dec = ct.precess_j2000_to_date(o["ra"], o["dec"], jd)
        alt, az = ct.altaz(ra, dec, jd, lat, lon)
        if not (min_alt <= alt <= max_alt):
            continue
        if any(ct.separation(ra, dec, a, d) < sep for a, d, sep in (avoid or [])):
            continue
        cands.append({"name": o["name"], "mag": o["mag"], "alt": round(alt, 1), "az": round(az, 1)})
    if not cands:
        return []
    cands.sort(key=lambda c: c["mag"])
    chosen = [cands[0]]
    while len(chosen) < n:
        rest = [c for c in cands if c not in chosen]
        if not rest:
            break
        far = max(rest, key=lambda c: min(abs(wrap180(c["az"] - x["az"])) for x in chosen))
        if min(abs(wrap180(far["az"] - x["az"])) for x in chosen) < 30:
            break                                  # nothing spread enough: fewer, better-separated stars
        chosen.append(far)
    return chosen
