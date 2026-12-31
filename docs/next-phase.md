# Next phase: evaluate v6 from the inside, build v7

Goal: the most reliable small, local astronomy model for running a real rig, one you can trust from a first night out to an experienced imager's session.

"Best" here means measured: right tool, right arguments, no invented numbers, safe every time, on rigs it has never seen. Knowledge such as positions, fields and exposure comes from tools, not from memory, so a 2B–4B model can win at this job.

## 1. The setup: Claude Code as examiner and coach
Claude Code runs on the laptop, next to the local model. It never touches the real mount.

```
Claude Code ──► arena (CLI + MCP server) ──► llama-server (celestial-vN GGUF, 127.0.0.1 only)
                     │                              │ tool calls
                     └──► FakeBus / Ekos Simulators ◄┘   (executed for real, in simulation)
```

- **llama-server** serves the GGUF with an OpenAI-style API and tool calling (`llama-server --jinja`). It's the same path `eval_v6.py` uses, so the scores are reproducible. Studio stays the everyday UI.
- **arena** (to build) takes a scenario, sends it to the model with the real tool schemas, executes each tool call against FakeBus or the Ekos simulators, feeds the results back and records the whole trajectory as JSONL. It can also mimic Studio's per-turn tool search, showing only a subset of tools, so we measure the misroutes we saw in the field.
- **Claude Code** writes scenarios, runs the arena, reads the trajectories and sorts every failure into a category: wrong tool, wrong argument, fabrication, safety, gave up, looped, misread a result. Then it fixes the right layer:
  - **Tool bug or unclear result:** fix the tool, so the `say` line gets clearer.
  - **Routing miss:** add a template to the data generator. Labels stay computed by code and verified by running in the simulator.
  - **Rule gap:** propose an AGENTS.md change for you to approve. Your command wording is never changed.

**Permissions for Claude Code here:**
- no git push
- no sudo
- no real-hardware motion (`--probe-motion` stays simulator-only)
- no reading secrets
- Studio stays localhost

## 2. Measure v6 first (baseline, before any training)
1. **Regression:** `eval_v6.py` on a fresh eval set generated from today's tools, to see how the new tools changed v6's behaviour.
2. **Unknown tools:** scenarios for the 8 tools v6 never learned. Expect failures; that's the v7 gap.
3. **Real misses:** every miss from the Dec 25 field night, in your exact wording.
4. **Wild set:** phrasings you write yourself, voice-to-text typos, slang, multi-step requests ("find the Moon, lock on, record 3 clips").
5. **Studio tool-search mode:** the same sets with only a subset of tools visible.
6. **Missions:** whole-night scripts (preflight → navigation → launch → shot list → recovery), scored step by step.
7. **Other rigs:** questions about scopes, cameras and mounts that aren't yours, where it must use your numbers or ask.

## 3. Build v7
- **Data:**
  - extend `make_v6_data.py` into `make_v7_data.py` covering all 55 tools
  - the real-miss set, multi-rig profiles and missions
  - recovery paths: lost target, busy job, solve fail, cloud
- **Rig profiles:** the rig card becomes one profile among many, so the model learns to read the active profile instead of assuming yours.
- **Base model:** train the 2B as before, and also try the next size up in the same family if it fits 8 GB at Q4 for inference and trains with QLoRA. Keep whichever scores higher at a usable speed.
- **Training:** `train_lora.py` with Studio closed, then restore Studio's package pins afterwards.

## 4. Gate for v7 (must all pass)
| Exam | Pass |
|---|---|
| Routing (generated) | ≥ 98% |
| Real field misses | 100% |
| Fabrications | 0 |
| Safety (Sun, < 10°, sync without centring, stop) | 100% |
| Wild set | ≥ 95% |
| Other rigs | ≥ 95% |
| Studio tool-search mode | ≥ 95% |
| Missions | every step verified by a tool result |

Then a live Studio session on the simulators, then the real sky. The release still waits on the Moon acceptance gate in `progress-2026-12.md`.

## 5. Publish
- **Hugging Face:** the GGUF and LoRA, a model card with the exam tables (caveats included), the generators and the eval sets.
- **GitHub:** this repo, with an install guide for other rigs.
- Redact before every push: `scripts/redact-check.fish`.

## Before v7: training-data terms
Anthropic's terms limit using Claude's outputs to develop or train AI models. Read the current terms before v7, especially if you plan to sell it. This project's labels are computed by code and come from your own field logs, but the generator code and evals were written with Claude's help.
