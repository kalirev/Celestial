# Graph Report - celestial-tools  (2026-12-31)

## Corpus Check
- 20 files · ~47,423 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 1 file(s) not represented in the graph (top: .fish 1)

## Summary
- 585 nodes · 1527 edges · 27 communities (17 shown, 10 thin omitted)
- Extraction: 97% EXTRACTED · 3% INFERRED · 0% AMBIGUOUS · INFERRED: 41 edges (avg confidence: 0.85)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `01b7b34b`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- celestial_tools.py
- celestial_control.py
- build_server
- celestial_debug.py
- astro_tools.py
- .apply_settings
- FakeBus
- Rig
- ._record_one
- _register_equipment_tools
- celestial_stack.py
- DBus
- .unwind_cables
- visual_gate.py
- .devices
- verify_frame
- _selftest
- test_visual_gate.py
- stage1
- frame_png_b64
- AutofocusFakeBus
- ExposureFakeBus
- RigError
- verify_frame

## God Nodes (most connected - your core abstractions)
1. `Rig` - 74 edges
2. `build_server()` - 46 edges
3. `safe()` - 39 edges
4. `altaz()` - 25 edges
5. `julian_day()` - 24 edges
6. `_when()` - 22 edges
7. `check_target_impl()` - 19 edges
8. `target_plan()` - 18 edges
9. `moon_radec()` - 18 edges
10. `_fresh()` - 17 edges

## Surprising Connections (you probably didn't know these)
- `moon_rig()` --calls--> `build_server()`  [EXTRACTED]
  tests/test_visual_gate.py → celestial_control.py
- `moon_rig()` --calls--> `julian_day()`  [EXTRACTED]
  tests/test_visual_gate.py → celestial_tools.py
- `moon_rig()` --calls--> `moon_radec()`  [EXTRACTED]
  tests/test_visual_gate.py → celestial_tools.py
- `moon_rig()` --calls--> `_when()`  [EXTRACTED]
  tests/test_visual_gate.py → celestial_tools.py
- `test_a_stage1_clean_star_field_on_target()` --calls--> `verify_frame()`  [EXTRACTED]
  tests/test_visual_gate.py → visual_gate.py

## Import Cycles
- None detected.

## Communities (27 total, 10 thin omitted)

### Community 0 - "celestial_tools.py"
Cohesion: 0.08
Nodes (52): altaz_to_radec(), _probe_motion(), field_rotation_max_s(), _sb(), _setup(), target_plan(), _tonight(), _alt_of() (+44 more)

### Community 1 - "celestial_control.py"
Cohesion: 0.07
Nodes (29): add_say(), job_status(), _compress(), _fps_hint(), _gsc_state(), _index_have(), _index_needed(), _m() (+21 more)

### Community 2 - "build_server"
Cohesion: 0.09
Nodes (44): build_server(), align_rig(), apply_settings(), _auto_apply(), autofocus(), cable_status(), capture(), center_and_track() (+36 more)

### Community 3 - "celestial_debug.py"
Cohesion: 0.08
Nodes (23): _disp(), _f(), _finish(), fits_read_full(), frame_analyse(), _full_scale(), _holders(), kernel_usb_events() (+15 more)

### Community 4 - "astro_tools.py"
Cohesion: 0.14
Nodes (20): barlow(), _cam_field(), camera_fov(), dispatch(), exit_pupil(), eyepiece_view(), field_rotation(), focal_reducer() (+12 more)

### Community 5 - ".apply_settings"
Cohesion: 0.10
Nodes (9): Applier, dbus_defs(), desired(), gain_fraction(), indi_defs(), _mid(), _num(), resolve_camera() (+1 more)

### Community 6 - "FakeBus"
Cohesion: 0.09
Nodes (9): advice(), altaz_to_radec(), date_to_j2000(), fit(), model_error(), pick_stars(), _solve(), wrap180() (+1 more)

