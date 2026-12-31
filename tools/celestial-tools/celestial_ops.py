"""Celestial operations that need time or closed loops.

- Jobs: long operations (alignment, spiral search, lock-on, multi-clip video) run in a separate process and
  report progress to a file, so a chat client's tool timeout never cuts them off and a restarted tool server
  doesn't kill them. One active job at a time; motion tools refuse while it runs; stop() aborts it.
- Camera-axis calibration in the MOUNT's own axes (alt/az): on an alt-az mount the camera turns with the tube,
  so alt/az nudges map to fixed image directions regardless of field rotation.
- find_target: goto, then a square spiral of camera-field steps until the bright target appears; centre; sync.
- lock_on: keep a bright target centred for N minutes (closed loop on the image), logging drift.
- Cable wrap: cumulative azimuth turned since the cables were last straight; refuse slews past the limit.
"""
import json
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

JOBS_DIR = Path(os.environ.get("CELESTIAL_JOBS", "~/.local/share/celestial/jobs")).expanduser()
CABLE_FILE = Path(os.environ.get("CELESTIAL_CABLE", "~/.local/share/celestial/cable.json")).expanduser()
CABLE_LIMIT_DEG = float(os.environ.get("CELESTIAL_CABLE_LIMIT", "270"))
JOB_TOOLS = ("align_rig", "find_target", "lock_on", "record_video", "drift_check", "unwind_cables")


# ------------------------------------------------------------------------------------------------- jobs
def _job_path(jid):
    return JOBS_DIR / f"{jid}.json"


def _read(jid):
    try:
        return json.loads(_job_path(jid).read_text())
    except (OSError, ValueError):
        return None


def _write(jid, **kv):
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    d = _read(jid) or {"id": jid}
    d.update(kv, updated=time.time())
    tmp = _job_path(jid).with_suffix(".tmp")
    tmp.write_text(json.dumps(d, default=str))
    tmp.replace(_job_path(jid))
    return d


