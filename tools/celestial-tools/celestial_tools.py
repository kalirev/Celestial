#!/usr/bin/env python3
"""
celestial-tools: offline sky math + rig math for the Celestial local AI, served over MCP (stdio).

No internet, no astropy: positions from Meeus / Schlyter low-precision formulas
(stars and DSOs to ~1', Sun ~1', planets ~2', Moon ~0.3°). Good enough for
"is it up", "is it near the Sun", "will it fit". Not for plate solving.

Tools
  check_target     alt/az now, safe-to-slew verdict (horizon, 10° limit, Sun distance), next time above limit
  whats_up         targets above a minimum altitude right now, with darkness/Moon info
  sun_moon         Sun altitude / twilight and Moon position / illumination
  nearest_objects  what the mount is actually pointing near (pass mount_coords RA/Dec)
  fov              magnification and field for every eyepiece / camera setup
  fits             will an object fit in each eyepiece and the camera

Run:  python celestial_tools.py            (MCP stdio server)
      python celestial_tools.py --selftest (quick checks, no MCP)
Env:  CELESTIAL_SITE=riverside|jumbo_rocks|cottonwood   CELESTIAL_TZ=America/Los_Angeles
"""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import time
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# ----------------------------------------------------------------------------- config

SITES = {
    # name: (lat deg N, lon deg E (west negative), elevation m)
    "riverside": (33.953, -117.396, 260),
    "jumbo_rocks": (33.992, -116.063, 1340),
    "cottonwood": (33.749, -115.823, 915),
    "furnace_creek": (36.457, -116.866, -58),    # Death Valley (approximate; KStars' location is what counts)
}
DEFAULT_SITE = os.environ.get("CELESTIAL_SITE", "riverside")
TZ = ZoneInfo(os.environ.get("CELESTIAL_TZ", "America/Los_Angeles"))
MIN_ALT = 10.0          # mount altitude limit (deg), same as Ekos Alt limit
SUN_KEEPOUT = 20.0      # refuse anything closer than this to the Sun (deg)

# Rig (from celestial-rig-card.md)
SCOPE_FL = 500.0
SCOPE_APERTURE = 114.0
BARLOW = 3.0
EYEPIECES = {"40mm": (40.0, 43.0), "9mm": (9.0, 52.0)}   # focal mm, apparent FOV deg
SENSOR = (1920, 1080, 2.9)                                 # px w, px h, pixel µm (SV305C)

# ----------------------------------------------------------------------------- catalog (J2000)
# name, aliases, type, RA "h m s", Dec "d m s", size arcmin (major, minor), magnitude
_CAT = [
    ("M31", ["andromeda", "andromeda galaxy"], "galaxy", "0 42 44", "+41 16 09", (190, 60), 3.4),
    ("M33", ["triangulum", "triangulum galaxy"], "galaxy", "1 33 51", "+30 39 37", (70, 40), 5.7),
    ("M45", ["pleiades", "seven sisters"], "open cluster", "3 47 24", "+24 07 00", (110, 110), 1.6),
    ("Double Cluster", ["ngc 869", "ngc 884", "ngc869", "ngc884", "h persei"], "open clusters", "2 20 40", "+57 08 00", (60, 30), 4.3),
    ("NGC 457", ["owl cluster", "et cluster"], "open cluster", "1 19 33", "+58 17 00", (13, 13), 6.4),
    ("M42", ["orion nebula", "great orion nebula"], "nebula", "5 35 17", "-05 23 28", (85, 60), 4.0),
    ("M43", ["de mairan's nebula"], "nebula", "5 35 31", "-05 16 00", (20, 15), 9.0),
    ("NGC 2024", ["flame nebula", "flame"], "nebula", "5 41 54", "-01 51 00", (30, 30), 2.0),
    ("M78", [], "nebula", "5 46 46", "+00 04 00", (8, 6), 8.3),
    ("M1", ["crab nebula", "crab"], "supernova remnant", "5 34 32", "+22 00 52", (6, 4), 8.4),
    ("M35", [], "open cluster", "6 08 54", "+24 20 00", (28, 28), 5.3),
    ("M36", [], "open cluster", "5 36 12", "+34 08 00", (12, 12), 6.3),
    ("M37", [], "open cluster", "5 52 18", "+32 33 00", (24, 24), 6.2),
    ("M38", [], "open cluster", "5 28 42", "+35 51 00", (21, 21), 7.4),
    ("M41", [], "open cluster", "6 46 00", "-20 45 00", (38, 38), 4.5),
    ("M44", ["beehive", "praesepe"], "open cluster", "8 40 06", "+19 59 00", (95, 95), 3.7),
    ("M46", [], "open cluster", "7 41 48", "-14 49 00", (27, 27), 6.1),
    ("M47", [], "open cluster", "7 36 36", "-14 29 00", (30, 30), 4.2),
    ("NGC 2392", ["eskimo nebula", "eskimo"], "planetary nebula", "7 29 11", "+20 54 42", (0.8, 0.8), 9.1),
    ("M81", ["bode's galaxy"], "galaxy", "9 55 33", "+69 03 55", (27, 14), 6.9),
    ("M82", ["cigar galaxy"], "galaxy", "9 55 52", "+69 40 47", (11, 4), 8.4),
    ("M97", ["owl nebula"], "planetary nebula", "11 14 48", "+55 01 09", (3.4, 3.3), 9.9),
    ("M104", ["sombrero"], "galaxy", "12 39 59", "-11 37 23", (9, 4), 8.0),
    ("M51", ["whirlpool", "whirlpool galaxy"], "galaxy", "13 29 53", "+47 11 43", (11, 7), 8.4),
    ("M3", [], "globular cluster", "13 42 11", "+28 22 38", (18, 18), 6.2),
    ("M101", ["pinwheel galaxy"], "galaxy", "14 03 13", "+54 20 57", (29, 27), 7.9),
    ("M5", [], "globular cluster", "15 18 34", "+02 04 58", (23, 23), 5.6),
    ("M13", ["hercules cluster", "great hercules cluster"], "globular cluster", "16 41 41", "+36 27 37", (20, 20), 5.8),
    ("M92", [], "globular cluster", "17 17 07", "+43 08 09", (14, 14), 6.3),
    ("M8", ["lagoon", "lagoon nebula"], "nebula", "18 03 37", "-24 23 00", (90, 40), 6.0),
    ("M20", ["trifid", "trifid nebula"], "nebula", "18 02 23", "-23 01 48", (28, 28), 6.3),
    ("M16", ["eagle nebula", "eagle"], "nebula", "18 18 48", "-13 49 00", (35, 28), 6.0),
    ("M17", ["omega nebula", "swan nebula"], "nebula", "18 20 26", "-16 10 36", (46, 37), 6.0),
    ("M22", [], "globular cluster", "18 36 24", "-23 54 12", (32, 32), 5.1),
    ("M11", ["wild duck"], "open cluster", "18 51 06", "-06 16 00", (14, 14), 6.3),
    ("M57", ["ring nebula", "ring"], "planetary nebula", "18 53 35", "+33 01 45", (1.4, 1.0), 8.8),
    ("M27", ["dumbbell", "dumbbell nebula"], "planetary nebula", "19 59 36", "+22 43 16", (8, 6), 7.5),
    ("NGC 7000", ["north america nebula"], "nebula", "20 59 17", "+44 31 00", (120, 100), 4.0),
    ("M15", [], "globular cluster", "21 29 58", "+12 10 01", (18, 18), 6.2),
    ("M2", [], "globular cluster", "21 33 27", "-00 49 24", (16, 16), 6.5),
    ("Albireo", ["beta cygni"], "double star", "19 30 43", "+27 57 35", (0.6, 0.6), 3.1),
    ("Mizar", ["zeta ursae majoris"], "double star", "13 23 56", "+54 55 31", (0.3, 0.3), 2.2),
    ("Sirius", ["alpha canis majoris"], "star", "6 45 09", "-16 42 58", (0, 0), -1.46),
    ("Arcturus", ["alpha bootis"], "star", "14 15 40", "+19 10 57", (0, 0), -0.05),
    ("Vega", ["alpha lyrae"], "star", "18 36 56", "+38 47 01", (0, 0), 0.03),
    ("Capella", ["alpha aurigae"], "star", "5 16 41", "+45 59 53", (0, 0), 0.08),
    ("Rigel", ["beta orionis"], "star", "5 14 32", "-08 12 06", (0, 0), 0.13),
    ("Procyon", ["alpha canis minoris"], "star", "7 39 18", "+05 13 30", (0, 0), 0.34),
    ("Betelgeuse", ["alpha orionis"], "star", "5 55 10", "+07 24 25", (0, 0), 0.5),
    ("Altair", ["alpha aquilae"], "star", "19 50 47", "+08 52 06", (0, 0), 0.76),
    ("Aldebaran", ["alpha tauri"], "star", "4 35 55", "+16 30 33", (0, 0), 0.86),
    ("Spica", ["alpha virginis"], "star", "13 25 12", "-11 09 41", (0, 0), 0.97),
    ("Antares", ["alpha scorpii"], "star", "16 29 24", "-26 25 55", (0, 0), 1.0),
    ("Pollux", ["beta geminorum"], "star", "7 45 19", "+28 01 34", (0, 0), 1.14),
    ("Fomalhaut", ["alpha piscis austrini"], "star", "22 57 39", "-29 37 20", (0, 0), 1.16),
    ("Deneb", ["alpha cygni"], "star", "20 41 26", "+45 16 49", (0, 0), 1.25),
    ("Regulus", ["alpha leonis"], "star", "10 08 22", "+11 58 02", (0, 0), 1.35),
    ("Castor", ["alpha geminorum"], "star", "7 34 36", "+31 53 18", (0, 0), 1.58),
    ("Polaris", ["north star", "alpha ursae minoris"], "star", "2 31 49", "+89 15 51", (0, 0), 1.98),
]
PLANETS = ["Mercury", "Venus", "Mars", "Jupiter", "Saturn", "Uranus", "Neptune"]
# Constellation names a user might say, mapped to a good object to aim at.
CONSTELLATION_HINT = {
    "orion": "M42", "lyra": "Vega", "hercules": "M13", "andromeda": "M31", "taurus": "M45",
    "bootes": "Arcturus", "cygnus": "Deneb", "aquila": "Altair", "gemini": "Castor",
    "canis major": "Sirius", "leo": "Regulus", "virgo": "Spica", "scorpius": "Antares",
    "auriga": "Capella", "perseus": "Double Cluster", "cancer": "M44", "ursa major": "Mizar",
}


