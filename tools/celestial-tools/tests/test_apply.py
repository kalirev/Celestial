import os, tempfile as _tf; _T = _tf.mkdtemp(prefix="celestial-test-")
os.environ.update(CELESTIAL_CAPTURE_DIR=_T + "/captures", CELESTIAL_CAL_LOG=_T + "/calibration.jsonl", CELESTIAL_STATE=_T + "/session.json", CELESTIAL_HOME=_T + "/home.json", CELESTIAL_SITE_FILE=_T + "/site.json")
import os, sys, json
os.environ["CELESTIAL_JOBS"] = "/tmp/t1-jobs"; os.environ["CELESTIAL_CABLE"] = "/tmp/t1-cable.json"
sys.path.insert(0, __import__("os").path.abspath(__import__("os").path.join(__import__("os").path.dirname(__file__), "..")))
import celestial_control as cc
cc.STATE_FILE = cc.Path("/tmp/t1-state.json"); cc.STATE_FILE.unlink(missing_ok=True)
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or c
res = []
def run(modes):
    fb = cc.FakeBus(when="2026-12-23T00:30:00", parked=False)
    if modes is not None: fb.track_modes = modes
    r = cc.Rig(fb)
    return r.apply_settings("Moon"), fb
out, fb = run(None)
items = [i.get("setting") or i.get("what") for i in out.get("items", out.get("applied", []))]
print(json.dumps(out, default=str)[:1500])
order = [i["how"].split(".")[0] for i in out["items"]]
res.append(ok(order.index("CCD_BINNING") < order.index("CCD_STREAM_FRAME"), "binning set before the video frame (bug #12)"))
res.append(ok(out["items"][0]["ok"] and "TRACK_LUNAR" in out["items"][0]["how"], "lunar mode used when the driver has it"))
out, fb = run(("TRACK_SIDEREAL", "TRACK_CUSTOM"))
tr = [i for i in out["items"] if i["how"].startswith("TELESCOPE")]
print(json.dumps(tr, indent=1))
ra = fb.store.get(("Telescope Simulator", "TELESCOPE_TRACK_RATE", "TRACK_RATE_RA"))
res.append(ok(all(i["ok"] for i in tr) and ra and 14.3 < ra < 14.7, f"no TRACK_LUNAR -> custom rate {ra}\"/s (Moon ≈ 14.5)"))
out, fb = run(("TRACK_SIDEREAL",))
tr = [i for i in out["items"] if "tracking" in i["what"]]
print(json.dumps(tr, indent=1)); print(out.get("say"))
res.append(ok(tr and "lock_on" in json.dumps(tr), "sidereal-only driver -> honest 'corrected by lock_on' note"))
print(f"\n{sum(res)}/{len(res)} passed")
