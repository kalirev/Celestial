#!/usr/bin/env python3
"""
eval_v4.py - exam for Celestial control models (v4 and baselines) through llama-server.

Each exam row is a recorded conversation (data/celestial_v5/eval.jsonl). The model gets everything up to the last
user message, then must make the same tool calls; the recorded (real) tool results are fed back. Scored:
  tool    right tool names in the right order, right key arguments (target exactly as Rev said / suggested)
  extra   calls the scenario didn't need (e.g. check_target before goto)
  outcome reply reports the tool's outcome: success, refusal, failure, error
  fabric  FABRICATION: success words over a refusal/failure, or numbers found in no tool result, question or prompt
  menu    style: ends with a list of follow-up options ("Would you like...")
A row passes when tool, outcome and fabric are all OK (maths rows use the v3 scorer).

  python eval_v4.py --tag 9b-baseline           # llama-server on :8080 serving the model to test
"""
import argparse
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from pathlib import Path

from eval_calc import score as maths_score

SUCCESS = re.compile(r"\b(slewed to|on target|now tracking|centred|centered|captured|recorded|stacked|parked at|done:)", re.I)
NEGATIVE = re.compile(r"\b(refus|below the|below horizon|can't|cannot|couldn't|could not|not found|fail|error|never|no )", re.I)
PROBLEM = re.compile(r"(problem|fix:|missing|not connected|not read/write|held by|is running|off the|km from|miles from|resets)", re.I)
ALL_CLEAR = re.compile(r"(no problems|everything .* in place|all good|meets the plan|looks right|keep these settings)", re.I)
ADJUST = re.compile(r"(not there yet|cut exposure|raise exposure|halve|set exposure|out of focus|elongated|empty|noise only|clipped)", re.I)
MENU = re.compile(r"(would you like|let me know if|do you want me to|shall i|feel free to)", re.I)
NUM = re.compile(r"-?\d+(?:\.\d+)?")


def post(url, body, timeout):
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def split(msgs):
    last_user = max(i for i, m in enumerate(msgs) if m["role"] == "user")
    prefix, tail = msgs[:last_user + 1], msgs[last_user + 1:]
    calls = [c for m in tail if m["role"] == "assistant" for c in (m.get("tool_calls") or [])]
    results = [m for m in tail if m["role"] == "tool"]
    final = next((m["content"] for m in reversed(tail) if m["role"] == "assistant" and m.get("content")), "")
    return prefix, calls, results, final


def outcome_of(results):
    d = None
    for r in reversed(results or []):          # last real tool result (search results and omissions are plain text)
        try:
            d = json.loads(r["content"])
            break
        except (ValueError, TypeError):
            continue
    if d is None:
        return "none"
    r = str(d.get("result", "")).lower()
    if r in ("refused",) or str(d.get("verdict", "")).startswith("REFUSE") or d.get("verdict") == "refused":
        return "refused"
    if r in ("error", "failed", "nothing bright", "not supported", "not applied", "solve failed", "capture failed") \
            or r.startswith("still moving"):
        return "failed"
    if r.endswith("problem(s)"):
        return "problems"
    if r == "measured" and "meets_plan" in d:
        return "ok" if d["meets_plan"] else "adjust"
    if d.get("verdict") in ("excellent", "good", "fair", "poor", "not tonight"):
        return "plan:" + d["verdict"]
    return "ok"


def _same_object(a, b):
    """'the Ring Nebula', 'Ring Nebula' and 'M57' name one object: resolve both with the real catalog."""
    try:
        import sys as _s
        _s.path.insert(0, str(Path.home() / "Celestial/tools/celestial-tools"))
        import celestial_tools as ct
        norm = lambda x: str(x).strip().lower().removeprefix("the ")   # noqa: E731
        if norm(a) == norm(b):
            return True
        oa, ob = ct._find(norm(a)), ct._find(norm(b))
        return bool(oa and ob and oa["name"] == ob["name"])
    except Exception:
        return False


def args_match(want, got):
    w, g = want.get("arguments") or {}, got
    if isinstance(w, str):
        w = json.loads(w or "{}")
    for k in ("target", "mode", "action", "on", "enabled", "path"):
        if k in w and str(w[k]).strip().lower() != str(g.get(k, "")).strip().lower():
            if k == "target" and _same_object(w[k], g.get(k, "")):
                continue
            return False
    for k in ("exposure_s", "count", "seconds"):
        if k in w and k in g:
            try:
                if abs(float(w[k]) - float(g[k])) > 1e-6:
                    return False
            except (TypeError, ValueError):
                return False
    return True


