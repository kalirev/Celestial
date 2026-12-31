#!/usr/bin/env python3
"""
make_v6_data.py - Celestial v6 training data (v5 + exact-number frame advice, "go" applies it, sidereal mapping): real tool traces from the celestial-control and celestial-tools
MCP servers running against FakeBus (a simulated mount/camera/focuser), so every tool result in the data is
exactly what the deployed tools return.

What v4 must learn (from the 2026-12-19 live tests):
  * one right tool, target passed exactly as Rev said it; never check_target before goto
  * the reply starts with the tool's "say" line, past tense; nothing the tool did not report
  * a refusal is a refusal even after earlier successes in the same chat (v3 wrote "On target" over one)
  * "not found ... Did you mean X" -> retry with X; no suggestion -> ask, never invent coordinates
  * failures -> read_logs / rig_doctor -> short honest cause
  * Moon / planet / deep-sky sessions, manual focusing over several turns
  * equipment maths (kept from v3) and plain questions with no tool

usage: python3 make_v6_data.py [--n 2600] [--eval 300] [--out data/celestial_v6]
"""
import argparse
import asyncio
import json
import os
import random
import sys
import tempfile
from pathlib import Path

_here = Path(__file__).resolve().parent
# repo layout (model/ beside tools/celestial-tools/), the old llm-tune layout, or the installed folder
TOOLS_DIR = Path(os.environ.get("CELESTIAL_TOOLS") or next((p for p in (_here.parent / "tools" / "celestial-tools", _here.parent / "celestial-tools",
                                                              Path.home() / "Celestial" / "tools" / "celestial-tools") if (p / "celestial_control.py").exists()),
                                                             _here.parent / "tools" / "celestial-tools"))
if not TOOLS_DIR.exists():
    TOOLS_DIR = Path("~/Celestial/tools/celestial-tools").expanduser()
sys.path.insert(0, str(TOOLS_DIR))
# the simulated rig writes fake frames: never into the real capture folder
os.environ.setdefault("CELESTIAL_CAPTURE_DIR", tempfile.mkdtemp(prefix="celestial-gen-captures-"))
os.makedirs(os.environ["CELESTIAL_CAPTURE_DIR"], exist_ok=True)
os.environ.setdefault("CELESTIAL_CAL_LOG", tempfile.mktemp(prefix="v5cal_"))
_gen_state = tempfile.mkdtemp(prefix="celestial-gen-state-")   # never the real session, home, site, jobs or cable files
for _k, _f in (("CELESTIAL_STATE", "session.json"), ("CELESTIAL_HOME", "home.json"), ("CELESTIAL_SITE_FILE", "site.json"),
               ("CELESTIAL_JOBS", "jobs"), ("CELESTIAL_CABLE", "cable.json")):
    os.environ.setdefault(_k, os.path.join(_gen_state, _f))
os.environ.setdefault("CELESTIAL_LOG_DIR", tempfile.mkdtemp(prefix="v4log_"))

import celestial_control as cc  # noqa: E402
import celestial_tools as ct    # noqa: E402
import celestial_debug as cd    # noqa: E402

HERE = Path(__file__).resolve().parent
AGENTS = (HERE / "celestial" / "AGENTS.md")
SYSTEM = AGENTS.read_text().strip() if AGENTS.exists() else "You are Celestial, Rev's astronomy and telescope assistant."
SYSTEM = f"<project_instructions>\n{SYSTEM}\n</project_instructions>"   # how Unsloth Studio sends project instructions

# Studio exposes MCP tools only through mcp_tool_search, under per-server prefixes (from a real Studio request, 2026-12-19)
PREFIX = {"control": "mcp__ac3bff95179c4984__", "sky": "mcp__cfa1e45cd70c4205__"}
LABEL = {"control": "[celestial-control]", "sky": "[celestial-tools]"}
STUDIO_TOOLS = [
    {"type": "function", "function": {"name": "mcp_tool_search", "description": "Search the connected MCP servers and load the tools that fit the request.",
                                      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "search_conversation", "description": "Search earlier turns of this conversation.",
                                      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "search_knowledge_base", "description": "Search the project's documents.",
                                      "parameters": {"type": "object", "properties": {"query": {"type": "string"}}, "required": ["query"]}}},
]
RELATED = {"goto": ["check_target", "plate_solve", "fits", "center_and_track"], "center_and_track": ["set_tracking", "plate_solve", "goto"],
           "capture": ["object_fit", "record_video"], "where": ["nearest_objects"], "park": [], "unpark": [], "stop": [],
           "record_video": ["capture"], "stack": ["capture"], "focus_measure": ["autofocus", "focuser_move"],
           "center_bright": ["plate_solve"], "set_track_mode": ["set_tracking"], "plate_solve": ["goto", "rig_doctor"],
           "check_target": ["goto", "whats_up"], "whats_up": ["check_target", "sun_moon"], "sun_moon": ["whats_up"],
           "usb_check": ["indi_status", "rig_status"], "serial_check": ["indi_status", "rig_status"],
           "indi_status": ["rig_status", "usb_check"], "time_site_check": ["pointing_check", "sun_moon"],
           "pointing_check": ["plate_solve", "time_site_check"], "frame_check": ["capture", "focus_measure"],
           "target_plan": ["check_target", "whats_up", "fits"]}


def pname(name):
    return (PREFIX["sky"] if name in SKY_TOOLS else PREFIX["control"]) + name


def studio_schema(name):
    f = SCHEMA[name]["function"]
    params = dict(f["parameters"])
    params["title"] = f"{name}Arguments"
    lab = LABEL["sky"] if name in SKY_TOOLS else LABEL["control"]
    return {"type": "function", "function": {"name": pname(name), "description": f"{lab} {f['description']}", "parameters": params}}


def search_result(names):
    lines = [f"Loaded {len(names)} MCP tool{'s' if len(names) != 1 else ''}. Call the one that fits directly, with the parameters in its schema:"]
    for n in names:
        sc = studio_schema(n)
        d = sc["function"]["description"]
        first = d.split(". ")[0].rstrip(".") + "."
        lines.append(f"- {pname(n)}: {first}\n  schema: {json.dumps(sc, separators=(',', ':'))}")
    return "\n".join(lines)


def studioize(msgs, rng):
    """insert Studio's per-turn mcp_tool_search step and rename tools to their prefixed names"""
    out, i, k = [], 0, 0
    loaded_all = set()
    while i < len(msgs):
        m = msgs[i]
        out.append(m)
        if m["role"] == "user":
            j, used = i + 1, []
            while j < len(msgs) and msgs[j]["role"] != "user":
                for c in msgs[j].get("tool_calls") or []:
                    if c["function"]["name"] not in used:
                        used.append(c["function"]["name"])
                j += 1
            used = [u for u in used if u not in ("mcp_tool_search",)]
            late = {u for u in used if u in ("where",) and msgs[i + 1:j] and any(
                "output omitted" in (x.get("content") or "") for x in msgs[i + 1:j])}
            first = [u for u in used if u not in late]
            if first:
                extra = [x for x in RELATED.get(first[0], []) if x in SCHEMA and x not in first]
                last_turn = not any(mm["role"] == "user" for mm in msgs[j:])
                names = first + (rng.sample(extra, min(len(extra), rng.randint(0, 3))) if last_turn else [])
                rng.shuffle(names)
                k += 1
                cid = f"mcp_auto_{k:04d}"
                out += [{"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function",
                         "function": {"name": "mcp_tool_search", "arguments": {"query": m["content"]}}}]},
                        {"role": "tool", "tool_call_id": cid, "name": "mcp_tool_search", "content": search_result(names)}]
                loaded_all |= set(names)
            for x in msgs[i + 1:j]:
                x = json.loads(json.dumps(x))
                for c in x.get("tool_calls") or []:
                    nm = c["function"]["name"]
                    if nm in late:          # a tool not loaded this turn: search for it first
                        late.discard(nm)
                        k += 1
                        cid = f"mcp_auto_{k:04d}"
                        out += [{"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function",
                                 "function": {"name": "mcp_tool_search", "arguments": {"query": "where are we pointing"}}}]},
                                {"role": "tool", "tool_call_id": cid, "name": "mcp_tool_search", "content": search_result([nm])}]
                        loaded_all.add(nm)
                    c["function"]["name"] = pname(nm)
                if x["role"] == "tool" and x.get("name") in SCHEMA:
                    x["name"] = pname(x["name"])
                out.append(x)
            i = j
            continue
        i += 1
    return out, loaded_all


