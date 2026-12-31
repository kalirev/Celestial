#!/usr/bin/env python3
"""
data/astro_calc -> training data with tool calls.

  --mode named (v3, default): question -> the right named tool (camera_fov, object_fit, ...) with numbers
                              copied from the question -> tool result -> final answer.
                              5% of train rows first make a call with a missing number, get the tool's
                              error, and retry correctly (teaches recovery).
  --mode calc  (v2):          question -> calc("formula") -> results -> final answer.

messages/tools are stored as JSON strings; train_lora.py decodes them.
"""
import argparse
import json
import random
from pathlib import Path

from astro_tools import SCHEMAS, TOOLS, dispatch
from calc_tool import TOOL_SCHEMA as CALC_SCHEMA, calc

SYSTEM_TOOLS = ("You are an expert on telescopes, astronomy cameras and stargazing equipment. "
                "Never do arithmetic in your head: first call calc with the formulas and the user's numbers, "
                "then give the answer first, then the short working. Use the numbers given; never invent specs.")

SYSTEM_NAMED = ("You are an expert on telescopes, astronomy cameras and stargazing equipment. "
                "Never calculate in your head. Pick the tool that matches the question, copy the user's numbers into it exactly, "
                "and answer from the tool's result: answer first, then the short working. "
                "Use calc only for maths no other tool covers. Never invent specs the user didn't give; if a tool reports an error, fix the call.")


def call(cid, name, args):
    return {"id": cid, "type": "function", "function": {"name": name, "arguments": args}}


def convert_calc(row):
    ex = row["calc"]
    msgs = [{"role": "system", "content": SYSTEM_TOOLS}, row["messages"][1],
            {"role": "assistant", "content": "", "tool_calls": [call("call_1", "calc", {"expressions": ex})]},
            {"role": "tool", "tool_call_id": "call_1", "name": "calc", "content": calc(ex)[0]},
            row["messages"][2]]
    return msgs, [CALC_SCHEMA]


def convert_named(row, rng, retry_rate):
    name, args = row["tool"]["name"], row["tool"]["arguments"]
    msgs = [{"role": "system", "content": SYSTEM_NAMED}, row["messages"][1]]
    n = 1
    required = TOOLS[name][1]["function"]["parameters"]["required"]
    if rng.random() < retry_rate and len(required) > 1:
        drop = rng.choice([k for k in required if k != "object"])
        bad = {k: v for k, v in args.items() if k != drop}
        msgs += [{"role": "assistant", "content": "", "tool_calls": [call(f"call_{n}", name, bad)]},
                 {"role": "tool", "tool_call_id": f"call_{n}", "name": name, "content": dispatch(name, bad)}]
        n += 1
    msgs += [{"role": "assistant", "content": "", "tool_calls": [call(f"call_{n}", name, args)]},
             {"role": "tool", "tool_call_id": f"call_{n}", "name": name, "content": dispatch(name, args)},
             row["messages"][2]]
    return msgs, SCHEMAS


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["named", "calc"], default="named")
    ap.add_argument("--retry-rate", type=float, default=0.05)
    args = ap.parse_args()
    src = Path("data/astro_calc")
    dst = Path("data/astro_named" if args.mode == "named" else "data/astro_tools")
    dst.mkdir(parents=True, exist_ok=True)
    rng = random.Random(7)
    for split in ("train", "eval"):
        rows = [json.loads(l) for l in open(src / f"{split}.jsonl")]
        with open(dst / f"{split}.jsonl", "w") as f:
            for r in rows:
                if args.mode == "named":
                    msgs, tools = convert_named(r, rng, args.retry_rate if split == "train" else 0)
                else:
                    msgs, tools = convert_calc(r)
                f.write(json.dumps({"task": r["task"], "messages": json.dumps(msgs, ensure_ascii=False),
                                    "tools": json.dumps(tools)}, ensure_ascii=False) + "\n")
        print(split, len(rows), "->", dst)
    for l in open(dst / "train.jsonl"):
        ex = json.loads(json.loads(l)["messages"])
        if len(ex) > 5:  # show a retry example
            break
    print("\nexample with retry:")
    for m in ex[1:]:
        print(f"[{m['role']}]", m.get("content") or json.dumps(m.get("tool_calls"))[:300])


if __name__ == "__main__":
    main()
