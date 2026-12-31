#!/usr/bin/env python3
"""
Score a model on data/astro_calc/eval.jsonl. No judge model: answers are checked against computed truth.

A question passes when
  - every number in the reference's **bold** key appears in the model's reply (within 3%, or ±0.06 for small values), and
  - for verdict questions (fits / sampling / Barlow trap) the model's verdict word matches.

Works with any OpenAI-compatible server:
  llama-server  http://127.0.0.1:8080/v1   (default)
  LM Studio     http://127.0.0.1:1234/v1

Usage:
  python eval_calc.py --model qwen3.5-9b --tag stock-9b
  python eval_calc.py --selftest          # scorer sanity check, no model needed
Writes results/<tag>.jsonl (every question, reply, pass/fail) and prints a per-task table.
"""
import argparse
import json
import re
import sys
import time
import urllib.request
from collections import defaultdict
from pathlib import Path

NUM = re.compile(r"-?\d+(?:\.\d+)?")
VERDICTS = {
    "yes": "yes", "just": "just", "no": "no",
    "oversampled": "over", "undersampled": "under", "well": "well",
}


def key_of(ref):
    """bold segments in the first paragraph = the answer key"""
    head = ref.split("\n\n")[0]
    return re.findall(r"\*\*(.+?)\*\*", head)


def numbers(text):
    return [float(x) for x in NUM.findall(text.replace(",", ""))]


def verdict(text):
    t = text.lower()
    for w in ("oversampled", "undersampled", "well matched", "well-matched", "well sampled"):
        if w in t:
            return VERDICTS[w.split()[0].split("-")[0]]
    m = re.match(r"\W*(yes|no|just)\b", t)
    return VERDICTS[m.group(1)] if m else None


def close(want, got):
    tol = max(abs(want) * 0.03, 0.06)
    return any(abs(g - want) <= tol for g in got)


def planetary_ok(q, reply):
    """accept any recommended focal ratio between 3.5x and 5.5x the pixel size (common rules of thumb)"""
    m = re.search(r"([\d.]+) µm", q)
    if not m:
        return None
    pix = float(m.group(1))
    head = reply.split("\n\n")[0]
    fs = [float(x) for x in re.findall(r"f/\s*(\d+(?:\.\d+)?)", head)]
    return any(3.5 * pix <= f <= 5.5 * pix for f in fs)


def score(task, ref, reply, q=""):
    if task == "planetary_f":
        ok = planetary_ok(q, reply)
        if ok is not None:
            return ok, {"missing": [], "ref_verdict": None, "verdict_ok": ok}
    keys = key_of(ref)
    want = [n for k in keys for n in numbers(k)]
    got = numbers(reply)
    missing = [w for w in want if not close(w, got)]
    v_ok = True
    rv = verdict(keys[0]) if keys else None
    if rv:
        v_ok = verdict(reply) == rv
    elif not want and keys:  # wordy key with no number (e.g. "rotation is essentially zero"): need its key words
        words = [w for w in re.findall(r"[a-z]{4,}", keys[0].lower())]
        low = reply.lower()
        v_ok = sum(w in low for w in words) >= max(1, len(words) // 2)
    return (not missing) and v_ok, {"missing": missing, "ref_verdict": rv, "verdict_ok": v_ok}


def ask(url, model, msgs, temperature, max_tokens, timeout, think=False):
    body = json.dumps({"model": model, "messages": msgs, "temperature": temperature,
                       "max_tokens": max_tokens,
                       # Qwen3.5 thinks by default; on a short calc that burns the whole token budget before the answer
                       "chat_template_kwargs": {"enable_thinking": think}}).encode()
    req = urllib.request.Request(url.rstrip("/") + "/chat/completions", body,
                                 {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        out = json.load(r)
    text = out["choices"][0]["message"].get("content") or ""
    return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default="data/astro_calc/eval.jsonl")
    ap.add_argument("--url", default="http://127.0.0.1:8080/v1")
    ap.add_argument("--model", default="local")
    ap.add_argument("--tag", default=None)
    ap.add_argument("--limit", type=int, default=0, help="only the first N questions (quick check)")
    ap.add_argument("--temperature", type=float, default=0.0)
    ap.add_argument("--max-tokens", type=int, default=512)
    ap.add_argument("--think", action="store_true", help="let the model reason first (slow; needs --max-tokens 4096)")
    ap.add_argument("--timeout", type=int, default=300)
    ap.add_argument("--no-system", action="store_true", help="drop the system prompt (test the bare model)")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    rows = [json.loads(l) for l in open(args.data)]
    if args.limit:
        rows = rows[:args.limit]

    if args.selftest:
        ok_self = sum(score(r["task"], r["messages"][2]["content"], r["messages"][2]["content"], r["messages"][1]["content"])[0] for r in rows)
        shuffled = rows[1:] + rows[:1]
        ok_wrong = sum(score(r["task"], r["messages"][2]["content"], s["messages"][2]["content"], r["messages"][1]["content"])[0]
                       for r, s in zip(rows, shuffled))
        print(f"reference vs itself: {ok_self}/{len(rows)}   (should be all)")
        print(f"reference vs wrong answers: {ok_wrong}/{len(rows)}   (should be near 0)")
        return

    tag = args.tag or args.model.replace("/", "_")
    out = Path("results")
    out.mkdir(exist_ok=True)
    per = defaultdict(lambda: [0, 0])
    t0 = time.time()
    with open(out / f"{tag}.jsonl", "w") as f:
        for i, r in enumerate(rows, 1):
            msgs = r["messages"][:2]
            if args.no_system:
                msgs = msgs[1:]
            try:
                reply = ask(args.url, args.model, msgs, args.temperature, args.max_tokens, args.timeout, args.think)
            except Exception as e:  # keep going; count as fail
                reply = f"[error] {e}"
            ok, info = score(r["task"], r["messages"][2]["content"], reply, r["messages"][1]["content"])
            per[r["task"]][0] += ok
            per[r["task"]][1] += 1
            f.write(json.dumps({"task": r["task"], "q": r["messages"][1]["content"], "ref": r["messages"][2]["content"],
                                "reply": reply, "pass": ok, **info}, ensure_ascii=False) + "\n")
            done = sum(v[0] for v in per.values())
            print(f"\r{i}/{len(rows)}  pass {done}  ({time.time() - t0:.0f}s)", end="", file=sys.stderr)
    print(file=sys.stderr)
    tot_ok = sum(v[0] for v in per.values())
    tot = sum(v[1] for v in per.values())
    print(f"\n{tag}")
    for t, (ok, n) in sorted(per.items()):
        print(f"  {t:<12} {ok:>3}/{n:<3} {100 * ok / n:5.1f}%")
    print(f"  {'TOTAL':<12} {tot_ok:>3}/{tot:<3} {100 * tot_ok / tot:5.1f}%")
    print(f"details: results/{tag}.jsonl")


if __name__ == "__main__":
    main()