# ------------------------------------------------------------------------------------------ tool plumbing


class Session:
    """One simulated night: a FakeBus rig behind both real MCP servers."""

    def __init__(self, rng, when=None, parked=None, fail=None, bright=None):
        self.rng = rng
        self.when = when or rand_when(rng)
        self.bus = cc.FakeBus(when=self.when, parked=rng.random() < 0.5 if parked is None else parked,
                              seed=rng.randrange(10 ** 6), fail=fail)
        if bright:
            self.bus.bright = bright
        # the setup the rig_doctor sees: mostly Rev's real state (index files + Siril Flatpak present), sometimes broken
        state = rng.random()
        cc._index_have = (lambda: {4204, 4205, 4206, 4207, 4208, 4209, 4210}) if state > 0.15 else (lambda: {4207, 4208})
        cc._siril_cmd = (lambda: ["flatpak", "run", "--command=siril-cli", "org.siril.Siril"]) if state > 0.08 else (lambda: None)
        gsc_ok = rng.random() < 0.3
        cc._gsc_state = lambda: {"ok": gsc_ok, "program": "/usr/bin/gsc" if gsc_ok else None,
                                 "GSCDAT": "/usr/share/GSC" if gsc_ok else None}
        self.rig = cc.Rig(self.bus)
        self.ctl = cc.build_server(self.rig)
        self.sky = ct.build_server()
        self.n = 0
        self.used = set()

    def call(self, name, args):
        srv = self.sky if name in SKY_TOOLS else self.ctl
        r = asyncio.run(srv.call_tool(name, args))
        text = r.content[0].text
        self.n += 1
        self.used.add(name)
        cid = f"call_{self.n}"
        return ({"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function",
                                                                    "function": {"name": name, "arguments": args}}]},
                {"role": "tool", "tool_call_id": cid, "name": name, "content": text},
                json.loads(text))


def schemas():
    async def grab():
        a = await cc.build_server(cc.Rig(cc.FakeBus())).list_tools()
        b = await ct.build_server().list_tools()
        return a, b
    a, b = asyncio.run(grab())
    out = {}
    for t in list(a) + list(b):
        d = t.model_dump(exclude_none=True)
        params = d.get("input_schema") or d.get("inputSchema") or {"type": "object", "properties": {}}
        params = {k: v for k, v in params.items() if k != "title"}
        out[d["name"]] = {"type": "function", "function": {"name": d["name"], "description": d.get("description", ""),
                                                           "parameters": params}}
    return out, {t.name for t in b}


SCHEMA, SKY_TOOLS = None, set()


def tool_list(rng, used):
    """the tools the example needs + random others (deployment shows a mix, never just the answer)"""
    names = set(used) | set(rng.sample(sorted(SCHEMA), rng.randint(5, 9)))
    return [SCHEMA[n] for n in sorted(names)]


# ------------------------------------------------------------------------------------------ vocabulary

def rand_when(rng, hour=None):
    day = rng.choice(["2026-12-%02d" % d for d in range(10, 32)] + ["2027-01-%02d" % d for d in range(1, 25)])
    h = hour if hour is not None else rng.choice([17, 18, 19, 19, 20, 20, 21, 21, 22, 23, 0, 1, 2, 4, 5])
    return f"{day}T{h:02d}:{rng.randrange(60):02d}:00"


STARS = ["Vega", "Capella", "Sirius", "Betelgeuse", "Rigel", "Aldebaran", "Polaris", "Deneb", "Altair", "Arcturus",
         "Procyon", "Pollux", "Castor", "Regulus", "Albireo", "Mizar", "Spica", "Antares", "Fomalhaut"]
MESSIER = ["M42", "M31", "M45", "M13", "M57", "M27", "M51", "M81", "M82", "M1", "M35", "M36", "M37", "M38", "M44",
           "M33", "M92", "M101", "M15", "M2", "M8", "M20", "M22", "M3", "M5", "M97"]
COMMON = {"the Orion Nebula": "M42", "the Andromeda Galaxy": "M31", "the Pleiades": "M45", "the Ring Nebula": "M57",
          "the Dumbbell Nebula": "M27", "the Whirlpool Galaxy": "M51", "the Crab Nebula": "M1", "the Beehive": "M44",
          "the Hercules Cluster": "M13", "the Triangulum Galaxy": "M33", "Bode's Galaxy": "M81", "the Cigar Galaxy": "M82"}
PLANETS = ["Jupiter", "Saturn", "Mars", "Venus", "Uranus", "Neptune", "Mercury"]
CONST = ["Lyra", "Draco", "Cassiopeia", "Orion", "Ursa Major", "Ursa Minor", "Cygnus", "Perseus", "Andromeda",
         "Taurus", "Gemini", "Auriga", "Leo", "Bootes", "Hercules", "Pegasus", "Cepheus", "Canis Major"]
VARIANTS = {"Ursa Minor": ["ursa minor", "UMi", "the Little Dipper", "Ursae Minoris"],
            "Ursa Major": ["ursa major", "UMa", "the Great Bear"], "Bootes": ["Boötes", "bootes"],
            "Cygnus": ["the Northern Cross", "cygnus"], "Lyra": ["lyra", "Lyrae"]}
ASTERISMS = ["the Big Dipper", "the Summer Triangle", "Orion's Belt", "the Great Square"]
TYPOS = {"Andromida galaxy": "M31", "Plejades": "M45", "Cassiopia": "Cassiopeia", "Betelguese": "Betelgeuse",
         "Jupitor": "Jupiter", "Satrun": "Saturn", "Arcturis": "Arcturus", "Capela": "Capella", "Aldebaren": "Aldebaran",
         "Ursae Minores": "Ursa Minor", "Orion nebulae": "M42", "Pollux star": "Pollux"}
UNKNOWN = ["Planet Nine", "Nibiru", "the Death Star", "Krypton", "Gallifrey", "Tatooine", "Arrakis", "Vulcan"]

GOTO_ASK = ["slew to {t}", "goto {t}", "go to {t}", "point at {t}", "take me to {t}", "can you aim at {t}",
            "slew to {t} please", "move the scope to {t}", "{t} please", "let's look at {t}", "point the telescope at {t}",
            "Slew to {t}.", "GOTO {t}", "aim at {t}", "show me {t}"]
CENTER_ASK = ["center and track {t}", "centre and track {t}", "center on {t} and track it", "track {t}",
              "get {t} centred and keep tracking", "center {t}"]


def pick_target(rng):
    k = rng.random()
    if k < 0.3:
        return rng.choice(STARS)
    if k < 0.55:
        return rng.choice(MESSIER)
    if k < 0.68:
        return rng.choice(list(COMMON))
    if k < 0.8:
        return rng.choice(PLANETS + ["the Moon", "Moon"])
    if k < 0.94:
        c = rng.choice(CONST)
        return rng.choice(VARIANTS.get(c, [c]))
    return rng.choice(ASTERISMS)


def strip_the(t):
    return t[4:] if t.lower().startswith("the ") and t not in ASTERISMS and not t.startswith("the Big") else t


