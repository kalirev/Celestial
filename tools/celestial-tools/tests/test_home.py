import os, tempfile as _tf; _T = _tf.mkdtemp(prefix="celestial-test-")
os.environ.update(CELESTIAL_CAPTURE_DIR=_T + "/captures", CELESTIAL_CAL_LOG=_T + "/calibration.jsonl", CELESTIAL_STATE=_T + "/session.json", CELESTIAL_HOME=_T + "/home.json", CELESTIAL_SITE_FILE=_T + "/site.json")
import os, sys
os.environ.update(CELESTIAL_JOBS="/tmp/t4-jobs", CELESTIAL_CABLE="/tmp/t4-cable.json", CELESTIAL_HOME="/tmp/t4-home.json")
sys.path.insert(0, __import__("os").path.abspath(__import__("os").path.join(__import__("os").path.dirname(__file__), "..")))
if os.path.exists("/tmp/t4-home.json"): os.remove("/tmp/t4-home.json")
import celestial_control as cc
cc.STATE_FILE = cc.Path("/tmp/t4-state.json")
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or c
fb = cc.FakeBus(parked=True); fb.home_gate = True; fb.session_id = "111:5"
r = cc.Rig(fb)
g = r.goto("Vega"); ok(g["result"] == "refused" and "mount is home" in g["say"], "goto refused before home confirmed")
ok(r.park()["result"] != "refused", "park still allowed")
ok(r.find_target("Moon")["result"] == "refused", "find_target refused too")
print(r.home_confirm()["say"])
ok(r.goto("Vega")["result"] in ("on target",), "goto works after confirm")
fb.session_id = "222:9"   # Start INDI again
ok(r.goto("Vega")["result"] == "refused", "new INDI session -> asks again")
srv = cc.build_server(r); t = {x.name for x in srv._tool_manager.list_tools()}
ok("home_confirm" in t and "verify_frame" in t and "run_session" in t and "set_optical_profile" in t and len(t) == 41, f"{len(t)} MCP tools incl. home_confirm, run_session, set_optical_profile")
