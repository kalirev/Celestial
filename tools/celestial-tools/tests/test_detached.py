import os, tempfile as _tf; _T = _tf.mkdtemp(prefix="celestial-test-")
os.environ.update(CELESTIAL_CAPTURE_DIR=_T + "/captures", CELESTIAL_CAL_LOG=_T + "/calibration.jsonl", CELESTIAL_STATE=_T + "/session.json", CELESTIAL_HOME=_T + "/home.json", CELESTIAL_SITE_FILE=_T + "/site.json")
import os, sys, time, json, shutil
os.environ["CELESTIAL_JOBS"] = "/tmp/t2-jobs"; os.environ["CELESTIAL_CABLE"] = "/tmp/t2-cable.json"
shutil.rmtree("/tmp/t2-jobs", ignore_errors=True)
sys.path.insert(0, __import__("os").path.abspath(__import__("os").path.join(__import__("os").path.dirname(__file__), "..")))
import celestial_ops as ops
j = ops.start("find_target", {"target": "Moon", "radius_deg": 1.5}, __import__("os").path.join(__import__("os").path.dirname(__file__), "stub", "fakejob.py"))
print("start:", j)
seen = set()
for _ in range(3000):
    st = ops.status("")
    if st.get("progress"): seen.add(st["progress"][-1]["msg"][:30])
    if st["result"] not in ("running", "starting"): break
    time.sleep(0.1)
print("final:", st["result"], st.get("say"))
print("progress samples seen while running:", len(seen))
print("PASS" if st["result"] == "done" and st["detail"]["result"] == "found" and len(seen) > 2 else "FAIL", "detached job + live progress")
j = ops.start("lock_on", {"target": "Moon", "minutes": 30}, __import__("os").path.join(__import__("os").path.dirname(__file__), "stub", "fakejob.py"))
time.sleep(4); print("running:", ops.status("")["result"])
k = ops.kill_active(); time.sleep(1.5)
st = ops.status(j["job"])
print("after kill:", st["result"], st.get("say"))
print("PASS" if st["result"] == "stopped" else "FAIL", "SIGTERM stops a running job and records it")