def _alive(pid):
    """running and not a zombie (a finished child the MCP server has not reaped still answers kill 0)"""
    try:
        os.kill(int(pid), 0)
    except (OSError, TypeError, ValueError):
        return False
    try:
        return Path(f"/proc/{int(pid)}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return True


def active_job():
    """the running job (dict) or None; marks crashed ones"""
    if not JOBS_DIR.exists():
        return None
    for p in sorted(JOBS_DIR.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True)[:10]:
        try:
            d = json.loads(p.read_text())
        except (OSError, ValueError):
            continue
        if d.get("state") in ("starting", "running"):
            if d.get("inline") or _alive(d.get("pid")):
                return d
            _write(d["id"], state="crashed", say=f"The {d.get('tool')} job stopped unexpectedly (process gone). "
                                                 "Check the mount position with where, then run it again.")
    return None


def progress(msg, **kv):
    """called from inside a job process (env CELESTIAL_JOB); no-op elsewhere"""
    jid = os.environ.get("CELESTIAL_JOB")
    if not jid:
        return
    d = _read(jid) or {}
    if d.get("state") in ("stopped", "failed", "done"):     # someone said stop: end this job process now
        os._exit(0)
    pr = d.get("progress", [])
    pr.append({"t": round(time.time() - d.get("started", time.time())), "msg": msg, **kv})
    _write(jid, progress=pr[-40:])


def start(tool, kwargs, script, inline_rig=None):
    """Start a job. inline_rig: run in this process (tests / simulator); otherwise a detached subprocess."""
    act = active_job()
    if act:
        return {"result": "busy", "job": act["id"],
                "say": f"Another job is running ({act.get('tool')}, {round(time.time() - act.get('started', time.time()))} s in). "
                       "Say job status to follow it, or stop to abort it."}
    jid = f"{tool}-{time.strftime('%Y%m%d-%H%M%S')}"
    _write(jid, tool=tool, args=kwargs, state="starting", started=time.time(), progress=[], inline=bool(inline_rig))
    if inline_rig is not None:
        os.environ["CELESTIAL_JOB"] = jid
        try:
            _run(jid, inline_rig)
        finally:
            os.environ.pop("CELESTIAL_JOB", None)
        d = _read(jid)
        return {"result": "finished", "job": jid, "job_result": d.get("result"), "say": d.get("say")}
    log = open(JOBS_DIR / f"{jid}.log", "w")
    env = dict(os.environ, CELESTIAL_JOB=jid)
    p = subprocess.Popen([sys.executable, script, "--job", jid], stdout=log, stderr=subprocess.STDOUT,
                         stdin=subprocess.DEVNULL, env=env, start_new_session=True)
    import threading
    threading.Thread(target=p.wait, daemon=True).start()          # reap it when it ends (no zombies)
    _write(jid, pid=p.pid, state="running")
    time.sleep(1.0)
    if p.poll() is not None and (_read(jid) or {}).get("state") == "running":
        try:
            tail = (JOBS_DIR / f"{jid}.log").read_text()[-400:]
        except OSError:
            tail = ""
        _write(jid, state="failed", error=tail, say=f"The {tool.replace('_', ' ')} job died at start: {tail.strip().splitlines()[-1] if tail.strip() else 'no output'}")
        return {"result": "failed", "job": jid, "error": tail, "say": (_read(jid) or {}).get("say")}
    return {"result": "started", "job": jid,
            "say": f"Started {tool.replace('_', ' ')} in the background (job {jid}). Say job status to follow it, "
                   "or stop to abort it (the controller's A stops mount motion only)."}


def _run(jid, rig):
    d = _read(jid)
    tool, args = d["tool"], d.get("args") or {}
    _write(jid, state="running", pid=os.getpid())

    def _term(*_):
        try:
            rig.stop(kill_job=False)
        finally:
            _write(jid, state="stopped", say=f"{tool.replace('_', ' ')} was stopped; the mount was told to stop.")
            os._exit(0)
    if not d.get("inline"):
        signal.signal(signal.SIGTERM, _term)
    try:
        fn = getattr(rig, "_" + tool + "_now", None) or getattr(rig, tool)
        r = fn(**args)
        from celestial_control import add_say
        r = add_say(tool, r) if isinstance(r, dict) else {"result": str(r)}
        _write(jid, state="done", result=r.get("result"), detail=r, say=r.get("say"), finished=time.time())
    except Exception as e:   # noqa: BLE001
        _write(jid, state="failed", error=f"{type(e).__name__}: {e}",
               say=f"The {tool.replace('_', ' ')} job failed: {type(e).__name__}: {e}", finished=time.time())


def status(jid=""):
    act = active_job()
    if not jid:
        if act:
            jid = act["id"]
        else:
            ps = sorted(JOBS_DIR.glob("*.json"), key=lambda x: x.stat().st_mtime, reverse=True) if JOBS_DIR.exists() else []
            if not ps:
                return {"result": "no jobs", "say": "No background jobs have run yet."}
            jid = ps[0].stem
    d = _read(jid)
    if not d:
        return {"result": "unknown job", "say": f"No job called {jid}."}
    el = round((d.get("finished") or time.time()) - d.get("started", time.time()))
    last = (d.get("progress") or [{}])[-1].get("msg", "")
    st = d.get("state")
    if st in ("starting", "running"):
        say = f"{d.get('tool', '').replace('_', ' ')} is running ({el} s): {last or 'starting'}."
    else:
        say = d.get("say") or f"{d.get('tool')} {st}."
    return {"result": st, "job": jid, "tool": d.get("tool"), "elapsed_s": el, "progress": d.get("progress", [])[-8:],
            "detail": d.get("detail"), "say": say}


def _job_pids():
    """any celestial job processes still alive (belt and braces for stop)"""
    out = []
    for d in Path("/proc").iterdir():
        if d.name.isdigit():
            try:
                cmd = (d / "cmdline").read_bytes().split(b"\0")
                if b"--job" in cmd and any(c.endswith(b"celestial_control.py") for c in cmd):
                    out.append(int(d.name))
            except OSError:
                continue
    return out


def kill_active():
    act = active_job()
    stray = [p for p in _job_pids() if p != os.getpid()]
    for p in stray:
        if not act or p != int(act.get("pid") or 0):
            try:
                os.kill(p, signal.SIGTERM)
            except OSError:
                pass
    if not act or act.get("inline"):
        return f"{len(stray)} stray job process(es)" if stray else None
    try:
        os.kill(int(act["pid"]), signal.SIGTERM)
    except (OSError, TypeError, ValueError):
        pass
    _write(act["id"], state="stopped", say=f"{act.get('tool')} job aborted by stop.")
    return act["id"]


# ------------------------------------------------------------------------------------------- cable wrap
def cable_load():
    try:
        return json.loads(CABLE_FILE.read_text())
    except (OSError, ValueError):
        return {"turned_deg": 0.0, "last_az": None}


def cable_update(az):
    """add the shortest-path azimuth change since the last reading; returns total turned (+ = clockwise)"""
    c = cable_load()
    if az is None:
        return c.get("turned_deg", 0.0)
    if c.get("last_az") is not None:
        c["turned_deg"] = round(c.get("turned_deg", 0.0) + ((az - c["last_az"] + 180) % 360 - 180), 2)
    c["last_az"], c["t"] = az, time.time()
    try:
        CABLE_FILE.parent.mkdir(parents=True, exist_ok=True)
        CABLE_FILE.write_text(json.dumps(c))
    except OSError:
        pass
    return c["turned_deg"]


def cable_reset(az=None):
    c = {"turned_deg": 0.0, "last_az": az, "t": time.time()}
    CABLE_FILE.parent.mkdir(parents=True, exist_ok=True)
    CABLE_FILE.write_text(json.dumps(c))
    return c


def cable_check(cur_az, goal_az):
    """would a shortest-path slew from cur_az to goal_az push the cables past the limit?"""
    turned = cable_load().get("turned_deg", 0.0)
    delta = (goal_az - cur_az + 180) % 360 - 180
    after = turned + delta
    return after, abs(after) > CABLE_LIMIT_DEG


# ---------------------------------------------------------------------------------------- spiral order
def spiral(rings):
    """square spiral of grid offsets (i, j) from (0, 0) out to |i|,|j| <= rings"""
    pts, x, y, dx, dy = [(0, 0)], 0, 0, 1, 0
    leg, n = 1, 0
    while len(pts) < (2 * rings + 1) ** 2:
        for _ in range(2):
            for _ in range(leg):
                x, y = x + dx, y + dy
                if max(abs(x), abs(y)) <= rings:
                    pts.append((x, y))
            dx, dy = -dy, dx
        leg += 1
        n += 1
        if n > 4 * rings + 4:
            break
    return pts