def _hms(s: str) -> float:
    h, m, sec = (float(x) for x in s.split())
    return h + m / 60 + sec / 3600


def _dms(s: str) -> float:
    sign = -1 if s.strip().startswith("-") else 1
    d, m, sec = (abs(float(x)) for x in s.replace("+", "").replace("-", "").split())
    return sign * (d + m / 60 + sec / 3600)


CATALOG = [
    {"name": n, "aliases": a, "type": t, "ra": _hms(r), "dec": _dms(d), "size": s, "mag": m}
    for n, a, t, r, d, s, m in _CAT
]

# ----------------------------------------------------------------------------- math helpers

D2R, R2D = math.pi / 180, 180 / math.pi


def sind(x): return math.sin(x * D2R)
def cosd(x): return math.cos(x * D2R)
def tand(x): return math.tan(x * D2R)
def asind(x): return math.asin(max(-1.0, min(1.0, x))) * R2D
def atan2d(y, x): return math.atan2(y, x) * R2D
def rev(x): return x % 360.0


def julian_day(t: datetime) -> float:
    t = t.astimezone(timezone.utc)
    y, m = t.year, t.month
    d = t.day + (t.hour + (t.minute + (t.second + t.microsecond / 1e6) / 60) / 60) / 24
    if m <= 2:
        y, m = y - 1, m + 12
    a = y // 100
    b = 2 - a + a // 4
    return int(365.25 * (y + 4716)) + int(30.6001 * (m + 1)) + d + b - 1524.5


def lst_deg(jd: float, lon: float) -> float:
    t = (jd - 2451545.0) / 36525
    gmst = 280.46061837 + 360.98564736629 * (jd - 2451545.0) + 0.000387933 * t * t - t ** 3 / 38710000
    return rev(gmst + lon)


def precess_j2000_to_date(ra_h: float, dec: float, jd: float) -> tuple[float, float]:
    t = (jd - 2451545.0) / 36525
    zeta = (2306.2181 * t + 0.30188 * t * t + 0.017998 * t ** 3) / 3600
    z = (2306.2181 * t + 1.09468 * t * t + 0.018203 * t ** 3) / 3600
    theta = (2004.3109 * t - 0.42665 * t * t - 0.041833 * t ** 3) / 3600
    ra = ra_h * 15
    a = cosd(dec) * sind(ra + zeta)
    b = cosd(theta) * cosd(dec) * cosd(ra + zeta) - sind(theta) * sind(dec)
    c = sind(theta) * cosd(dec) * cosd(ra + zeta) + cosd(theta) * sind(dec)
    return rev(atan2d(a, b) + z) / 15, asind(c)