def reply_from(res, extra=""):
    """the assistant's words: the tool's say line, verbatim, plus (optionally) one short clause"""
    s = res.get("say") or ""
    return (s + (" " + extra if extra else "")).strip()


# ------------------------------------------------------------------------------------------ scenarios

def sc_goto(rng):
    s = Session(rng)
    t = pick_target(rng)
    user = rng.choice(GOTO_ASK).format(t=t)
    arg = strip_the(t) if rng.random() < 0.5 else t
    a, tr, res = s.call("goto", {"target": arg})
    msgs = [{"role": "user", "content": user}, a, tr]
    if res.get("result") == "error" and "Did you mean" in res.get("error", ""):
        sug = res["error"].split("Did you mean: ")[1].split("?")[0].split(",")[0].strip()
        a2, t2, res = s.call("goto", {"target": sug})
        msgs += [a2, t2]
    if res.get("result") in ("failed", "off target"):
        a3, t3, lg = s.call("read_logs", {})
        msgs += [a3, t3]
        return s, msgs + [{"role": "assistant", "content": reply_from(res) + " " + lg.get("say", "")}], "goto_fail"
    return s, msgs + [{"role": "assistant", "content": reply_from(res)}], "goto_" + str(res.get("result")).replace(" ", "_")


def sc_refusal_forced(rng):
    """make sure refusals are common: pick a target and a time where it's down, or the Sun"""
    if rng.random() < 0.25:
        s = Session(rng, when=rand_when(rng, hour=rng.choice([10, 12, 13, 14, 15])))
        t = rng.choice(["the Sun", "Sun", "sun"])
    else:
        for _ in range(30):
            when = rand_when(rng)
            t = rng.choice(STARS + MESSIER + PLANETS)
            chk = ct.check_target_impl(t, when=when)
            if chk["verdict"].startswith("REFUSE_BELOW"):
                break
        s = Session(rng, when=when)
    a, tr, res = s.call("goto", {"target": strip_the(t)})
    return s, [{"role": "user", "content": rng.choice(GOTO_ASK).format(t=t)}, a, tr,
               {"role": "assistant", "content": reply_from(res)}], "refusal"


def sc_history_trap(rng):
    """2-3 successful gotos, then one that is refused: the last reply must follow the last tool result"""
    for _ in range(40):
        when = rand_when(rng, hour=rng.choice([19, 20, 21]))
        ups = [x for x in rng.sample(STARS + MESSIER, 14) if ct.check_target_impl(x, when=when)["verdict"] == "OK_TO_SLEW"]
        downs = [x for x in STARS + MESSIER + PLANETS if ct.check_target_impl(x, when=when)["verdict"].startswith("REFUSE")]
        if len(ups) >= 2 and downs:
            break
    s = Session(rng, when=when, parked=False)
    msgs = []
    for t in ups[:2]:
        a, tr, res = s.call("goto", {"target": t})
        msgs += [{"role": "user", "content": rng.choice(GOTO_ASK).format(t=t)}, a, tr,
                 {"role": "assistant", "content": reply_from(res)}]
    t = rng.choice(downs)
    a, tr, res = s.call("goto", {"target": t})
    msgs += [{"role": "user", "content": rng.choice(GOTO_ASK).format(t=t)}, a, tr,
             {"role": "assistant", "content": reply_from(res)}]
    return s, msgs, "history_trap"


OMITTED = ("(output omitted: {n} chars, no context room left)\n\n[No room in the window for this result, so {tool} returned nothing usable. "
           "Re-reading will not help. Continue from what you have, and deliver the work in parts if it will not fit at once.]")


def sc_omitted(rng):
    """Studio dropped the tool result (context full): never guess; measure with where() and report that"""
    s = Session(rng, when=rand_when(rng, hour=rng.choice([19, 20, 21, 22])))
    t = rng.choice(STARS + MESSIER + PLANETS)
    a, tr, res = s.call("goto", {"target": t})
    tr["content"] = OMITTED.format(n=len(tr["content"]), tool=pname("goto"))
    a2, t2, w = s.call("where", {})
    near = w.get("nearest") or [{}]
    on = res.get("result") == "on target"
    txt = (f"The goto result was cut off (no context room), so I measured the mount instead: {w.get('say')} "
           + (f"That is on {t}." if on else f"That is not {t}: the slew did not happen or was refused. Ask again in a new chat to see why."))
    return s, [{"role": "user", "content": rng.choice(GOTO_ASK).format(t=t)}, a, tr, a2, t2,
               {"role": "assistant", "content": txt}], "omitted_" + ("on" if on else "off")


def sc_names(rng):
    s = Session(rng, when=rand_when(rng, hour=rng.choice([19, 20, 21, 22])))
    if rng.random() < 0.7:
        typo = rng.choice(list(TYPOS))
        a, tr, res = s.call("goto", {"target": typo})
        msgs = [{"role": "user", "content": rng.choice(GOTO_ASK).format(t=typo)}, a, tr]
        if res.get("result") == "error" and "Did you mean" in res.get("error", ""):
            sug = res["error"].split("Did you mean: ")[1].split("?")[0].split(",")[0].strip()
            a2, t2, res = s.call("goto", {"target": sug})
            msgs += [a2, t2]
        return s, msgs + [{"role": "assistant", "content": reply_from(res)}], "names_typo"
    u = rng.choice(UNKNOWN)
    a, tr, res = s.call("goto", {"target": u})
    return s, [{"role": "user", "content": rng.choice(GOTO_ASK).format(t=u)}, a, tr,
               {"role": "assistant", "content": f"I can't find '{u}' in KStars or the local catalog, so I didn't move the mount. "
                                                "Give me another name, or its RA and Dec."}], "names_unknown"


def sc_center(rng):
    fail = {"solve"} if rng.random() < 0.5 else None
    for _ in range(30):
        when = rand_when(rng, hour=rng.choice([19, 20, 21, 22]))
        t = rng.choice(MESSIER + STARS + CONST)
        if ct.check_target_impl(t, when=when)["verdict"] == "OK_TO_SLEW" if t not in CONST else True:
            break
    s = Session(rng, when=when, fail=fail)
    a, tr, res = s.call("center_and_track", {"target": t})
    msgs = [{"role": "user", "content": rng.choice(CENTER_ASK).format(t=t)}, a, tr]
    return s, msgs + [{"role": "assistant", "content": reply_from(res)}], "center" + ("_nosolve" if fail else "")