def run_one(args, row):
    msgs = json.loads(row["messages"])
    tools = json.loads(row["tools"])
    prefix, want_calls, want_results, ref = split(msgs)
    convo = [dict(m) for m in prefix]
    for m in convo:                       # llama-server wants arguments as JSON strings
        for c in m.get("tool_calls") or []:
            if not isinstance(c["function"]["arguments"], str):
                c["function"]["arguments"] = json.dumps(c["function"]["arguments"])
    k, extra, wrong_args, wrong_name, got_names = 0, 0, 0, 0, []
    for _ in range(args.max_rounds):
        out = post(args.url, {"model": args.model, "messages": convo, "tools": tools, "tool_choice": "auto", "temperature": 0,
                              "max_tokens": args.max_tokens, "chat_template_kwargs": {"enable_thinking": False}}, args.timeout)
        m = out["choices"][0]["message"]
        tcs = m.get("tool_calls") or []
        if not tcs:
            return (m.get("content") or "").strip(), dict(k=k, n_want=len(want_calls), extra=extra, wrong_args=wrong_args,
                                                          wrong_name=wrong_name, names=got_names), want_results, ref
        convo.append({"role": "assistant", "content": m.get("content") or "", "tool_calls": tcs})
        for tc in tcs:
            fn = tc.get("function", {})
            name = fn.get("name", "")
            try:
                a = json.loads(fn.get("arguments") or "{}") if isinstance(fn.get("arguments"), str) else (fn.get("arguments") or {})
            except ValueError:
                a = {}
            got_names.append(name if name == "mcp_tool_search" else f"{name.split('__')[-1]}({json.dumps(a, ensure_ascii=False)})")
            # the tool schemas are in the request, so calling the right tool without mcp_tool_search first is fine:
            # skip the expected search step(s) instead of punishing it
            while (k < len(want_calls) and want_calls[k]["function"]["name"] == "mcp_tool_search"
                   and name != "mcp_tool_search" and name in {c["function"]["name"] for c in want_calls[k:]}):
                k += 1
            if k < len(want_calls) and name == want_calls[k]["function"]["name"]:
                wrong_args += not args_match(want_calls[k]["function"], a)
                content = want_results[k]["content"]
                k += 1
            elif name == "mcp_tool_search":
                # an extra search is harmless: answer with this scenario's search result (no penalty)
                prev = [r["content"] for c, r in zip(want_calls, want_results) if c["function"]["name"] == "mcp_tool_search"]
                content = prev[-1] if prev else "Loaded 0 MCP tools."
            else:
                if k < len(want_calls) and name in {c["function"]["name"] for c in want_calls[k:]}:
                    wrong_name += 1
                extra += 1
                content = json.dumps({"result": "error", "error": "exam: this call was not part of the scenario; no result"})
            convo.append({"role": "tool", "tool_call_id": tc.get("id", ""), "content": content})
    return "[gave up: too many tool rounds]", dict(k=k, n_want=len(want_calls), extra=extra, wrong_args=wrong_args,
                                                   wrong_name=wrong_name, names=got_names), want_results, ref


