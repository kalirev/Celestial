# celestial-tools

The MCP servers behind Celestial (stdio).

| File | What |
|---|---|
| `celestial_tools.py` | Sky and rig maths, read-only (17 tools): `check_target` verdicts, `whats_up`, `sun_moon`, `nearest_objects`, `fov`, `fits`, named calculators |
| `celestial_control.py` | Rig control (38 tools): goto/park/stop, settings apply + read-back, frames and video, focus, `find_target`, `lock_on`, background jobs, cable wrap, home gate, `set_site`, `north_guide`, rig doctor |
| `celestial_ops.py` | Background jobs, cable-wrap counter, spiral search |
| `celestial_apply.py` | Settings plans applied and read back from INDI |
| `celestial_debug.py` | Rig doctor and precheck (USB, groups, power, INDI) |
| `celestial_align.py`, `celestial_plan.py`, `celestial_stack.py` | Alignment, session planning, stacking helpers |
| `astro_tools.py`, `calc_tool.py` | Named formulas and a safe calculator |
| `moon_check.py` | CLI: sorts SER/FITS into OBJECT / FILLS FRAME / GLOW / DARK |
| `celestial-setup.fish` | One-time setup: index files, Siril check, rig doctor |
| `tests/` | Simulator tests (FakeBus), no hardware needed |

## Install (fish)
```fish
cd celestial-tools
uv venv .venv; and uv pip install --python .venv mcp
.venv/bin/python celestial_tools.py --selftest
.venv/bin/python celestial_control.py --selftest
```

## Add to Unsloth Studio
Chat box → **MCP** → **Manage MCP servers** → add one server per script:
- Executable: the full path to `celestial-tools/.venv/bin/python`
- Argument: the full path to `celestial_tools.py` (or `celestial_control.py`)

**Test connection** → **Add server**. Keep Studio on localhost.

## Sites
Built-in named sites are at the top of `celestial_tools.py` (`SITES`). For an exact location, say "set the site" with a phone or car GPS reading; `set_site` writes it to the mount, reads it back and uses it for all sky maths.

## Accuracy
Stars and deep-sky objects ~1′, planets ~2′, Moon ~0.3°, checked against the Ekos Mount tab.