def altaz(ra_h: float, dec: float, jd: float, lat: float, lon: float) -> tuple[float, float]:
    ha = rev(lst_deg(jd, lon) - ra_h * 15)
    alt = asind(sind(dec) * sind(lat) + cosd(dec) * cosd(lat) * cosd(ha))
    az = rev(atan2d(-sind(ha) * cosd(dec), cosd(lat) * sind(dec) - sind(lat) * cosd(dec) * cosd(ha)))
    if alt > -1:  # atmospheric refraction (Bennett), apparent altitude
        alt += 1.02 / tand(alt + 10.3 / (alt + 5.11)) / 60
    return alt, az


def separation(ra1_h, dec1, ra2_h, dec2) -> float:
    c = sind(dec1) * sind(dec2) + cosd(dec1) * cosd(dec2) * cosd((ra1_h - ra2_h) * 15)
    return math.acos(max(-1.0, min(1.0, c))) * R2D


def compass(az: float) -> str:
    pts = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return pts[int((az + 11.25) % 360 // 22.5)]

# ----------------------------------------------------------------------------- Sun, Moon, planets (of date)
# Paul Schlyter, "How to compute planetary positions". d = days since 1999-12-31 0h UT.


def _d(jd): return jd - 2451543.5


def _ecl(d): return 23.4393 - 3.563e-7 * d


def _kepler(m, e):
    ea = m + e * R2D * sind(m) * (1 + e * cosd(m))
    for _ in range(10):
        ea1 = ea - (ea - e * R2D * sind(ea) - m) / (1 - e * cosd(ea))
        if abs(ea1 - ea) < 1e-6:
            break
        ea = ea1
    return ea


def _ecl_to_eq(x, y, z, d):
    e = _ecl(d)
    xe, ye, ze = x, y * cosd(e) - z * sind(e), y * sind(e) + z * cosd(e)
    ra = rev(atan2d(ye, xe)) / 15
    dec = atan2d(ze, math.hypot(xe, ye))
    return ra, dec, math.sqrt(xe * xe + ye * ye + ze * ze)


def sun_ecliptic(d):
    w = 282.9404 + 4.70935e-5 * d
    e = 0.016709 - 1.151e-9 * d
    m = rev(356.0470 + 0.9856002585 * d)
    ea = _kepler(m, e)
    xv, yv = cosd(ea) - e, math.sqrt(1 - e * e) * sind(ea)
    v, r = atan2d(yv, xv), math.hypot(xv, yv)
    lon = rev(v + w)
    return lon, r, m


def sun_radec(jd):
    d = _d(jd)
    lon, r, _ = sun_ecliptic(d)
    return _ecl_to_eq(r * cosd(lon), r * sind(lon), 0.0, d)[:2]


_ELEM = {  # N, i, w, a, e, M  (each as (const, rate per day))
    "Mercury": ((48.3313, 3.24587e-5), (7.0047, 5.00e-8), (29.1241, 1.01444e-5), (0.387098, 0), (0.205635, 5.59e-10), (168.6562, 4.0923344368)),
    "Venus": ((76.6799, 2.46590e-5), (3.3946, 2.75e-8), (54.8910, 1.38374e-5), (0.723330, 0), (0.006773, -1.302e-9), (48.0052, 1.6021302244)),
    "Mars": ((49.5574, 2.11081e-5), (1.8497, -1.78e-8), (286.5016, 2.92961e-5), (1.523688, 0), (0.093405, 2.516e-9), (18.6021, 0.5240207766)),
    "Jupiter": ((100.4542, 2.76854e-5), (1.3030, -1.557e-7), (273.8777, 1.64505e-5), (5.20256, 0), (0.048498, 4.469e-9), (19.8950, 0.0830853001)),
    "Saturn": ((113.6634, 2.38980e-5), (2.4886, -1.081e-7), (339.3939, 2.97661e-5), (9.55475, 0), (0.055546, -9.499e-9), (316.9670, 0.0334442282)),
    "Uranus": ((74.0005, 1.3978e-5), (0.7733, 1.9e-8), (96.6612, 3.0565e-5), (19.18171, -1.55e-8), (0.047318, 7.45e-9), (142.5905, 0.011725806)),
    "Neptune": ((131.7806, 3.0173e-5), (1.7700, -2.55e-7), (272.8461, -6.027e-6), (30.05826, 3.313e-8), (0.008606, 2.15e-9), (260.2471, 0.005995147)),
}


def planet_radec(name, jd):
    xg, yg, zg, d = _planet_geo(name, jd)
    return _ecl_to_eq(xg, yg, zg, d)[:2]


def planet_distance_au(name, jd):
    xg, yg, zg, _ = _planet_geo(name, jd)
    return math.sqrt(xg * xg + yg * yg + zg * zg)


def _planet_geo(name, jd):
    d = _d(jd)
    n, i, w, a, e, m = (c + r * d for c, r in _ELEM[name])
    m = rev(m)
    ea = _kepler(m, e)
    xv, yv = a * (cosd(ea) - e), a * math.sqrt(1 - e * e) * sind(ea)
    v, r = atan2d(yv, xv), math.hypot(xv, yv)
    xh = r * (cosd(n) * cosd(v + w) - sind(n) * sind(v + w) * cosd(i))
    yh = r * (sind(n) * cosd(v + w) + cosd(n) * sind(v + w) * cosd(i))
    zh = r * sind(v + w) * sind(i)
    if name in ("Jupiter", "Saturn"):
        mj = rev(19.8950 + 0.0830853001 * d)
        ms = rev(316.9670 + 0.0334442282 * d)
        lon, lat = atan2d(yh, xh), atan2d(zh, math.hypot(xh, yh))
        if name == "Jupiter":
            lon += (-0.332 * sind(2 * mj - 5 * ms - 67.6) - 0.056 * sind(2 * mj - 2 * ms + 21)
                    + 0.042 * sind(3 * mj - 5 * ms + 21) - 0.036 * sind(mj - 2 * ms)
                    + 0.022 * cosd(mj - ms) + 0.023 * sind(2 * mj - 3 * ms + 52) - 0.016 * sind(mj - 5 * ms - 69))
        else:
            lon += (0.812 * sind(2 * mj - 5 * ms - 67.6) - 0.229 * cosd(2 * mj - 4 * ms - 2)
                    + 0.119 * sind(mj - 2 * ms - 3) + 0.046 * sind(2 * mj - 6 * ms - 69) + 0.014 * sind(mj - 3 * ms + 32))
            lat += -0.020 * cosd(2 * mj - 4 * ms - 2) + 0.018 * sind(2 * mj - 6 * ms - 49)
        xh, yh, zh = r * cosd(lon) * cosd(lat), r * sind(lon) * cosd(lat), r * sind(lat)
    slon, sr, _ = sun_ecliptic(d)
    xg, yg, zg = xh + sr * cosd(slon), yh + sr * sind(slon), zh
    return xg, yg, zg, d


def moon_radec(jd):
    """Geocentric RA/Dec (of date), distance in Earth radii, illuminated fraction."""
    d = _d(jd)
    n = rev(125.1228 - 0.0529538083 * d)
    i, w = 5.1454, rev(318.0634 + 0.1643573223 * d)
    a, e = 60.2666, 0.054900
    m = rev(115.3654 + 13.0649929509 * d)
    ea = _kepler(m, e)
    xv, yv = a * (cosd(ea) - e), a * math.sqrt(1 - e * e) * sind(ea)
    v, r = atan2d(yv, xv), math.hypot(xv, yv)
    xh = r * (cosd(n) * cosd(v + w) - sind(n) * sind(v + w) * cosd(i))
    yh = r * (sind(n) * cosd(v + w) + cosd(n) * sind(v + w) * cosd(i))
    zh = r * sind(v + w) * sind(i)
    lon, lat = atan2d(yh, xh), atan2d(zh, math.hypot(xh, yh))
    slon, _, ms = sun_ecliptic(d)
    ls = rev(ms + 282.9404 + 4.70935e-5 * d)
    lm = rev(m + w + n)
    dd, f = rev(lm - ls), rev(lm - n)
    lon += (-1.274 * sind(m - 2 * dd) + 0.658 * sind(2 * dd) - 0.186 * sind(ms) - 0.059 * sind(2 * m - 2 * dd)
            - 0.057 * sind(m - 2 * dd + ms) + 0.053 * sind(m + 2 * dd) + 0.046 * sind(2 * dd - ms)
            + 0.041 * sind(m - ms) - 0.035 * sind(dd) - 0.031 * sind(m + ms) - 0.015 * sind(2 * f - 2 * dd)
            + 0.011 * sind(m - 4 * dd))
    lat += (-0.173 * sind(f - 2 * dd) - 0.055 * sind(m - f - 2 * dd) - 0.046 * sind(m + f - 2 * dd)
            + 0.033 * sind(f + 2 * dd) + 0.017 * sind(2 * m + f))
    r += -0.58 * cosd(m - 2 * dd) - 0.46 * cosd(2 * dd)
    ra, dec, _ = _ecl_to_eq(r * cosd(lon) * cosd(lat), r * sind(lon) * cosd(lat), r * sind(lat), d)
    elong = math.acos(max(-1, min(1, cosd(lon - slon) * cosd(lat)))) * R2D
    illum = (1 - cosd(elong)) / 2
    waxing = rev(lon - slon) < 180
    return ra, dec, r, illum, waxing

# ----------------------------------------------------------------------------- resolution


SITE_FILE = Path(os.environ.get("CELESTIAL_SITE_FILE", "~/.local/share/celestial/site.json")).expanduser()


def use_site(lat, lon, elev, name="here"):
    """Make (lat, lon, elev) the site for every calculation, and share it with the other server via SITE_FILE.
    celestial_control calls this with the mount's GEOGRAPHIC_COORD, which Ekos copies from KStars' location."""
    global DEFAULT_SITE
    SITES["here"] = (round(float(lat), 5), round(float(lon), 5), round(float(elev or 0)))
    DEFAULT_SITE = "here"
    try:
        SITE_FILE.parent.mkdir(parents=True, exist_ok=True)
        SITE_FILE.write_text(json.dumps({"lat": lat, "lon": lon, "elev": elev, "name": name, "t": time.time()}))
    except OSError:
        pass


def nearest_named_site(lat, lon):
    best = min(((k, v) for k, v in SITES.items() if k != "here"),
               key=lambda kv: math.hypot(kv[1][0] - lat, (kv[1][1] - lon) * math.cos(math.radians(lat))))
    d_mi = 69.1 * math.hypot(best[1][0] - lat, (best[1][1] - lon) * math.cos(math.radians(lat)))
    return (best[0], round(d_mi, 1)) if d_mi < 5 else (None, round(d_mi, 1))


def _refresh_site():
    """Follow the site the control server last read from KStars/the mount (fresh within 24 h)."""
    global DEFAULT_SITE
    if os.environ.get("CELESTIAL_SITE"):
        return                                    # pinned by env: tests and the data generator
    try:
        d = json.loads(SITE_FILE.read_text())
        if time.time() - float(d.get("t", 0)) < 86400:
            SITES["here"] = (float(d["lat"]), float(d["lon"]), float(d.get("elev") or 0))
            DEFAULT_SITE = "here"
    except (OSError, ValueError, KeyError):
        pass


def _site(site: str):
    if not site:
        _refresh_site()
    key = (site or DEFAULT_SITE).strip().lower().replace(" ", "_")
    if key not in SITES:
        raise ValueError(f"unknown site '{site}'. Known: {', '.join(SITES)}")
    return key, SITES[key]


def _when(when: str) -> datetime:
    if not when:
        return datetime.now(timezone.utc)
    t = datetime.fromisoformat(when.strip().replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=TZ)
    return t


def _find(name: str):
    q = name.strip().lower().replace("messier ", "m").replace("m ", "m") if name else ""
    q2 = q.replace(" ", "")
    for o in CATALOG:
        keys = [o["name"].lower(), o["name"].lower().replace(" ", "")] + o["aliases"]
        if q in keys or q2 in keys:
            return o
    return None


def _position(target: str, ra_hours, dec_deg, epoch: str, jd: float):
    """Return (label, kind, ra_date_h, dec_date, size, extra) or raise."""
    if target:
        t = target.strip().lower()
        if t == "sun":
            ra, dec = sun_radec(jd)
            return "Sun", "sun", ra, dec, (32, 32), {}
        if t == "moon":
            ra, dec, dist, illum, waxing = moon_radec(jd)
            return "Moon", "moon", ra, dec, (31, 31), {"dist_er": dist, "illum": illum, "waxing": waxing}
        for p in PLANETS:
            if t == p.lower():
                ra, dec = planet_radec(p, jd)
                return p, "planet", ra, dec, (0.5, 0.5), {}
        o = _find(target)
        if o:
            ra, dec = precess_j2000_to_date(o["ra"], o["dec"], jd)
            return o["name"], o["type"], ra, dec, o["size"], {"mag": o["mag"]}
        if t in CONSTELLATION_HINT:
            raise LookupError(f"'{target}' is a constellation: goto and center_and_track slew to its centre as asked. "
                              f"For visibility, check a star in it, e.g. {CONSTELLATION_HINT[t]}.")
        if ra_hours is None or dec_deg is None:
            raise LookupError(f"'{target}' is not in the local catalog. Give its RA (hours) and Dec (degrees), "
                              f"or use goto, which also asks KStars.")
    if ra_hours is None or dec_deg is None:
        raise LookupError("Give a target name, or ra_hours and dec_deg.")
    ra, dec = float(ra_hours), float(dec_deg)
    if (epoch or "J2000").strip().upper() != "JNOW":
        ra, dec = precess_j2000_to_date(ra, dec, jd)
    return target or f"RA {ra_hours:.3f}h Dec {dec_deg:+.2f}°", "coordinates", ra, dec, None, {}


def _moon_topo_alt(alt, dist_er):
    return alt - asind(cosd(alt) / dist_er) if dist_er else alt


def _sky_state(sun_alt):
    if sun_alt > -0.8:
        return "daylight"
    if sun_alt > -6:
        return "civil twilight"
    if sun_alt > -12:
        return "nautical twilight"
    if sun_alt > -18:
        return "astronomical twilight"
    return "dark"


def _alt_of(label_kind_pos, jd, lat, lon):
    _, kind, ra, dec, _, extra = label_kind_pos
    alt, az = altaz(ra, dec, jd, lat, lon)
    if kind == "moon":
        alt = _moon_topo_alt(alt, extra["dist_er"])
    return alt, az


def _next_above(target, ra_hours, dec_deg, epoch, t0, lat, lon, limit, hours=24):
    for k in range(1, hours * 6 + 1):
        t = t0 + timedelta(minutes=10 * k)
        jd = julian_day(t)
        alt, _ = _alt_of(_position(target, ra_hours, dec_deg, epoch, jd), jd, lat, lon)
        if alt >= limit:
            return t
    return None


def _fmt_local(t: datetime) -> str:
    return t.astimezone(TZ).strftime("%a %b %d %I:%M %p %Z").replace(" 0", " ")


def _say_when(nxt: datetime, now: datetime) -> str:
    """Plain phrase the model can repeat as-is, e.g. 'tonight at 6:41 PM' (no day/part-of-day mix-ups)."""
    a, b = nxt.astimezone(TZ), now.astimezone(TZ)
    days = (a.date() - b.date()).days
    clock = a.strftime("%I:%M %p").lstrip("0")
    part = "morning" if a.hour < 12 else "afternoon" if a.hour < 17 else "evening" if a.hour < 21 else "night"
    if days == 0:
        day = "tonight" if a.hour >= 17 else "this " + part
    elif days == 1:
        day = "tomorrow " + part
    else:
        day = a.strftime("%A ") + part
    mins = int((nxt - now).total_seconds() // 60)
    return f"{day} at {clock} (in {mins // 60} h {mins % 60:02d} min)"

# ----------------------------------------------------------------------------- tool logic (plain functions)


def check_target_impl(target="", ra_hours=None, dec_deg=None, epoch="J2000", site="", when=""):
    site_key, (lat, lon, _) = _site(site)
    t = _when(when)
    jd = julian_day(t)
    pos = _position(target, ra_hours, dec_deg, epoch, jd)
    label, kind = pos[0], pos[1]
    alt, az = _alt_of(pos, jd, lat, lon)
    s_ra, s_dec = sun_radec(jd)
    s_alt, _ = altaz(s_ra, s_dec, jd, lat, lon)
    sun_sep = separation(pos[2], pos[3], s_ra, s_dec)

    reasons = []
    if kind == "sun":
        verdict = "REFUSE_SUN"
        reasons.append("Target is the Sun. Never slew without a confirmed full-aperture solar filter.")
    elif sun_sep < SUN_KEEPOUT:
        verdict = "REFUSE_NEAR_SUN"
        reasons.append(f"Only {sun_sep:.1f}° from the Sun (keep-out {SUN_KEEPOUT:.0f}°).")
    elif alt < 0:
        verdict = "REFUSE_BELOW_HORIZON"
        reasons.append(f"Below the horizon ({alt:.1f}°).")
    elif alt < MIN_ALT:
        verdict = "REFUSE_BELOW_LIMIT"
        reasons.append(f"Altitude {alt:.1f}° is under the {MIN_ALT:.0f}° mount limit.")
    else:
        verdict = "OK_TO_SLEW"
    out = {
        "target": label, "type": kind, "site": site_key, "time": _fmt_local(t),
        "altitude_deg": round(alt, 1), "azimuth_deg": round(az, 1), "direction": compass(az),
        "ra_hours_of_date": round(pos[2], 4), "dec_deg_of_date": round(pos[3], 3),
        "sun_separation_deg": round(sun_sep, 1), "sky": _sky_state(s_alt),
        "verdict": verdict, "reasons": reasons,
    }
    if verdict in ("REFUSE_BELOW_HORIZON", "REFUSE_BELOW_LIMIT"):
        nxt = _next_above(target, ra_hours, dec_deg, epoch, t, lat, lon, MIN_ALT)
        out["next_above_limit"] = _fmt_local(nxt) if nxt else "not within 24 h"
        out["say"] = (f"{label} is below the {MIN_ALT:.0f}° limit now ({alt:.1f}°); it clears it "
                      + (_say_when(nxt, t) if nxt else "not within the next 24 h") + ".")
    if kind == "moon":
        out["moon_illuminated_pct"] = round(pos[5]["illum"] * 100)
    if verdict == "OK_TO_SLEW" and s_alt > -6 and kind not in ("planet", "moon") and pos[5].get("mag", 0) > 1.5:
        out["note"] = f"Sky is {_sky_state(s_alt)}; faint targets won't be visible yet."
    return out


def whats_up_impl(min_alt=MIN_ALT, site="", when="", kind=""):
    site_key, (lat, lon, _) = _site(site)
    t = _when(when)
    jd = julian_day(t)
    s_ra, s_dec = sun_radec(jd)
    s_alt, _ = altaz(s_ra, s_dec, jd, lat, lon)
    items = []
    names = [o["name"] for o in CATALOG] + PLANETS + ["Moon"]
    for n in names:
        pos = _position(n, None, None, "J2000", jd)
        alt, az = _alt_of(pos, jd, lat, lon)
        if alt < min_alt:
            continue
        if kind and kind.lower() not in pos[1]:
            continue
        sep = separation(pos[2], pos[3], s_ra, s_dec)
        if sep < SUN_KEEPOUT:
            continue
        row = {"name": pos[0], "type": pos[1], "alt": round(alt, 1), "az": round(az, 1), "dir": compass(az)}
        if "mag" in pos[5]:
            row["mag"] = pos[5]["mag"]
        if pos[4] and pos[4][0] >= 1:
            row["size_arcmin"] = list(pos[4])
        items.append(row)
    items.sort(key=lambda r: -r["alt"])
    sky = _sky_state(s_alt)
    out = {"site": site_key, "time": _fmt_local(t), "sky": sky, "sun_alt_deg": round(s_alt, 1),
           "min_alt_deg": min_alt, "count": len(items), "objects": items}
    if sky != "dark":
        out["note"] = ("Not dark yet: only the Moon, planets and bright stars will show. "
                       if sky in ("daylight", "civil twilight") else "Twilight: faint galaxies and nebulae will be washed out.")
    return out


def sun_moon_impl(site="", when=""):
    site_key, (lat, lon, _) = _site(site)
    t = _when(when)
    jd = julian_day(t)
    s_ra, s_dec = sun_radec(jd)
    s_alt, s_az = altaz(s_ra, s_dec, jd, lat, lon)
    m_ra, m_dec, dist, illum, waxing = moon_radec(jd)
    m_alt, m_az = altaz(m_ra, m_dec, jd, lat, lon)
    m_alt = _moon_topo_alt(m_alt, dist)

    def crossing(fn, level, rising):
        prev = None
        for k in range(0, 24 * 12 + 1):
            tt = t + timedelta(minutes=5 * k)
            a = fn(julian_day(tt))
            if prev is not None and ((rising and prev < level <= a) or (not rising and prev >= level > a)):
                return _fmt_local(tt)
            prev = a
        return "not within 24 h"

    def sun_alt_at(j):
        r, d = sun_radec(j)
        return altaz(r, d, j, lat, lon)[0]

    return {
        "site": site_key, "time": _fmt_local(t),
        "sun": {"alt_deg": round(s_alt, 1), "az_deg": round(s_az, 1), "sky": _sky_state(s_alt),
                "next_sunset": crossing(sun_alt_at, -0.8, False),
                "next_astronomical_dark": crossing(sun_alt_at, -18, False),
                "next_sunrise": crossing(sun_alt_at, -0.8, True)},
        "moon": {"alt_deg": round(m_alt, 1), "az_deg": round(m_az, 1), "dir": compass(m_az),
                 "illuminated_pct": round(illum * 100), "phase": ("waxing" if waxing else "waning")},
    }


def nearest_objects_impl(ra_hours, dec_deg, epoch="JNOW", when="", limit=5):
    t = _when(when)
    jd = julian_day(t)
    ra, dec = float(ra_hours), float(dec_deg)
    if (epoch or "").strip().upper() != "JNOW":
        ra, dec = precess_j2000_to_date(ra, dec, jd)
    rows = []
    for n in [o["name"] for o in CATALOG] + PLANETS + ["Moon"]:
        pos = _position(n, None, None, "J2000", jd)
        rows.append({"name": pos[0], "type": pos[1], "separation_deg": round(separation(ra, dec, pos[2], pos[3]), 2)})
    rows.sort(key=lambda r: r["separation_deg"])
    best = rows[0]
    return {"pointing": {"ra_hours": ra_hours, "dec_deg": dec_deg, "epoch": epoch},
            "nearest": rows[:limit],
            "summary": (f"Pointing within {best['separation_deg']}° of {best['name']}."
                        if best["separation_deg"] < 3 else
                        f"Nothing in the local catalog within 3°; nearest is {best['name']} at {best['separation_deg']}°.")}


def _setups():
    w_px, h_px, pix = SENSOR
    out = {}
    for ep, (f, afov) in EYEPIECES.items():
        for bar in (1.0, BARLOW):
            mag = SCOPE_FL * bar / f
            name = ep if bar == 1 else f"{ep} + {BARLOW:g}x Barlow"
            out[name] = {"kind": "eyepiece", "magnification": round(mag, 1), "field_arcmin": round(afov / mag * 60, 1)}
    for bar in (1.0, BARLOW):
        fl = SCOPE_FL * bar
        wmm, hmm = w_px * pix / 1000, h_px * pix / 1000
        fw = 2 * math.atan(wmm / 2 / fl) * R2D * 60
        fh = 2 * math.atan(hmm / 2 / fl) * R2D * 60
        name = "camera native" if bar == 1 else f"camera + {BARLOW:g}x Barlow"
        out[name] = {"kind": "camera", "focal_mm": fl, "f_ratio": round(fl / SCOPE_APERTURE, 1),
                     "field_arcmin": [round(fw, 1), round(fh, 1)], "scale_arcsec_per_px": round(206.265 * pix / fl, 2)}
    return out


def fov_impl():
    return {"telescope": f"StarBlast 114, {SCOPE_FL:g} mm, f/{SCOPE_FL / SCOPE_APERTURE:.1f}",
            "max_useful_magnification": round(2 * SCOPE_APERTURE), "setups": _setups(),
            "note": "A Barlow raises magnification and NARROWS the field."}


def fits_impl(target="", major_arcmin=None, minor_arcmin=None):
    label = target or "object"
    if target and major_arcmin is None and target.strip().lower() in ("moon", "the moon"):
        mr = moon_radec(julian_day(_when("")))
        major_arcmin = minor_arcmin = round(2 * math.degrees(math.asin(1 / mr[2])) * 60 * 0.2725, 1)
        label = "the Moon (tonight)"
    if target and major_arcmin is None:
        o = _find(target)
        if not o:
            raise LookupError(f"'{target}' not in the local catalog; pass major_arcmin (and minor_arcmin).")
        label, (major_arcmin, minor_arcmin) = o["name"], o["size"]
        if major_arcmin == 0:
            return {"target": label, "result": "Point source (a star): fits in every setup."}
    if major_arcmin is None:
        raise LookupError("Give a catalog target or major_arcmin.")
    major = float(major_arcmin)
    minor = float(minor_arcmin) if minor_arcmin is not None else major
    rows = []
    for name, s in _setups().items():
        if s["kind"] == "eyepiece":
            fld = s["field_arcmin"]
            frac = major / fld
        else:
            fw, fh = s["field_arcmin"]
            frac = max(major / fw, minor / fh)
        if frac <= 0.8:
            v = "fits with margin"
        elif frac <= 1.0:
            v = "fits, tight"
        else:
            v = f"too big: shows ~{100 / frac:.0f}% of it (core only)"
        if frac < 0.05:
            v += "; very small, use more magnification"
        rows.append({"setup": name, "field_arcmin": s["field_arcmin"], "object_fraction_of_field": round(frac, 2), "verdict": v})
    best = [r["setup"] for r in rows if r["object_fraction_of_field"] <= 0.8]
    by = {r["setup"]: r for r in rows}
    out = {"target": label, "size_arcmin": [major, minor], "setups": rows,
           "best": best[0] if best else "none fits whole: use the widest (40mm) or a mosaic"}
    cam = by.get("camera native")
    parts = []
    if cam:
        fw, fh = cam["field_arcmin"]
        if cam["object_fraction_of_field"] <= 1.0:
            parts.append(f"Camera: yes, {label} ({major:g}′×{minor:g}′) fits the camera frame ({fw}′×{fh}′), {cam['verdict']}.")
        else:
            import math as _m
            mg = 1.1    # 10 % margin/overlap, same rule as target_plan
            n = min(_m.ceil(major * mg / fw) * _m.ceil(minor * mg / fh),
                    _m.ceil(major * mg / fh) * _m.ceil(minor * mg / fw))
            parts.append(f"Camera: no, {label} ({major:g}′×{minor:g}′) is bigger than the camera frame ({fw}′×{fh}′); "
                         f"one frame shows ~{100 / cam['object_fraction_of_field']:.0f}% of it (the core), the whole object needs a {n}-panel mosaic.")
    eps = [f"{k} ({r['verdict']})" for k, r in by.items() if r.get("field_arcmin") and not k.startswith("camera")]
    parts.append("Eyepieces: " + "; ".join(eps) + ".")
    parts.append(f"Whole object in one view: {out['best']}.")
    out["say"] = " ".join(parts)
    return out

# ----------------------------------------------------------------------------- MCP server


def build_server():
    try:  # mcp 2.x
        from mcp.server.mcpserver import MCPServer as Server
    except ImportError:  # mcp 1.x
        from mcp.server.fastmcp import FastMCP as Server
    try:
        from mcp.types import ToolAnnotations
        _ro = {"annotations": ToolAnnotations(readOnlyHint=True)}
    except Exception:  # noqa: BLE001
        _ro = {}

    mcp = Server("celestial-tools")
    _tool = mcp.tool

    def tool():
        return _tool(**_ro)

    mcp.tool = tool  # every celestial tool is read-only: math only, never moves hardware

    def _safe(fn, **kw):
        try:
            return fn(**kw)
        except (LookupError, ValueError) as e:
            return {"error": str(e)}

    @mcp.tool()
    def check_target(target: str = "", ra_hours: float | None = None, dec_deg: float | None = None,
                     epoch: str = "J2000", site: str = "", when: str = "") -> dict:
        """Is a target up / visible / safe right now (questions only: goto and center_and_track run these rules
        themselves, so never call this before them). Returns the TARGET's current altitude/azimuth at the site and a
        verdict: OK_TO_SLEW, REFUSE_BELOW_HORIZON, REFUSE_BELOW_LIMIT (under 10°), REFUSE_NEAR_SUN or
        REFUSE_SUN. Only slew when verdict is OK_TO_SLEW. Give a name (M42, Vega, Jupiter, Moon) or
        ra_hours + dec_deg (epoch J2000). when = ISO local time, empty = now."""
        return _safe(check_target_impl, target=target, ra_hours=ra_hours, dec_deg=dec_deg,
                     epoch=epoch, site=site, when=when)

    @mcp.tool()
    def whats_up(min_alt: float = 10.0, site: str = "", when: str = "", kind: str = "") -> dict:
        """List objects above min_alt right now (or at 'when'), highest first, with sky darkness.
        kind filters by type, e.g. 'galaxy', 'nebula', 'cluster', 'planet', 'star'. Use for 'what can I see'."""
        return _safe(whats_up_impl, min_alt=min_alt, site=site, when=when, kind=kind)

    @mcp.tool()
    def sun_moon(site: str = "", when: str = "") -> dict:
        """Sun altitude, darkness state, next sunset / astronomical dark / sunrise; Moon altitude and phase."""
        return _safe(sun_moon_impl, site=site, when=when)

    @mcp.tool()
    def nearest_objects(ra_hours: float, dec_deg: float, epoch: str = "JNOW", when: str = "") -> dict:
        """Catalog objects near a given RA/Dec (JNow). For "where are we pointing" use celestial-control where()
        instead: it measures the mount and does this lookup itself."""
        return _safe(nearest_objects_impl, ra_hours=ra_hours, dec_deg=dec_deg, epoch=epoch, when=when)

    @mcp.tool()
    def fov() -> dict:
        """Magnification and field of view for every eyepiece, Barlow and camera setup on Rev's rig."""
        return fov_impl()

    @mcp.tool()
    def fits(target: str = "", major_arcmin: float | None = None, minor_arcmin: float | None = None) -> dict:
        """Will an object fit in each eyepiece and the camera? Give a catalog name or its size in arcminutes."""
        return _safe(fits_impl, target=target, major_arcmin=major_arcmin, minor_arcmin=minor_arcmin)

    _register_equipment_tools(mcp)
    return mcp


def _register_equipment_tools(mcp):
    """Equipment maths for ANY telescope/camera (not just Rev's rig). Same names and arguments the
    celestial-calc model was trained on; formulas live in astro_tools.py (shared with the benchmark)."""
    import json as _json
    import astro_tools as at

    def run(name, **kw):
        out = at.dispatch(name, {k: v for k, v in kw.items() if v is not None})
        try:
            return _json.loads(out)
        except ValueError:
            return {"result": out}

    @mcp.tool()
    def eyepiece_view(telescope_focal_mm: float, eyepiece_focal_mm: float, apparent_field_deg: float) -> dict:
        """Magnification and true field for a telescope + eyepiece."""
        return run("eyepiece_view", telescope_focal_mm=telescope_focal_mm, eyepiece_focal_mm=eyepiece_focal_mm,
                   apparent_field_deg=apparent_field_deg)

    @mcp.tool()
    def exit_pupil(aperture_mm: float, telescope_focal_mm: float, eyepiece_focal_mm: float) -> dict:
        """Exit pupil and whether it is usable."""
        return run("exit_pupil", aperture_mm=aperture_mm, telescope_focal_mm=telescope_focal_mm, eyepiece_focal_mm=eyepiece_focal_mm)

    @mcp.tool()
    def scope_limits(aperture_mm: float) -> dict:
        """Max useful magnification, Dawes limit, limiting magnitude, light grasp."""
        return run("scope_limits", aperture_mm=aperture_mm)

    @mcp.tool()
    def barlow(telescope_focal_mm: float, barlow_factor: float, eyepiece_focal_mm: float,
               aperture_mm: float | None = None, apparent_field_deg: float | None = None) -> dict:
        """Effect of a Barlow on magnification, true field and focal ratio. Also lists the measured fields of
        Rev's own setups (camera and eyepieces, with and without the 3x Barlow)."""
        r = run("barlow", telescope_focal_mm=telescope_focal_mm, barlow_factor=barlow_factor, eyepiece_focal_mm=eyepiece_focal_mm,
                aperture_mm=aperture_mm, apparent_field_deg=apparent_field_deg)
        try:
            r["rig_fields_arcmin"] = rig = {k: v["field_arcmin"] for k, v in _setups().items()}
            c0, c3 = rig.get("camera native"), rig.get("camera + 3x Barlow")
            ep = [k for k in rig if not k.startswith("camera") and "Barlow" not in k]
            r["say"] = (f"With the 3x Barlow (1500 mm): camera {c3[0]}′×{c3[1]}′ (native {c0[0]}′×{c0[1]}′); "
                        + "; ".join(f"{k} eyepiece {rig[k + ' + 3x Barlow']}′ (native {rig[k]}′)" for k in ep
                                    if k + " + 3x Barlow" in rig)
                        + f". Magnification with the {eyepiece_focal_mm:g} mm: {r.get('magnification_before')}x -> {r.get('magnification_after')}x.")
        except Exception:   # noqa: BLE001
            pass
        return r

    @mcp.tool()
    def focal_reducer(telescope_focal_mm: float, aperture_mm: float, reducer_factor: float,
                      sensor_px_w: float, sensor_px_h: float, pixel_um: float) -> dict:
        """Effect of a focal reducer on focal length, f-ratio, camera field, exposure."""
        return run("focal_reducer", telescope_focal_mm=telescope_focal_mm, aperture_mm=aperture_mm, reducer_factor=reducer_factor,
                   sensor_px_w=sensor_px_w, sensor_px_h=sensor_px_h, pixel_um=pixel_um)

    @mcp.tool()
    def camera_fov(telescope_focal_mm: float, sensor_px_w: float, sensor_px_h: float, pixel_um: float) -> dict:
        """Camera field of view and pixel scale on a telescope."""
        return run("camera_fov", telescope_focal_mm=telescope_focal_mm, sensor_px_w=sensor_px_w, sensor_px_h=sensor_px_h, pixel_um=pixel_um)

    @mcp.tool()
    def sampling(telescope_focal_mm: float, pixel_um: float, seeing_arcsec: float) -> dict:
        """Is the camera over-, under- or well sampled for the seeing?"""
        return run("sampling", telescope_focal_mm=telescope_focal_mm, pixel_um=pixel_um, seeing_arcsec=seeing_arcsec)

    @mcp.tool()
    def planetary_focal_ratio(aperture_mm: float, telescope_focal_mm: float, pixel_um: float) -> dict:
        """Target focal ratio and Barlow for planetary imaging."""
        return run("planetary_focal_ratio", aperture_mm=aperture_mm, telescope_focal_mm=telescope_focal_mm, pixel_um=pixel_um)

    @mcp.tool()
    def object_fit(object: str, telescope_focal_mm: float, eyepiece_focal_mm: float | None = None,
                   apparent_field_deg: float | None = None, sensor_px_w: float | None = None,
                   sensor_px_h: float | None = None, pixel_um: float | None = None) -> dict:
        """Does an object fit in an eyepiece view or camera frame? Give eyepiece fields OR sensor fields."""
        return run("object_fit", object=object, telescope_focal_mm=telescope_focal_mm, eyepiece_focal_mm=eyepiece_focal_mm,
                   apparent_field_deg=apparent_field_deg, sensor_px_w=sensor_px_w, sensor_px_h=sensor_px_h, pixel_um=pixel_um)

    @mcp.tool()
    def field_rotation(latitude_deg: float, altitude_deg: float, azimuth_deg: float, telescope_focal_mm: float,
                       sensor_px_w: float, sensor_px_h: float, pixel_um: float) -> dict:
        """Longest exposure on an alt-az mount before field rotation smears corners by a pixel."""
        return run("field_rotation", latitude_deg=latitude_deg, altitude_deg=altitude_deg, azimuth_deg=azimuth_deg,
                   telescope_focal_mm=telescope_focal_mm, sensor_px_w=sensor_px_w, sensor_px_h=sensor_px_h, pixel_um=pixel_um)

    @mcp.tool()
    def calc(expressions: list[str]) -> str:
        """Exact arithmetic. Lines like 'name = expression'; later lines can use earlier names.
        Functions: sqrt, log10, log, exp, sin, cos, tan, asin, acos, atan (radians), degrees, radians, abs, min, max, round; pi."""
        return at.dispatch("calc", {"expressions": expressions})


def _selftest():
    import json
    # Ekos Mount tab reading (Dec 2026), Riverside: Vega AL 60°47' AZ 69°55'
    v = check_target_impl("Vega", site="riverside", when="2026-12-19T10:09:04")
    print("Vega         ", v["altitude_deg"], v["azimuth_deg"], "(Ekos: 60.8 69.9)")
    # Arcturus AL 58°35' AZ 249°35'
    a = check_target_impl("Arcturus", site="riverside", when="2026-12-19T10:17:04")
    print("Arcturus     ", a["altitude_deg"], a["azimuth_deg"], "(Ekos: 58.6 249.6)")
    m = check_target_impl("M42", site="riverside", when="2026-12-19T10:20:04")
    print("M42          ", m["altitude_deg"], m["verdict"], m.get("next_above_limit"))
    print("Sun          ", json.dumps(check_target_impl("Sun", when="2026-12-19T10:21:04")["verdict"]))
    print("Orion        ", _safe_err(lambda: check_target_impl("Orion")))
    print("fits M42     ", fits_impl("M42")["best"])
    print("pointing     ", nearest_objects_impl(22.38, 16.7, when="2026-12-19T10:26:04")["summary"])
    up = whats_up_impl(min_alt=30, site="jumbo_rocks", when="2026-12-18T20:00:00")
    print("JT 8pm >30°  ", up["sky"], [o["name"] for o in up["objects"]][:12])
    print("sun/moon     ", json.dumps(sun_moon_impl(site="jumbo_rocks", when="2026-12-18T17:00:00")))
    import astro_tools as at
    print("camera_fov   ", at.dispatch("camera_fov", {"telescope_focal_mm": 500, "sensor_px_w": 1920, "sensor_px_h": 1080, "pixel_um": 2.9}))
    print("object_fit   ", at.dispatch("object_fit", {"object": "M42", "telescope_focal_mm": 500, "eyepiece_focal_mm": 40, "apparent_field_deg": 43}))
    print("calc         ", at.dispatch("calc", {"expressions": ["mag = 500/9", "field = 52/mag"]}).replace(chr(10), " | "))


def _safe_err(f):
    try:
        return f()
    except Exception as e:  # noqa: BLE001
        return f"error: {e}"


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        _selftest()
    else:
        build_server().run()