### Community 9 - "_register_equipment_tools"
Cohesion: 0.15
Nodes (20): build_server(), check_target(), fits(), fov(), nearest_objects(), _safe(), sun_moon(), whats_up() (+12 more)

### Community 10 - "celestial_stack.py"
Cohesion: 0.22
Nodes (12): gauss_blur(), lum(), main(), phase_shift(), ser_open(), sharpness(), to_rgb_or_gray(), write_png16() (+4 more)

### Community 13 - "DBus"
Cohesion: 0.24
Nodes (3): DBus, _probe(), run()

### Community 15 - "visual_gate.py"
Cohesion: 0.13
Nodes (11): test_a_strict_schema_rejects_bad_replies(), acquire_confirm(), _call_vlm(), _num(), _plan_exposure(), _plan_with_exposure(), _request(), _say() (+3 more)

### Community 16 - ".devices"
Cohesion: 0.18
Nodes (4): _parse_coord(), _parse_elev(), nearest_named_site(), use_site()

### Community 17 - "verify_frame"
Cohesion: 0.21
Nodes (11): FakeVLM, _no_raise(), star_field(), test_a_confident_vlm_can_add_a_fault_but_not_clear_one(), test_a_default_url_is_serve_fish_llama_server_chat_endpoint(), test_a_vlm_agreeing_reply_is_used_and_gets_png_and_meta(), test_d_malformed_and_wrong_schema_fall_back(), test_d_offline_vlm_falls_back_to_stage1() (+3 more)

### Community 18 - "_selftest"
Cohesion: 0.21
Nodes (3): _latest_log_file(), _selftest(), _unwrap()

### Community 20 - "test_visual_gate.py"
Cohesion: 0.23
Nodes (14): _fresh(), moon_rig(), test_a_center_and_track_moon_confirmed_first_frame(), test_a_stage1_clean_star_field_on_target(), test_b_overexposed_moon_auto_adjusts_exposure_via_apply_settings(), test_b_stage1_clipped_frame_is_overexposed_with_shorter_exposure(), test_c_defocused_moon_triggers_autofocus_and_recovers(), test_c_manual_focuser_stops_and_asks_for_knob() (+6 more)

### Community 21 - "stage1"
Cohesion: 0.13
Nodes (9): _bright_blob(), _fits_full(), _real_target(), _sharpness(), _edge_sharpness(), _kind(), _scale(), stage1() (+1 more)

### Community 26 - "verify_frame"
Cohesion: 0.33
Nodes (4): test_d_unreadable_file_is_an_error_result_not_an_exception(), _combine(), _frame_say(), verify_frame()

## Knowledge Gaps
- **10 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Rig` connect `Rig` to `celestial_tools.py`, `celestial_control.py`, `celestial_debug.py`, `.apply_settings`, `._record_one`, `.mount_state`, `._restore_limits`, `DBus`, `.unwind_cables`, `.devices`, `_selftest`, `RigError`?**
  _High betweenness centrality (0.185) - this node is a cross-community bridge._
- **Should `celestial_tools.py` be split into smaller, more focused modules?**
  _Cohesion score 0.08158508158508158 - nodes in this community are weakly interconnected._
- **Why does `build_server()` connect `build_server` to `celestial_control.py`, `DBus`, `test_visual_gate.py`?**
  _High betweenness centrality (0.124) - this node is a cross-community bridge._
- **Should `celestial_control.py` be split into smaller, more focused modules?**
  _Cohesion score 0.06923076923076923 - nodes in this community are weakly interconnected._
- **Why does `_register_equipment_tools()` connect `_register_equipment_tools` to `celestial_tools.py`?**
  _High betweenness centrality (0.041) - this node is a cross-community bridge._
- **Should `build_server` be split into smaller, more focused modules?**
  _Cohesion score 0.08599033816425121 - nodes in this community are weakly interconnected._
- **Should `celestial_debug.py` be split into smaller, more focused modules?**
  _Cohesion score 0.08139534883720931 - nodes in this community are weakly interconnected._