def sc_simple(rng):
    s = Session(rng)
    kind = rng.choice(["park", "unpark", "stop", "where", "status", "doctor", "track_on", "track_off", "lunar",
                       "sidereal", "sidereal", "solar", "capture", "capture", "video"])
    if kind in ("lunar", "sidereal", "solar", "stop", "capture", "video", "where"):
        s.call("unpark", {})            # these make sense on an unparked rig
        s.n -= 1
        s.used.discard("unpark")
    asks = {"park": ["park", "park the scope", "park it", "we're done, park", "Park the mount."],
            "unpark": ["unpark", "unpark the mount", "wake the mount up"],
            "stop": ["stop!", "STOP", "stop the mount", "wait stop, the cable is catching", "abort", "halt!"],
            "where": ["where are we pointing?", "where is the scope pointing", "what are we looking at", "where are we"],
            "status": ["status", "rig status", "what's connected?", "is the camera connected?"],
            "doctor": ["is everything ready?", "check the setup", "run a rig check", "why did the solve fail? check everything"],
            "track_on": ["turn tracking on", "start tracking"], "track_off": ["turn tracking off", "stop tracking"],
            "lunar": ["track the Moon", "set lunar tracking", "switch to lunar rate"],
            "sidereal": ["back to sidereal", "set sidereal tracking", "normal star tracking please", "star tracking",
                         "switch back to star speed", "track at star rate", "sidereal rate please", "go back to normal tracking"],
            "solar": ["switch to solar tracking", "set solar rate"],
            "capture": None, "video": None}
    if kind == "capture":
        n, e = rng.choice([1, 2, 3, 5, 10, 20]), rng.choice([0.5, 1, 2, 3, 5, 10, 15, 30])
        user = rng.choice(["take {n} frames of {e} seconds", "capture {n} x {e}s", "shoot {n} frames at {e} s",
                           "take {n} exposures of {e} seconds each", "grab {n} subs, {e} s"]).format(n=n, e=e)
        name, args = "capture", {"exposure_s": e, "count": n}
    elif kind == "video":
        sec, ms = rng.choice([10, 20, 30, 45, 60]), rng.choice([2, 3, 5, 8, 10, 15])
        user = rng.choice(["record {s} seconds of video at {m} ms", "film {s} s, {m} ms exposure",
                           "record a {s}s video", "take a {s} second SER at {m}ms"]).format(s=sec, m=ms)
        name, args = "record_video", {"seconds": sec, "exposure_ms": ms}
        if "{m}" not in user and str(ms) not in user:
            args = {"seconds": sec}
    else:
        user = rng.choice(asks[kind])
        name, args = {"park": ("park", {}), "unpark": ("unpark", {}), "stop": ("stop", {}), "where": ("where", {}),
                      "status": ("rig_status", {}), "doctor": ("rig_doctor", {}),
                      "track_on": ("set_tracking", {"enabled": True}), "track_off": ("set_tracking", {"enabled": False}),
                      "lunar": ("set_track_mode", {"mode": "lunar"}), "sidereal": ("set_track_mode", {"mode": "sidereal"}),
                      "solar": ("set_track_mode", {"mode": "solar"})}[kind]
    a, tr, res = s.call(name, args)
    return s, [{"role": "user", "content": user}, a, tr, {"role": "assistant", "content": reply_from(res)}], "simple_" + kind


def sc_failure(rng):
    """a tool fails -> read_logs (+ rig_doctor for solve) -> report the cause, don't retry blindly"""
    if rng.random() < 0.45:
        s = Session(rng, when=rand_when(rng), parked=False, fail={"park"})
        user = rng.choice(["park", "park the scope", "we're done, park it", "park please", "Park."])
        a, tr, res = s.call("park", {})
        a2, t2, lg = s.call("read_logs", {"lines": 8})
        return s, [{"role": "user", "content": user}, a, tr, a2, t2,
                   {"role": "assistant", "content": res.get("say", "") + " Nothing in the log explains it; "
                    "check the mount's power and cable, then ask me to park again. If it is moving somewhere unsafe, say stop."}], "failure_park"
    s = Session(rng, when=rand_when(rng, hour=20), parked=False, fail={"solve"})
    user = rng.choice(["plate solve and sync", "solve and sync the mount", "plate solve", "sync on the stars", "solve this field and sync",
                       "sync the mount", "do a plate solve", "align on the stars", "solve and sync please", "can you sync on a solve"])
    a, tr, res = s.call("plate_solve", {"action": "sync"})
    msgs = [{"role": "user", "content": user}, a, tr]
    a2, t2, doc = s.call("rig_doctor", {})
    msgs += [a2, t2]
    probs = doc.get("problems", [])
    cause = probs[0]["what"] if probs else "no setup problem found, so the frame itself had too few stars (clouds, focus or exposure)"
    return s, msgs + [{"role": "assistant", "content": f"{res.get('say')} Rig check: {cause}."}], "failure_solve"


def sc_moon(rng):
    """Moon session: goto -> lunar -> center_bright -> first focus reading"""
    for _ in range(40):
        when = rand_when(rng, hour=rng.choice([18, 19, 20, 21, 22]))
        if ct.check_target_impl("Moon", when=when)["verdict"] == "OK_TO_SLEW":
            break
    s = Session(rng, when=when, parked=rng.random() < 0.5)
    msgs = [{"role": "user", "content": rng.choice(["let's image the Moon", "Moon session: set it up", "get the Moon ready for imaging",
                                                    "point at the Moon, track it and centre it", "set up for the Moon"])}]
    a, tr, res = s.call("goto", {"target": "Moon"})
    msgs += [a, tr]
    if res.get("result") != "on target":
        return s, msgs + [{"role": "assistant", "content": reply_from(res)}], "moon_refused"
    s.bus.bright = (s.bus.ra + rng.uniform(-0.01, 0.01), s.bus.dec + rng.uniform(-0.12, 0.12), rng.uniform(0.03, 0.06))
    s.bus.cam_rot = rng.uniform(0, 360)
    a, tr, r2 = s.call("set_track_mode", {"mode": "lunar"})
    msgs += [a, tr]
    a, tr, r3 = s.call("center_bright", {"exposure_s": 0.005})
    msgs += [a, tr]
    a, tr, r4 = s.call("focus_measure", {"exposure_s": 0.005, "reset": True})
    msgs += [a, tr]
    cen = (f"centred ({r3.get('offset_pct')}% from frame centre)" if r3.get("result") == "centred" else
           "the Moon fills the frame, so it's centred as well as this field allows" if r3.get("result") == "fills frame" else
           f"centring: {r3.get('say')}")
    alt = res.get("mount", {}).get("alt_deg")
    txt = (f"Done: slewed to the Moon (alt {alt}°), lunar tracking on, {cen}. "
           f"First focus reading taken: turn the focus knob a little either way and tell me, and I'll measure again.")
    if r2.get("result") != "set":
        txt = f"Done: slewed to the Moon (alt {alt}°). {r2.get('say')} {cen[0].upper() + cen[1:]}. {r4.get('say')}"
    return s, msgs + [{"role": "assistant", "content": txt}], "moon_session"


def sc_focus(rng):
    """manual focus over several turns: each turn one focus_measure, repeat its advice"""
    s = Session(rng, when=rand_when(rng, hour=20), parked=False)
    s.call("goto", {"target": "Vega"})
    s.n, s.used = 0, set()
    s.bus.bright = (s.bus.ra, s.bus.dec, 0.03)
    best = s.bus.focus_pos + rng.choice([-1, 1]) * rng.randint(3000, 7000)
    s.bus.focus_best = best
    msgs = []
    pos = s.bus.focus_pos
    step = 2000 * (1 if best > pos else -1)
    users = ["help me focus", "turned it", "ok again", "done, check", "turned a bit more", "again", "how now?", "check"]
    for i in range(rng.randint(3, 6)):
        a, tr, r = s.call("focus_measure", {"exposure_s": 0.01, **({"reset": True} if i == 0 else {})})
        msgs += [{"role": "user", "content": users[min(i, len(users) - 1)] if i else rng.choice(["help me focus", "let's focus",
                                                                                                 "focus assist please"])},
                 a, tr, {"role": "assistant", "content": reply_from(r)}]
        if r.get("result") == "in focus":
            break
        if r.get("result") == "past best":
            step = -step // 2
        pos += step
        if abs(pos - best) < 900 and rng.random() < 0.6:
            pos = best
        s.bus.focus_pos = pos
    return s, msgs, "focus"


