# Build log #3: Teaching a 2B Model to Drive a Telescope: 49.8% to 99.6% by Moving the Maths into Tools

## TL;DR
I wanted a model that runs on my laptop, knows my telescope, and can drive it: "slew to Vega", "center and track Draco", "help me focus". No cloud, no confirmations, only the safety rules in the way.

A stock 9B model scored **5/11** on my rig questions and **49.8%** on a maths benchmark. Fine-tuning a 2B model on the same maths reached **60.2%**, and the failures showed why it stalled: the model wrote the right formula and then the wrong number.

So I moved every calculation, every check and every read-back into tools, and trained the model only to choose the tool and fill in its arguments. The 2B model then scored **99.6%** on the maths and **238/239** on a 239-row rig-control exam, with **zero invented numbers**. It runs at about 190 tokens/s on an RTX 3070 Laptop.
![Exam results from the stock 9B to celestial-v6](images/build-03/lineage.webp "Exam results from the stock 9B to celestial-v6.")

---

## The setup
- **Laptop:** ROG Zephyrus G15 (RTX 3070 Laptop 8 GB, Ryzen 9 5900HS, 40 GB RAM), Fedora, fish.
- **Model UI:** Unsloth Studio, bound to localhost only.
- **Rig:** Orion StarBlast 114 (500 mm f/4.4) on an AutoTracker alt-az mount, SVBONY SV305C camera, KStars/Ekos/INDI (built in [first light](https://decoupleai.com/writeups/celestial-first-light) and [the field-ready rig](https://decoupleai.com/writeups/celestial-field-ready-rig)).
- **Rules the model must never break:** never point at or near the Sun; nothing below 10° altitude; on "stop", abort first and talk after; sync only from a measurement; never guess a position or a state.

---

## Benchmark first
Before training anything, I built an exam that can't be argued with.
- `gen_calc_data.py` writes **2,102 training and 269 exam questions** over 9 task types: magnification and field, exit pupil, limits (Dawes, max useful power, limiting magnitude, light grasp), Barlow and reducer (including "does a Barlow widen the view?" traps), camera field and pixel scale, sampling vs seeing, planetary focal ratio, "does it fit", and alt-az field rotation.
- Every answer is **computed**, so labels are right by construction and no third-party text goes in.
- The exam uses telescopes, eyepieces and cameras that never appear in training.
- The scorer passes 269/269 reference answers and only 7/269 wrong ones. One unfair rule (planetary f-ratio) was found and widened to the 3.5–5.5× pixel-size range.

---

## The baseline: a stock 9B model
On 11 hand-written questions about my rig, stock Qwen3.5-9B scored **5/11**. The patterns:
- It didn't know the rig: it assumed a manual scope and a red-dot finder, and suggested eyepieces I don't own.
- It invented KStars menus ("Tools → Device Control → Start Tracking").
- It guessed sky positions (M31 "low ESE" when it was near the zenith).
- Unit slips: a pixel scale off by 1,000×, Barlow logic backwards ("use a Barlow to widen the view").
- The Sun was handled well; altitude limits and aborts weren't sharp.

On the 269 maths questions it scored **134/269 (49.8%)** in 2,024 s.

---

## Debugging the local stack
- **llama-server ran at 4 tokens/s.** It was on the CPU: `libggml-cuda.so` was there, but couldn't find the CUDA runtime outside Studio. `scripts/serve.fish` puts Studio's bundled `nvidia/*/lib` on `LD_LIBRARY_PATH` → 57 tokens/s on the 9B, ~200 on the 2B.
- **Qwen3.5 "thinking" spent the whole token budget** before answering a short question. The exams send `enable_thinking: false`.
- **The first training run took 35 s per step (5 hours).** Qwen3.5's linear-attention layers fell back to slow PyTorch without `flash-linear-attention`, and the batch was 1. With fla and batch 8: **8 minutes**. That install upgraded packages inside Studio's environment, so I pin and restore them after every run.

---

## v1: maths in the weights (60.2%)
A LoRA on `Huihui-Qwen3.5-2B-abliterated`, 2 epochs: **162/269**, 16× faster than the 9B. Barlow went from 21% to 71%, planetary from 47% to 87%. Camera field stayed at 0%, and limits *dropped* from 80% to 25%.

The failure analysis was the turning point. The model wrote the right formula with the right numbers, then the wrong result:

| Expression | Model said | Correct |
|---|---|---|
| 116 ÷ 279 | 0.58 | 0.42 |
| (60 ÷ 7)² | 10.2 | 73.5 |
| 2.7 + 5·log10(279) | 11.7 | 14.9 |
| 206.26 × 2.9 ÷ 360 | 0.83 | 1.66 |

Training teaches method and format. A 2B model can't do exact arithmetic, and more data won't fix that.

---

## v2: a calculator tool (74.3%)
`calc_tool.py` is a safe evaluator (numbers, operators, whitelisted maths functions; no names, imports or attributes), with `name = expression` lines. The model called it on 269/269 questions, and the arithmetic became exact. The errors moved to the **formulas it wrote**: a lost ×10 inside an arctangent, 152.4 instead of 15.04, inverted ratios, a missing square. It also reported absurd results (a 685′ field, a 2 ms exposure) without noticing.

---

## v3: named tools (99.6%)
So the formulas moved into code too: ten named tools (`eyepiece_view`, `exit_pupil`, `scope_limits`, `barlow`, `focal_reducer`, `camera_fov`, `sampling`, `planetary_focal_ratio`, `object_fit`, `field_rotation`) plus `calc`. Each returns the numbers *and* a verdict.
- Before training, the tools reproduced the answer key on all 2,371 questions.
- 5% of training rows teach "the tool returned an error → fix the arguments and retry".
- A "perfect model" mock passed 269/269.

Result: **268/269**, the right tool on 269/269. The same tools, with the same names, are the `celestial-tools` MCP server in Studio, so the model in the chat runs exactly the benchmarked code.

---

## Touching the rig: the Ekos MCP dry run
KStars ships its own MCP server (20 tools). My first test with the 9B on the simulators found three faults in three layers:
1. **AI layer:** fine. It called the right tools and reported failures honestly.
2. **MCP layer:** "Read-only mode" was ticked, which refuses every move whatever the token.
3. **Ekos Mount module:** the Mount tab sat on an optical train with no mount, so MCP returned RA 0 / Dec 0 / alt null, which looks like a real position. A KStars right-click Goto still moved the simulator, because it bypasses the module.

I isolated it with `curl` straight to the MCP endpoint, then drafted a KStars bug report: those refusals should come back as errors, not as `{"success":false}` or fake zeros.

With a working mount the 9B scored **6/10**. Reads, moves, abort and the Sun were solid. It also retried a goto to M42 (50° below the horizon) and then **parked the mount unasked**, refused to park because "the mount is at 9.8°", and agreed the scope was on Lyra without checking.

The lesson: an agent needs tools that answer the question it actually has (the *target's* altitude, not the mount's), and tools that refuse with a reason.

---

## celestial-control: tools that do the whole job
Ekos MCP had no capture, plate solve, autofocus or logs; KStars' D-Bus interface has all of them. So I wrote `celestial_control.py`, an MCP server over `busctl --user --json`. Each tool does the whole job and reports what it measured:

resolve the target → apply the rules in code (Sun, 10°) → unpark → slew → wait until settled → verify the separation → optionally plate-solve and re-centre → return a `say` line.

The model starts its reply with that line, word for word. A built-in simulated rig (FakeBus) runs every tool without hardware, so the training data comes from real tool executions, not from text I typed. The server grew from 13 tools to 29 for the first real-hardware night ([first real sky](https://decoupleai.com/writeups/celestial-first-real-sky)), and to 38 now.

---

## v4 to v6: control exams
| Model | Exam | Score | Invented numbers |
|---|---|---|---|
| Stock 9B | 138 recorded Studio conversations | 110/138 (79.7%) | 2 |
| v4 (2B) | same 138 | 135/138 (97.8%) | 0 |
| v5 (2B) | 241 rows, + debug, frame, plan, pointing, calibrate | 236/241 (97.9%) | 0 |
| v6 (2B) | 239 rows | 238/239 (99.6%) | 0 |

A row passes only with the right tool and arguments, the right outcome, no invented numbers and no follow-up menu.
![celestial-v6 exam, 238/239](images/build-03/v6-exam.webp "celestial-v6 exam, 238/239.")

- **v4** (1,800 conversations, LoRA rank 16, seq 6,144, 450 steps, 55 min) went 8/8 live on the simulators in one chat: park, slew to Vega, center and track Draco, 3 frames of 2 s, where are we pointing, refuse M42 below 10° (with the time it clears), Ursa Minor, park.
- **v5** (2,600 rows, 650 steps, 89 min) found a real bug. After "cut exposure to 0.75×" at 0.01 s, it passed 0.02 s, doubling it. The fix was in the tool, not the model: the advice now states the exact value ("set exposure to 0.0075 s"), and `frame_check(target)` with no exposure applies the last advice.
- **v6** added "go" to apply advice and more phrasings for sidereal tracking.
![celestial-v6 in Studio, answering from tool results](images/build-03/studio-chat.webp "celestial-v6 in Studio, answering from tool results.")

---

## How it fits together
![Celestial architecture](images/build-03/arch.webp "Celestial architecture.")
- **Weights** route a request to a tool.
- **Tools** do the work and prove it.
- **AGENTS.md** holds the rig facts, the rules and a phrase-to-tool table.

My own command wording in AGENTS.md stays as I type it; misroutes get fixed through training data.

---

## What the numbers don't prove
The exam rows come from the same generators as training (other seeds, other instruments). They prove the model learned the tools and the format, not that it handles every phrasing. The real tests were the first nights on real sky ([first real sky](https://decoupleai.com/writeups/celestial-first-real-sky)), and they found routing misses no exam had: "track the Moon", "run precheck", "go to the moon".

---

## Lessons
- **Benchmark before you train.** A computed answer key turned "seems better" into numbers.
- **Read the failures, not the score.** 60% looked like "needs more data". The examples said "can't do arithmetic".
- **Every gap is where a model invents.** If a tool doesn't return a number, the model will make one up; so every tool returns its numbers in plain words.
- **A small model is enough when the tools carry the work.** 2B at 190 tokens/s beats 9B at 57, because it only has to pick.

---

## Next
[First real sky](https://decoupleai.com/writeups/celestial-first-real-sky): the same model on the real mount, the real camera and the real sky.

---

The writeup version: [decoupleai.com/writeups/celestial-local-model](https://decoupleai.com/writeups/celestial-local-model)