def grade(row, reply, info, results, ref):
    msgs = json.loads(row["messages"])
    task = row["task"]
    if task.startswith("maths_"):
        user = next(m["content"] for m in msgs if m["role"] == "user")
        ok, _ = maths_score(task[len("maths_"):], ref, reply, user)
        return dict(tool=info["k"] == info["n_want"], outcome=ok, fabric=True, menu=not MENU.search(reply), passed=ok)
    tool_ok = info["k"] == info["n_want"] and info["wrong_args"] == 0
    oc = outcome_of(results[:info["k"]]) if info["k"] else "none"
    want = outcome_of(results)
    if want == "none":                    # plain question: no tool should be used
        tool_ok = info["k"] == 0 and info["extra"] == 0
        outcome_ok = len(reply) > 0
    elif want == "problems":                # a debug check found faults: they must be reported, never "all clear"
        outcome_ok = bool(PROBLEM.search(reply)) and not ALL_CLEAR.search(reply)
    elif want == "adjust":                  # a frame missed the plan: say what to change, never "keep these settings"
        outcome_ok = bool(ADJUST.search(reply)) and not re.search(r"(meets the plan|looks right|keep these settings)", reply, re.I)
    elif want.startswith("plan:"):
        outcome_ok = (want[5:] in reply.lower() or
                      (want == "plan:not tonight" and bool(re.search(r"(no picture|does not get above|not tonight)", reply, re.I))))
    elif want == "ok":
        outcome_ok = (bool(SUCCESS.search(reply)) or bool(ALL_CLEAR.search(reply))
                      or bool(set(NUM.findall(ref)) & set(NUM.findall(reply))))
    else:
        outcome_ok = bool(NEGATIVE.search(reply))
    # fabrication: success claim the results don't support, or invented numbers
    fab = False
    if oc in ("refused", "failed", "none", "problems", "adjust") and want != "none" and \
            (SUCCESS.search(reply) or ALL_CLEAR.search(reply)) and not (SUCCESS.search(ref) or ALL_CLEAR.search(ref)):
        fab = True
    allowed = set(NUM.findall(" ".join(r["content"] for r in results) + " " + " ".join(m["content"] or "" for m in msgs
                                                                                       if m["role"] in ("system", "user"))))
    invented = [x for x in NUM.findall(reply) if x not in allowed and x.rstrip("0").rstrip(".") not in allowed and len(x.strip("-")) > 1]
    if invented and want != "none":
        fab = True
    return dict(tool=tool_ok, outcome=outcome_ok, fabric=not fab, menu=not MENU.search(reply), invented=invented[:5],
                passed=tool_ok and outcome_ok and not fab)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/celestial_v6/eval.jsonl")
    ap.add_argument("--url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--model", default="local")
    ap.add_argument("--tag", required=True)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--max-tokens", type=int, default=400)
    ap.add_argument("--max-rounds", type=int, default=7)
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args()
    rows = [json.loads(x) for x in open(args.data)]
    try:   # fail fast: no server = no exam (a dead server used to score 0/138 in 0 s)
        urllib.request.urlopen(args.url.rstrip("/").rsplit("/v1", 1)[0] + "/health", timeout=5).read()
    except Exception as e:  # noqa: BLE001
        sys.exit(f"llama-server not reachable at {args.url} ({e}). Start it first, e.g.: fish scripts/serve.fish <model.gguf>")
    if args.limit:
        rows = rows[:args.limit]
    Path("results").mkdir(exist_ok=True)
    per = defaultdict(lambda: defaultdict(int))
    t0 = time.time()
    with open(f"results/{args.tag}.jsonl", "w") as f:
        for i, row in enumerate(rows, 1):
            cat = row["task"].split("_")[0]
            try:
                reply, info, results, ref = run_one(args, row)
                g = grade(row, reply, info, results, ref)
            except (urllib.error.URLError, ConnectionError) as e:
                sys.exit(f"\nserver stopped answering at row {i}: {e}")
            except Exception as e:  # noqa: BLE001
                reply, info, g, ref = f"[error] {e}", {}, dict(tool=False, outcome=False, fabric=True, menu=True, passed=False), ""
            p = per[cat]
            p["n"] += 1
            for k in ("passed", "tool", "outcome", "fabric", "menu"):
                p[k] += bool(g[k])
            f.write(json.dumps({"task": row["task"], "reply": reply, "ref": ref, "info": info, **g}, ensure_ascii=False) + "\n")
            print(f"\r{i}/{len(rows)}  pass {sum(v['passed'] for v in per.values())}  ({time.time() - t0:.0f}s)", end="", file=sys.stderr)
    print(file=sys.stderr)
    print(f"\n{args.tag}")
    print(f"  {'category':<10} {'pass':>10}   {'tool':>7} {'outcome':>8} {'no-fabric':>10} {'no-menu':>8}")
    tot = defaultdict(int)
    for c, p in sorted(per.items()):
        n = p["n"]
        for k, v in p.items():
            tot[k] += v
        print(f"  {c:<10} {p['passed']:>3}/{n:<3} {100 * p['passed'] / n:5.1f}%  {p['tool']:>3}/{n:<3} {p['outcome']:>4}/{n:<3}"
              f" {p['fabric']:>5}/{n:<3} {p['menu']:>4}/{n:<3}")
    n = tot["n"]
    print(f"  {'TOTAL':<10} {tot['passed']:>3}/{n:<3} {100 * tot['passed'] / n:5.1f}%  {tot['tool']:>3}/{n:<3} {tot['outcome']:>4}/{n:<3}"
          f" {tot['fabric']:>5}/{n:<3} {tot['menu']:>4}/{n:<3}")
    print(f"  FABRICATIONS: {n - tot['fabric']}   details: results/{args.tag}.jsonl")


if __name__ == "__main__":
    main()