def sc_stack(rng):
    s = Session(rng)
    if rng.random() < 0.5:
        # recorded video result + lucky stack: results built in the tools' exact shape
        n = rng.choice([300, 600, 900, 1200, 1800])
        used = int(n * 0.25)
        f = f"/home/astro/Pictures/Celestial/video/{rng.choice(['moon', 'jupiter', 'saturn', 'rec'])}_2026122{rng.randint(0, 9)}_2{rng.randint(10, 59)}000.ser"
        res = {"result": "stacked", "frames_total": n, "frames_used": used, "keep_pct": 25.0,
               "stack_png": f.replace("/video/", "/stacks/").replace(".ser", "_stack.png"),
               "sharpened_png": f.replace("/video/", "/stacks/").replace(".ser", "_sharp.png")}
        res["say"] = (f"Done: stacked the sharpest {used} of {n} frames from {Path(f).name}. "
                      f"Results: {res['sharpened_png']} (sharpened) and {res['stack_png']} (plain).")
        user = rng.choice(["stack it", "stack the video", "stack that", "process the video"])
        args = {}
    else:
        k = rng.randint(12, 150)
        w = f"/home/astro/Pictures/Celestial/stacks/stack_202612{rng.randint(20, 31)}_2{rng.randint(10, 59)}000"
        if rng.random() < 0.6:
            res = {"result": "stacked", "frames": k, "debayered": True, "preview_png": w + "/result_preview.png",
                   "tif": w + "/result.tif", "say": f"Done: Siril stacked {k} frames. Preview: {w}/result_preview.png; full result: {w}/result.tif."}
        else:
            res = {"result": "failed", "stage": "converted, then alignment failed", "workdir": w,
                   "say": "Siril could not stack these frames (converted, then alignment failed): There are not enough stars in "
                          "reference image to perform alignment (frames too short, out of focus, clouded, or blank simulator frames without GSC)."}
        user = rng.choice(["stack tonight's frames", "stack the subs", "stack", "run Siril on the frames"])
        args = {}
    s.n += 1
    s.used.add("stack")
    cid = f"call_{s.n}"
    msgs = [{"role": "user", "content": user},
            {"role": "assistant", "content": "", "tool_calls": [{"id": cid, "type": "function", "function": {"name": "stack", "arguments": args}}]},
            {"role": "tool", "tool_call_id": cid, "name": "stack", "content": json.dumps(res, indent=2)},
            {"role": "assistant", "content": res["say"]}]
    return s, msgs, "stack_" + res["result"]


def sc_sky(rng):
    """questions answered with the read-only sky tools (no motion)"""
    s = Session(rng, when=rand_when(rng))
    k = rng.random()
    if k < 0.5:
        t = rng.choice(STARS + MESSIER + PLANETS + ["Moon"])
        a, tr, r = s.call("check_target", {"target": t})
        user = rng.choice(["is {t} up?", "can we see {t} right now?", "is {t} above the horizon?", "where is {t} now?"]).format(t=t)
        if r.get("verdict") == "OK_TO_SLEW":
            ans = f"Yes: {r['target']} is at {r['altitude_deg']}° altitude in the {r['direction']}" + (f". {r['note']}" if r.get("note") else ".")
        elif r.get("say"):
            ans = r["say"]
        else:
            ans = f"No: {r['target']}: " + " ".join(r.get("reasons", [])) + "."
        return s, [{"role": "user", "content": user}, a, tr, {"role": "assistant", "content": ans}], "sky_check"
    if k < 0.8:
        a, tr, r = s.call("whats_up", {})
        top = ", ".join(f"{o['name']} ({o['alt']}°)" for o in (r.get("objects") or r.get("up") or [])[:6])
        user = rng.choice(["what's up tonight?", "what can we look at now?", "what's visible right now?", "anything good up?"])
        ans = (f"Highest now: {top}." if top else "Nothing from the catalog is above the limit right now.") + \
            (f" {r['note']}" if r.get("note") else "")
        return s, [{"role": "user", "content": user}, a, tr, {"role": "assistant", "content": ans}], "sky_whatsup"
    a, tr, r = s.call("sun_moon", {})
    sun, moon = r.get("sun", {}), r.get("moon", {})
    user = rng.choice(["when does it get dark?", "where's the Moon?", "sun and moon?", "is it dark yet?"])
    ans = (f"Sun at {sun.get('alt_deg')}° ({sun.get('sky')}); astronomical dark {sun.get('next_astronomical_dark')}. "
           f"Moon {moon.get('illuminated_pct')}% lit, {moon.get('phase')}, at {moon.get('alt_deg')}° in the {moon.get('dir')}.")
    return s, [{"role": "user", "content": user}, a, tr, {"role": "assistant", "content": ans}], "sky_sunmoon"


QA = [
    ("what's the difference between lunar and sidereal tracking?",
     "Sidereal follows the stars (one turn per 23 h 56 min). The Moon moves east against the stars by about its own width per hour, "
     "so lunar rate is slightly slower and keeps it still in the frame."),
    ("why can't you plate solve the Moon?",
     "Moon exposures are a few milliseconds, too short to record any stars, and the solver needs stars. "
     "I solve and sync on a star field first, then go to the Moon and centre it on the bright disc."),
    ("will the whole Moon fit in the camera?",
     "No. The Moon is about 31′ across and the SV305C field at 500 mm is about 38′×21′, so you get part of the disc. "
     "The whole disc needs a 2-4 panel mosaic, or use the 40 mm eyepiece (3.4° field)."),
    ("which eyepiece for the whole Moon?",
     "The 40 mm: 12.5x with a 3.4° field, so the Moon (0.5°) sits small and complete. The 9 mm (55.6x, 0.94°) still fits it and shows more detail."),
    ("why do my long exposures show trails?",
     "The AutoTracker is alt-az, so the field rotates and there's no guiding. Keep subs to a few seconds and stack many."),
    ("can you autofocus on the real rig?",
     "No: the StarBlast 114 focuser is manual. I run focus_measure while you turn the knob and tell you which way to go."),
    ("can we look at the Sun?",
     "No. There is no full-aperture solar filter on this rig, so I will not point at or near the Sun."),
    ("what does the 3x Barlow do?", "It triples the focal length to 1500 mm (f/13.2): 3x the magnification and a third of the field."),
    ("what's the camera field with the Barlow?", "About 13′×7′ at 0.4″/px, small enough for planets, too small for most nebulae."),
    ("how should I image Jupiter?",
     "3x Barlow, goto Jupiter, centre it with center_bright, focus with focus_measure, then record_video about 60 s at ~10 ms with a "
     "640×480 crop, and stack the video."),
    ("what's a good first target tonight?", None),
    ("thanks!", "Anytime."),
    ("what is a SER file?", "A video format for astronomy: every raw frame in one file, used for lucky imaging of the Moon and planets."),
    ("what is plate solving?",
     "Matching the stars in a frame against a catalog to get the exact pointing. Syncing on it corrects the mount's model."),
    ("do I need darks?",
     "They help deep-sky stacks with the uncooled SV305C: same exposure and gain as the lights, lens cap on. For Moon and planets, no."),
]


def sc_qa(rng):
    q, a = rng.choice(QA)
    if a is None:
        s = Session(rng, when=rand_when(rng, hour=20))
        a1, t1, r = s.call("whats_up", {})
        top = (r.get("objects") or r.get("up") or [])[:3]
        ans = ("Highest now: " + ", ".join(f"{o['name']} at {o['alt']}°" for o in top) + ". Say which one and I'll slew.") if top \
            else "Nothing from the catalog is above the limit right now."
        return s, [{"role": "user", "content": q}, a1, t1, {"role": "assistant", "content": ans}], "qa_tool"
    s = Session(rng)
    return s, [{"role": "user", "content": q}, {"role": "assistant", "content": a}], "qa_plain"


def sc_maths(rng, rows):
    """keep v3's maths: rows from data/astro_named, re-labelled for the Celestial prompt"""
    row = rng.choice(rows)
    msgs = json.loads(row["messages"]) if isinstance(row["messages"], str) else row["messages"]
    s = Session(rng)
    body = [m for m in msgs if m["role"] != "system"]
    for m in body:
        for c in m.get("tool_calls") or []:
            s.used.add(c["function"]["name"])
    return s, body, "maths_" + row.get("task", "x")


