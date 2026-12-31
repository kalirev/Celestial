import os, tempfile as _tf; _T = _tf.mkdtemp(prefix="celestial-test-")
os.environ.update(CELESTIAL_CAPTURE_DIR=_T + "/captures", CELESTIAL_CAL_LOG=_T + "/calibration.jsonl", CELESTIAL_STATE=_T + "/session.json", CELESTIAL_HOME=_T + "/home.json", CELESTIAL_SITE_FILE=_T + "/site.json")
import os, sys
os.environ.update(CELESTIAL_JOBS="/tmp/t6-jobs", CELESTIAL_CABLE="/tmp/t6-cable.json", CELESTIAL_SITE_FILE="/tmp/t6-site.json")
sys.path.insert(0, __import__("os").path.abspath(__import__("os").path.join(__import__("os").path.dirname(__file__), "..")))
import celestial_control as cc, celestial_tools as ct
cc.STATE_FILE = cc.Path("/tmp/t6-state.json")
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or c
print(cc._parse_coord('34°03′08″ N'), cc._parse_coord('118°14’37” W'), cc._parse_elev("305 ft"))
ok(abs(cc._parse_coord('34°03\'08" N') - 34.05222) < 1e-4 and abs(cc._parse_coord("118°14'37\" W") + 118.24361) < 1e-4, "DMS parse")
r = cc.Rig(cc.FakeBus(parked=False))
o = r.set_site('34°03\'08" N', "118°14'37\" W", "305 ft"); print(o["say"]); ok(o.get("mount_ok"), "mount read back")
ok(ct.SITES["here"][0] == 34.05222, "sky maths use it")
g = r.north_guide(); print(g["say"]); print(g)
ok(g["solar_noon"] is not None, "solar noon computed")
