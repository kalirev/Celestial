import os, sys
sys.path.insert(0, __import__("os").path.abspath(__import__("os").path.join(__import__("os").path.dirname(__file__), "..", "..")))
import celestial_control as cc, celestial_ops as ops, celestial_tools as ct
cc.STATE_FILE = cc.Path("/tmp/t2-state.json")
fb = cc.FakeBus(when="2026-12-23T00:30:00", parked=False)
jd = ct.julian_day(ct._when("2026-12-23T00:30:00")); mr, md = ct.moon_radec(jd)[:2]
fb.bright = (mr, md, 0.26); fb.off = (0.0, 0.9)
_s = fb.sleep
fb.sleep = lambda d: (_s(d), __import__("time").sleep(0.05))   # real time passes so the parent can watch
ops._run(sys.argv[sys.argv.index("--job") + 1], cc.Rig(fb))