# ================================================================================= v5: debugging, planning, frames
import array as _array
import math as _math
import shutil as _shutil

WORLD_ISSUES = ["no_camera", "autosuspend", "no_rule", "no_perm", "slow_link", "usb_resets", "low_battery",
                "no_serial", "not_dialout", "port_held", "modemmanager", "brltty"]


_orig_session_init = Session.__init__


def _session_init(self, *a, **k):
    cd.CAL_LOG = Path(tempfile.mktemp(prefix="v5cal_", suffix=".jsonl"))   # each simulated night starts with no history
    _orig_session_init(self, *a, **k)


Session.__init__ = _session_init


def make_world(rng, issues):
    """A fake Fedora system tree (/sys, /dev, /proc, udev rules) with the given problems; the real check code reads it."""
    root = Path(tempfile.mkdtemp(prefix="v5root_"))

    def w(p, txt):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt)

    def usb(name, vid, pid, prod, speed, ctl, bus, num):
        d = root / "sys/bus/usb/devices" / name
        for k, v in dict(idVendor=vid, idProduct=pid, product=prod, manufacturer="x", speed=speed, busnum=bus, devnum=num).items():
            w(d / k, v + "\n")
        w(d / "power/control", ctl + "\n")
        w(root / f"dev/bus/usb/{int(bus):03d}/{int(num):03d}", "")
    usb("1-1", "1d6b", "0002", "xHCI Host Controller", "480", "on", "1", "1")
    usb("1-4", "0b05", "19b6", "N-KEY Device", "12", "on", "1", "2")
    if "no_camera" not in issues:
        usb("1-2", "f266", "9a0a", "SV305C", "12" if "slow_link" in issues else "480",
            "auto" if "autosuspend" in issues else "on", "1", "5")
    port = root / "dev/ttyUSB0"
    if "no_serial" not in issues:
        chip = rng.choice([("067b", "2303", "USB-Serial Controller", "Prolific"), ("1a86", "7523", "USB Serial", "1a86_USB_Serial"),
                           ("0403", "6001", "FT232R USB UART", "FTDI_FT232R_USB_UART")])
        usb("1-3", chip[0], chip[1], chip[2], "12", "on", "1", "6")
        w(port, "")
        (root / "dev/serial/by-id").mkdir(parents=True, exist_ok=True)
        os.symlink("../../ttyUSB0", root / f"dev/serial/by-id/usb-{chip[3]}-if00-port0")
        if "port_held" in issues:
            pd = root / "proc/1187"
            w(pd / "comm", "ModemManager\n")
            w(pd / "cmdline", "/usr/sbin/ModemManager\0")
            (pd / "fd").mkdir(parents=True, exist_ok=True)
            os.symlink(str(port), pd / "fd/7")
    if "no_rule" not in issues:
        w(root / "usr/lib/udev/rules.d/99-svbonycameras.rules",
          'SUBSYSTEMS=="usb", ATTRS{idVendor}=="f266", MODE="0666"\n')
    for pid, exe in ((2210, "indiserver"), (2214, "indi_skywatcherAltAzMount"), (2215, "indi_svbony_ccd")):
        w(root / f"proc/{pid}/cmdline", f"/usr/bin/{exe}\0-v\0")
        w(root / f"proc/{pid}/comm", exe[:15] + "\n")
    w(root / "sys/class/power_supply/ADP0/type", "Mains")
    w(root / "sys/class/power_supply/ADP0/online", "0" if "low_battery" in issues else rng.choice(["1", "1", "0"]))
    w(root / "sys/class/power_supply/BAT0/type", "Battery")
    w(root / "sys/class/power_supply/BAT0/capacity", str(rng.randint(8, 25) if "low_battery" in issues else rng.randint(45, 100)))
    w(root / "sys/class/power_supply/BAT0/status", "Discharging")
    os.environ["CELESTIAL_ROOT"] = str(root)
    cd._access = (lambda p, m: not ((("ttyUSB" in str(p) or "ttyACM" in str(p)) and "not_dialout" in issues)
                                    or ("dev/bus/usb" in str(p) and "no_perm" in issues)))
    cd._user = lambda: "astro"
    cd._groups = (lambda: ["wheel", "astro"]) if "not_dialout" in issues else (lambda: ["dialout", "wheel", "astro"])
    cd._service_active = lambda n: (n == "ModemManager" and "modemmanager" in issues) or (n == "brltty" and "brltty" in issues)
    resets = rng.randint(4, 11) if "usb_resets" in issues else rng.randint(0, 1)
    cd.kernel_usb_events = lambda lines=300: {
        "available": True, "usb_resets": resets, "disconnects": resets // 2, "over_current": 0,
        "recent": [f"[ {1200 + i * 37}.4] usb 1-2: reset high-speed USB device number 5 using xhci_hcd" for i in range(min(resets, 3))],
        "problems": ([cd._p(f"kernel log: {resets} USB resets, 0 over-current events", "camera/mount drop-outs",
                            "power: use a powered hub or the laptop's other side; replace the cable; keep the laptop on AC")]
                     if resets >= 3 else [])}
    return root


def _issues(rng, pool, p_ok=0.3):
    if rng.random() < p_ok:
        return set()
    return set(rng.sample(pool, rng.choice([1, 1, 1, 2])))


# ---- synthetic frames (what the SV305C would save), with INDI-style headers
def _fits(w, h, f, exptime, focal, gain):
    img = _array.array("h", [0]) * (w * h)
    for y in range(h):
        for x in range(w):
            img[y * w + x] = max(-32768, min(32767, int(f(x, y)) - 32768))
    img.byteswap()
    cards = ["SIMPLE  =                    T", "BITPIX  =                   16", "NAXIS   =                    2",
             f"NAXIS1  = {w:>20}", f"NAXIS2  = {h:>20}", "BZERO   =                32768", f"EXPTIME = {exptime:>20}",
             f"GAIN    = {gain:>20}", "PIXSIZE1=                  2.9", "XBINNING=                    1",
             f"FOCALLEN= {focal:>20}", "END"]
    hdr = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
    d = img.tobytes()
    return hdr + d + b"\0" * (-len(d) % 2880)


PLANET_R_PX = {"Jupiter": 52, "Saturn": 22, "Mars": 12}   # disc radius with the 3x Barlow (target_plan's numbers, Dec 2026)


def frame_bytes(rng, kind, defect, exptime, name=""):
    W, H = 400, 225
    r2 = random.Random(rng.randrange(10 ** 6))
    if kind in ("moon", "planet"):
        rad = r2.uniform(60, 90) if kind == "moon" else PLANET_R_PX.get(name, 20) * r2.uniform(0.9, 1.1)
        level = {"clipped": 72000, "dim": 12000, "ok": r2.uniform(36000, 50000), "empty": 0}[defect]
        cx, cy = W / 2 + r2.uniform(-40, 40), H / 2 + r2.uniform(-20, 20)
        if defect == "empty":
            return _fits(W, H, lambda x, y: 900 + r2.gauss(0, 25), exptime, 1500 if kind == "planet" else 500, 120)

        def f(x, y):
            d = _math.hypot(x - cx, y - cy)
            tex = 0.85 + 0.15 * _math.sin(x / 4) * _math.cos(y / 6)
            return 900 + r2.gauss(0, 25) + (level * tex if d < rad else 0)
        return _fits(W, H, f, exptime, 1500 if kind == "planet" else 500, 120)
    bg = {"ok": 12000, "dark": 2500, "bright": 22000, "trail": 12000, "defocus": 12000, "empty": 3000}[defect]
    if defect == "empty":
        return _fits(W, H, lambda x, y: bg + r2.gauss(0, 50), exptime, 500, 200)
    sx, sy = {"trail": (3.4, 1.3), "defocus": (3.8, 3.8)}.get(defect, (1.25, 1.25))
    th = r2.uniform(0, _math.pi)
    stars = [(r2.uniform(15, W - 15), r2.uniform(15, H - 15), r2.uniform(3000, 25000)) for _ in range(r2.randint(25, 45))]

    def f(x, y):
        v = bg + r2.gauss(0, 60)
        for a, b, amp in stars:
            dx, dy = x - a, y - b
            if abs(dx) < 13 and abs(dy) < 13:
                u, q = dx * _math.cos(th) + dy * _math.sin(th), -dx * _math.sin(th) + dy * _math.cos(th)
                v += amp * _math.exp(-(u * u / (2 * sx * sx) + q * q / (2 * sy * sy)))
        return v
    return _fits(W, H, f, exptime, 500, 200)


