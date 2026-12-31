import os, tempfile as _tf; _T = _tf.mkdtemp(prefix="celestial-test-")
os.environ.update(CELESTIAL_CAPTURE_DIR=_T + "/captures", CELESTIAL_CAL_LOG=_T + "/calibration.jsonl", CELESTIAL_STATE=_T + "/session.json", CELESTIAL_HOME=_T + "/home.json", CELESTIAL_SITE_FILE=_T + "/site.json")
import os, sys, json, math, time
os.environ["CELESTIAL_JOBS"] = "/tmp/t0-jobs"; os.environ["CELESTIAL_CABLE"] = "/tmp/t0-cable.json"
sys.path.insert(0, __import__("os").path.abspath(__import__("os").path.join(__import__("os").path.dirname(__file__), "..")))
import shutil; shutil.rmtree("/tmp/t0-jobs", ignore_errors=True)
if os.path.exists("/tmp/t0-cable.json"): os.remove("/tmp/t0-cable.json")
import celestial_control as cc, celestial_ops as ops, celestial_tools as ct
cc.STATE_FILE = cc.Path("/tmp/t0-state.json"); cc.STATE_FILE.unlink(missing_ok=True)
ok = lambda c, m: print(("PASS " if c else "FAIL ") + m) or c
res = []

def moon_rig(off_deg=(0.0, 0.0)):
    fb = cc.FakeBus(when="2026-12-23T00:30:00", parked=False)
    jd = ct.julian_day(ct._when("2026-12-23T00:30:00"))
    mr, md = ct.moon_radec(jd)[:2]
    fb.bright = (mr, md, 0.26)
    fb.off = (off_deg[0] / 15.0, off_deg[1]); fb.bright_rate = 1.02e-5
    return cc.Rig(fb), fb

# 1 find_target with 0.6 deg pointing error -> spiral finds it, syncs
r, fb = moon_rig((0.0, 0.9))
out = r.find_target("Moon", radius_deg=1.5)
print(json.dumps({k: out.get(k) for k in ("result", "pointing_error_deg", "frames", "center", "say")}, indent=1))
res.append(ok(out["result"] == "found" and out["frames"] > 1, "find_target spiral finds Moon 0.6° off"))
res.append(ok(getattr(fb, "syncs", 0) >= 1 and abs(fb.off[1]) < 0.1, f"sync removed the error (off now {fb.off[1]:.3f}°)"))
g = r.goto("Moon"); _, _, b, _ = r._shoot_blob(0.004, None)
res.append(ok(b is not None, "after sync, a plain goto lands the Moon in frame"))

# 2 find_target when already in frame
r, fb = moon_rig()
out = r.find_target("Moon")
res.append(ok(out["result"] == "found" and out["frames"] == 1, "find_target: in frame first shot"))

# 3 not found
r, fb = moon_rig((0.0, 5.0))
out = r.find_target("Moon", radius_deg=0.8)
res.append(ok(out["result"] == "not found", "find_target: reports not found honestly beyond radius"))

# 4 lock_on: moon moves vs sidereal tracking; loop keeps it centred
r, fb = moon_rig()
r.find_target("Moon")
out = r.lock_on("Moon", minutes=20, interval_s=30)
print(json.dumps(out, indent=1))
res.append(ok(out["result"] == "locked" and out["max_offset_pct"] < 15, "lock_on holds the Moon 20 min"))

# 5 cable wrap
ops.cable_reset(0.0)
for az in (90, 180, 270, 359, 80, 170):
    ops.cable_update(az)
t = ops.cable_load()["turned_deg"]
res.append(ok(abs(t - 530) < 1, f"cable counter accumulates through north: {t:+.0f}°"))
after, over = ops.cable_check(170, 280)
res.append(ok(over, f"cable_check refuses winding past limit ({after:+.0f}°)"))
ops.cable_reset(0.0)

# 6 jobs inline via MCP server + busy guard + status
r, fb = moon_rig()
srv = cc.build_server(r)
tools = {t.name: t for t in srv._tool_manager.list_tools()} if hasattr(srv, "_tool_manager") else None
print("tool count:", len(tools) if tools else "?")
res.append(ok(tools and {"find_target", "lock_on", "job_status", "unwind_cables", "cable_status"} <= set(tools), "new MCP tools registered"))
fn = lambda n: tools[n].fn
j = fn("find_target")("Moon", 1.0)
print("job:", json.dumps(j)[:300])
st = fn("job_status")("")
print("status:", json.dumps(st)[:400])
res.append(ok(st.get("result") == "done" and (st.get("detail") or {}).get("result") == "found", "job ran inline and status reports the result"))
# fake an active job to test busy guard
import subprocess; child = subprocess.Popen(["sleep", "60"])
ops._write("zzz", tool="lock_on", state="running", pid=child.pid, started=time.time(), progress=[])
b = fn("goto")("Vega")
res.append(ok(b.get("result") == "busy", "motion tool refused while a job runs: " + b.get("say", "")))
s = r.stop()
res.append(ok(any("job" in str(x) for x in s.get("aborted", [])), f"stop aborts the job too: {s.get('aborted')}"))
time.sleep(0.5); res.append(ok(child.poll() is not None, "job process actually terminated"))
res.append(ok(ops.active_job() is None, "no active job after stop"))
print(f"\n{sum(res)}/{len(res)} passed")
r, fb = moon_rig((0.0, 0.9))
out = r.lock_on("Moon", minutes=5, interval_s=30)
print(out.get("say"), "|", out.get("found_first"))
print(("PASS" if out["result"] == "locked" and out.get("found_first") else "FAIL") + " lock_on finds the Moon first when pointing is off")