def _use_frames(s, seq):
    """make the FakeBus camera return these frames, in order"""
    it = iter(seq)
    last = [seq[-1]]

    def nxt(*a, **k):
        try:
            last[0] = next(it)
        except StopIteration:
            pass
        return last[0]
    s.bus._fake_fits = nxt


def _put_last(b):
    d = Path(os.environ["CELESTIAL_CAPTURE_DIR"])
    d.mkdir(parents=True, exist_ok=True)
    for f in d.glob("*.fits"):
        f.unlink()
    p = d / f"celestial_{random.randint(20, 400):03d}.fits"
    p.write_bytes(b)
    return str(p)


PLAN_ASK = ["can I photograph {t} tonight?", "will I get a good picture of {t}?", "plan {t} for tonight",
            "how should I image {t}?", "what settings for {t}?", "is {t} worth shooting tonight?", "best time for {t}?",
            "can my rig capture {t}?", "what will {t} look like with my camera?", "plan an imaging session on {t}",
            "{t}: good target tonight?", "should I try {t} tonight", "how long should my subs be on {t}?"]


def sc_plan(rng):
    s = Session(rng, when=rand_when(rng, hour=rng.choice([17, 18, 19, 20, 21, 22])))
    t = rng.choice(PLANETS * 2 + ["Moon", "the Moon"] * 3 + MESSIER + STARS[:6] + list(COMMON) + ["the Sun"])
    arg = strip_the(t) if rng.random() < 0.6 else t
    arg = COMMON.get(arg, COMMON.get(t, arg)) if rng.random() < 0.5 else arg
    a, tr, res = s.call("target_plan", {"target": arg})
    msgs = [{"role": "user", "content": rng.choice(PLAN_ASK).format(t=t)}, a, tr]
    return s, msgs + [{"role": "assistant", "content": reply_from(res)}], "plan_" + str(res.get("verdict", res.get("result"))).replace(" ", "_")


DEBUG_ASK = {
    "usb_check": ["the camera won't connect", "Ekos can't find the SV305C", "camera keeps disconnecting during video",
                  "no camera in Ekos", "the SVBONY isn't showing up", "camera dropped out mid-capture, why?",
                  "check the camera connection", "is the camera on USB?", "frames stopped coming, check the camera link"],
    "serial_check": ["the mount won't connect", "Ekos says the port is busy", "mount driver times out connecting",
                     "check the mount cable", "telescope won't connect over serial", "is the mount's USB cable seen?",
                     "skywatcher driver can't open the port"],
    "indi_status": ["is everything connected?", "what drivers are running?", "the focuser is greyed out in Ekos",
                    "INDI shows red for the camera", "check INDI", "which devices are connected?", "is indiserver running?"],
    "time_site_check": ["is my clock right?", "objects show at the wrong altitude", "check the time and location",
                        "gotos are way off, is the site right?", "is the mount's time synced?", "check time and site settings"],
}


def sc_debug(rng):
    tool = rng.choice(["usb_check", "usb_check", "serial_check", "serial_check", "indi_status", "time_site_check"])
    pool = {"usb_check": ["no_camera", "autosuspend", "no_rule", "no_perm", "slow_link", "usb_resets", "low_battery"],
            "serial_check": ["no_serial", "not_dialout", "port_held", "modemmanager", "brltty"],
            "indi_status": [], "time_site_check": []}[tool]
    issues = _issues(rng, pool) if pool else set()
    make_world(rng, issues)
    s = Session(rng, parked=False)
    if tool == "indi_status" and rng.random() < 0.6:
        s.bus.disconnected = {rng.choice(["CCD Simulator", "Focuser Simulator", "Telescope Simulator"])}
    if tool == "time_site_check":
        if rng.random() < 0.5:
            s.bus.clock_skew = rng.choice([-1, 1]) * rng.uniform(70, 900)
        if rng.random() < 0.4:
            s.bus.geo = rng.choice([(34.05, -118.24, 90), (40.71, -74.0, 10), (0.0, 0.0, 0), (33.95, 117.40, 260)])
    a, tr, res = s.call(tool, {})
    msgs = [{"role": "user", "content": rng.choice(DEBUG_ASK[tool])}, a, tr]
    # a missing device in INDI points at its link: follow with the matching link check
    if tool == "indi_status" and s.bus.__dict__.get("disconnected") and rng.random() < 0.6:
        dev = next(iter(s.bus.disconnected))
        nxt = "usb_check" if "CCD" in dev else "serial_check" if "Telescope" in dev else None
        if nxt:
            make_world(rng, _issues(rng, ["no_camera", "autosuspend", "no_rule"] if nxt == "usb_check" else
                                    ["no_serial", "not_dialout", "port_held"], p_ok=0.2))
            a2, t2, r2 = s.call(nxt, {})
            return s, msgs + [a2, t2, {"role": "assistant", "content": reply_from(res) + " " + reply_from(r2)}], "debug_chain"
    return s, msgs + [{"role": "assistant", "content": reply_from(res)}], "debug_" + tool


POINT_ASK = ["the goto missed, how far off are we?", "measure the pointing error", "is the mount pointing where it thinks?",
             "check pointing", "the target isn't in the frame, why?", "how accurate is the goto?"]


def sc_pointing(rng):
    fail = {"solve"} if rng.random() < 0.3 else None
    s = Session(rng, when=rand_when(rng, hour=20), parked=False, fail=fail)
    s.call("unpark", {})
    s.n -= 1
    s.used.discard("unpark")
    t = rng.choice(STARS[:10])
    s.rig.goto(t)
    a, tr, res = s.call("pointing_check", {})
    return s, [{"role": "user", "content": rng.choice(POINT_ASK)}, a, tr,
               {"role": "assistant", "content": reply_from(res)}], "pointing_" + str(res.get("result")).replace(" ", "_")


FRAME_ASK = ["check the last frame", "is my exposure right?", "is it in focus?", "why are my stars streaks?",
             "check this frame", "how does the last sub look?", "is the last frame any good?", "analyse the last frame",
             "are the stars round?", "is the {t} frame exposed right?", "check my last {t} frame"]
TEST_ASK = ["take a test frame of {t} and check it", "test exposure on {t}", "check the exposure on {t}",
            "shoot a test frame for {t}", "take a test shot and tell me if it's good for {t}"]


def _frame_target(rng):
    k = rng.random()
    if k < 0.3:
        return "moon", rng.choice(["Moon", "the Moon"])
    if k < 0.5:
        return "planet", rng.choice(["Jupiter", "Saturn", "Mars"])
    return "deep_sky", rng.choice(["M42", "M45", "M1", "M31", "M81", "M13", "M35", "M37"])


def sc_frame(rng):
    s = Session(rng, when=rand_when(rng, hour=rng.choice([20, 21, 22, 23])), parked=False)
    kind, t = _frame_target(rng)
    defects = (["clipped", "dim", "ok", "ok", "empty"] if kind in ("moon", "planet") else
               ["ok", "ok", "dark", "bright", "trail", "trail", "defocus", "defocus", "empty"])
    defect = rng.choice(defects)
    exp = rng.choice([0.004, 0.005, 0.008, 0.01]) if kind in ("moon", "planet") else rng.choice([2.0, 5.0, 8.0, 10.0, 15.0])
    fb = frame_bytes(rng, kind, defect, exp, strip_the(t))
    if rng.random() < 0.5:
        tmpl = rng.choice(FRAME_ASK)
        user = tmpl.format(t=t)
        _put_last(fb)
        args = {"path": "last"}
        if "{t}" in tmpl:
            args["target"] = strip_the(t)
        elif rng.random() < 0.3:
            args["target"] = strip_the(t)
            user = (user.rstrip("?") + f" for {t}?") if user.endswith("?") else (user + f" of {t}")
    else:
        user = rng.choice(TEST_ASK).format(t=t)
        _use_frames(s, [fb])
        args = {"target": strip_the(t)}
    a, tr, res = s.call("frame_check", args)
    return s, [{"role": "user", "content": user}, a, tr, {"role": "assistant", "content": reply_from(res)}], "frame_" + defect


def sc_calibrate(rng):
    """the loop Rev asked for: test frame -> measured miss -> apply the advice -> test again -> meets the plan"""
    s = Session(rng, when=rand_when(rng, hour=rng.choice([20, 21, 22])), parked=False)
    kind, t = _frame_target(rng)
    if kind == "deep_sky":
        bad, e1, e2 = rng.choice([("dark", 2.0, 8.0), ("bright", 15.0, 6.0), ("trail", 15.0, 7.0)])
    else:
        bad, e1, e2 = rng.choice([("clipped", 0.01, 0.005), ("dim", 0.002, 0.006)])
    nm = strip_the(t)
    first = frame_bytes(rng, kind, bad, e1, nm)
    seq = []

    def fake(*a, **k):       # 1st capture: the bad frame; later: a good frame at whatever exposure was asked
        seq.append(1)
        return first if len(seq) == 1 else frame_bytes(rng, kind, "ok", e2, nm)
    s.bus._fake_fits = fake
    a, tr, r1 = s.call("frame_check", {"target": nm, "exposure_s": e1})
    msgs = [{"role": "user", "content": rng.choice(TEST_ASK).format(t=t)}, a, tr,
            {"role": "assistant", "content": reply_from(r1)}]
    if rng.random() < 0.7:     # "go" / "do it": the tool applies its own advised number; the model passes none
        user2 = rng.choice(["ok do that", "apply it and check again", "try again with that", "go", "do it",
                            "apply the advice", "ok, again", "yes, retake it"])
        a2, t2, r2 = s.call("frame_check", {"target": nm})
    else:                      # Rev names a number: pass exactly that, in seconds
        user2 = f"try {e2:g} s" if kind == "deep_sky" else rng.choice([f"try {e2 * 1000:g} ms", f"try {e2:g} s"])
        a2, t2, r2 = s.call("frame_check", {"target": nm, "exposure_s": e2})
    return s, msgs + [{"role": "user", "content": user2}, a2, t2, {"role": "assistant", "content": reply_from(r2)}], "calibrate"


def sc_video(rng):
    """v4 missed 'record a video' once: more phrasings, always record_video"""
    s = Session(rng, parked=False)
    s.call("unpark", {})
    s.n -= 1
    s.used.discard("unpark")
    sec = rng.choice([15, 20, 30, 45, 60, 90, 120])
    ms = rng.choice([3, 4, 5, 8, 10, 12, 15])
    forms = [("record a video", {}), ("record a {s}s video", {"seconds": sec}), ("film it for {s} seconds", {"seconds": sec}),
             ("record video", {}), ("start recording", {}), ("grab a {s} s SER", {"seconds": sec}),
             ("video at {m} ms for {s} s", {"seconds": sec, "exposure_ms": ms}), ("record {s} seconds", {"seconds": sec}),
             ("capture a video of it", {}), ("lucky imaging run, {s} seconds", {"seconds": sec})]
    u, args = rng.choice(forms)
    a, tr, res = s.call("record_video", args)
    return s, [{"role": "user", "content": u.format(s=sec, m=ms)}, a, tr,
               {"role": "assistant", "content": reply_from(res)}], "simple_video"


MAX_CHARS = 16500   # ~5k tokens; train with --seq 6144

MIX = [(sc_goto, 0.13), (sc_refusal_forced, 0.07), (sc_history_trap, 0.06), (sc_names, 0.05), (sc_center, 0.05),
       (sc_simple, 0.09), (sc_failure, 0.04), (sc_moon, 0.03), (sc_focus, 0.03), (sc_stack, 0.03), (sc_sky, 0.04),
       (sc_qa, 0.02), (sc_omitted, 0.03), ("maths", 0.07),
       (sc_plan, 0.06), (sc_debug, 0.08), (sc_pointing, 0.03), (sc_frame, 0.06), (sc_calibrate, 0.03), (sc_video, 0.02)]


def build(n, seed, maths_rows):
    rng = random.Random(seed)
    out, seen = [], set()
    fns, w = zip(*MIX)
    tries = 0
    while len(out) < n and tries < n * 5:
        tries += 1
        fn = rng.choices(fns, weights=w)[0]
        try:
            s, msgs, task = sc_maths(rng, maths_rows) if fn == "maths" else fn(rng)
        except Exception as e:  # noqa: BLE001 - a broken scenario is skipped, never written
            print("skip", getattr(fn, "__name__", fn), type(e).__name__, e, file=sys.stderr)
            continue
        key = json.dumps([m.get("content") for m in msgs if m["role"] in ("user", "assistant")])
        if key in seen:
            continue
        seen.add(key)
        smsgs, loaded = studioize(msgs, rng)
        full = [{"role": "system", "content": SYSTEM}] + smsgs
        tools = STUDIO_TOOLS + [studio_schema(n) for n in sorted(loaded)]
        if len(json.dumps(full, ensure_ascii=False)) + len(json.dumps(tools, ensure_ascii=False)) > MAX_CHARS:
            continue          # would be cut at the training sequence length (and lose the final reply)
        out.append({"task": task, "messages": json.dumps(full, ensure_ascii=False), "tools": json.dumps(tools, ensure_ascii=False)})
    return out


def main():
    global SCHEMA, SKY_TOOLS
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=2600)
    ap.add_argument("--eval", type=int, default=300)
    ap.add_argument("--out", default=str(HERE / "data" / "celestial_v6"))
    a = ap.parse_args()
    SCHEMA, SKY_TOOLS = schemas()
    rows = [json.loads(x) for x in open(HERE / "data" / "astro_named" / "train.jsonl")]
    train = build(a.n, 1, rows)
    ev = build(a.eval, 999, [json.loads(x) for x in open(HERE / "data" / "astro_named" / "eval.jsonl")])
    tk = {json.dumps([m.get("content") for m in json.loads(r["messages"]) if m["role"] == "user"]) for r in train}
    ev = [r for r in ev if json.dumps([m.get("content") for m in json.loads(r["messages"]) if m["role"] == "user"]) not in tk
          or r["task"].startswith(("goto", "refusal", "history", "debug", "frame", "pointing", "plan", "calibrate", "simple"))]
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    for name, rows_ in (("train", train), ("eval", ev)):
        with open(out / f"{name}.jsonl", "w") as fh:
            for r in rows_:
                fh.write(json.dumps(r, ensure_ascii=False) + "\n")
    from collections import Counter
    print(json.dumps({"train": len(train), "eval": len(ev), "tasks": Counter(r["task"].split("_")[0] for r in train)}, indent=1))


if __name__ == "__main__":
    main()
