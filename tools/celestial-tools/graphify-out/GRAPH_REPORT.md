# Graph Report - celestial-tools  (2026-12-31)

## Corpus Check
- 24 files · ~52,798 words
- Verdict: corpus is large enough that graph structure adds value.
- Unclassified: 1 file(s) not represented in the graph (top: .fish 1)

## Summary
- 716 nodes · 1848 edges · 34 communities (21 shown, 13 thin omitted)
- Extraction: 97% EXTRACTED · 3% INFERRED · 0% AMBIGUOUS · INFERRED: 59 edges (avg confidence: 0.85)
- Token cost: 0 input · 0 output

## Graph Freshness
- Built from commit: `c598f91b`
- Run `git rev-parse HEAD` and compare to check if the graph is stale.
- Run `graphify update .` after code changes (no API cost).

## Community Hubs (Navigation)
- celestial_tools.py
- celestial_control.py
- build_server
- celestial_debug.py
- astro_tools.py
- Applier
- FakeBus
- RigError
- _register_equipment_tools
- celestial_stack.py
- .mount_state
- rig_profiles.py
- DBus
- .__init__
- visual_gate.py
- .devices
- verify_frame
- _selftest
- test_visual_gate.py
- stage1
- frame_png_b64
- AutofocusFakeBus
- ExposureFakeBus
- verify_frame
- session_engine.py
- test_session_engine.py
- test_b_happy_path_stack
- .__init__
- .stack
- AltitudeFakeBus
- test_d_cloud_abort_preserves_partial_stack

## God Nodes (most connected - your core abstractions)
1. `Rig` - 74 edges
2. `build_server()` - 49 edges
3. `safe()` - 41 edges
4. `julian_day()` - 30 edges
5. `_when()` - 28 edges
6. `altaz()` - 26 edges
7. `run_session()` - 24 edges
8. `check_target_impl()` - 19 edges
9. `target_plan()` - 18 edges
10. `moon_radec()` - 18 edges

## Surprising Connections (you probably didn't know these)
- `test_b_happy_path_stack()` --calls--> `_fits_read()`  [EXTRACTED]
  tests/test_session_engine.py → celestial_control.py
- `test_c_defocused_moon_triggers_autofocus_and_recovers()` --calls--> `_state_load()`  [EXTRACTED]
  tests/test_visual_gate.py → celestial_control.py
- `test_c5_mcp_set_optical_profile()` --calls--> `build_server()`  [EXTRACTED]
  tests/test_optical_profiles.py → celestial_control.py
- `moon_rig()` --calls--> `build_server()`  [EXTRACTED]
  tests/test_visual_gate.py → celestial_control.py
- `test_a5_profile_switching()` --calls--> `active_name()`  [EXTRACTED]
  tests/test_optical_profiles.py → rig_profiles.py

## Import Cycles
- None detected.

## Communities (34 total, 13 thin omitted)

### Community 0 - "celestial_tools.py"
Cohesion: 0.06
Nodes (67): advice(), altaz_to_radec(), date_to_j2000(), fit(), pick_stars(), _solve(), wrap180(), altaz_to_radec() (+59 more)

### Community 1 - "celestial_control.py"
Cohesion: 0.06
Nodes (31): add_say(), job_status(), _compress(), _fps_hint(), _gsc_state(), _index_have(), _index_needed(), _indi_session() (+23 more)

### Community 2 - "build_server"
Cohesion: 0.08
Nodes (46): build_server(), align_rig(), apply_settings(), _auto_apply(), autofocus(), cable_status(), capture(), center_and_track() (+38 more)

### Community 3 - "celestial_debug.py"
Cohesion: 0.08
Nodes (23): _disp(), _f(), _finish(), fits_read_full(), frame_analyse(), _full_scale(), _holders(), kernel_usb_events() (+15 more)

### Community 4 - "astro_tools.py"
Cohesion: 0.09
Nodes (26): barlow(), _cam_field(), camera_fov(), dispatch(), exit_pupil(), eyepiece_view(), field_rotation(), focal_reducer() (+18 more)

### Community 5 - "Applier"
Cohesion: 0.21
Nodes (3): Applier, _num(), resolve_camera()

### Community 8 - "RigError"
Cohesion: 0.14
Nodes (4): _fits_read(), RigError, _state_load(), _state_save()

### Community 9 - "_register_equipment_tools"
Cohesion: 0.25
Nodes (12): _register_equipment_tools(), barlow(), camera_fov(), exit_pupil(), eyepiece_view(), field_rotation(), focal_reducer(), object_fit() (+4 more)

### Community 10 - "celestial_stack.py"
Cohesion: 0.21
Nodes (12): gauss_blur(), lum(), main(), phase_shift(), ser_open(), sharpness(), to_rgb_or_gray(), write_png16() (+4 more)

### Community 12 - "rig_profiles.py"
Cohesion: 0.10
Nodes (19): active_name(), active_profile(), _cam_field(), compute(), field_rotation_max_s(), finder_compute(), _load(), load_profiles() (+11 more)

### Community 14 - ".__init__"
Cohesion: 0.17
Nodes (9): _pick_sub_exposure(), run(), _fresh(), test_b2_session_engine_exposure_cap_planetary(), test_b3_wide_dso_more_lenient_than_native(), test_b4_switching_to_planetary_tightens_cap(), test_c3_finder_centroid_fallback(), test_c4_finder_centroid_connected() (+1 more)

### Community 15 - "visual_gate.py"
Cohesion: 0.14
Nodes (10): acquire_confirm(), _call_vlm(), _num(), _plan_exposure(), _plan_with_exposure(), _request(), _say(), target_meta_for() (+2 more)

### Community 16 - ".devices"
Cohesion: 0.12
Nodes (4): _parse_elev(), _selftest(), nearest_named_site(), use_site()

### Community 17 - "verify_frame"
Cohesion: 0.23
Nodes (10): FakeVLM, _no_raise(), test_a_confident_vlm_can_add_a_fault_but_not_clear_one(), test_a_default_url_is_serve_fish_llama_server_chat_endpoint(), test_a_strict_schema_rejects_bad_replies(), test_a_vlm_agreeing_reply_is_used_and_gets_png_and_meta(), test_d_malformed_and_wrong_schema_fall_back(), test_d_offline_vlm_falls_back_to_stage1() (+2 more)

### Community 20 - "test_visual_gate.py"
Cohesion: 0.22
Nodes (16): _fresh(), moon_rig(), star_field(), test_a_center_and_track_moon_confirmed_first_frame(), test_a_stage1_clean_star_field_on_target(), test_b_overexposed_moon_auto_adjusts_exposure_via_apply_settings(), test_b_stage1_clipped_frame_is_overexposed_with_shorter_exposure(), test_c_defocused_moon_triggers_autofocus_and_recovers() (+8 more)

### Community 21 - "stage1"
Cohesion: 0.13
Nodes (9): _bright_blob(), _fits_full(), _real_target(), _sharpness(), _edge_sharpness(), _kind(), _scale(), stage1() (+1 more)

### Community 26 - "verify_frame"
Cohesion: 0.33
Nodes (4): test_d_unreadable_file_is_an_error_result_not_an_exception(), _combine(), _frame_say(), verify_frame()

### Community 27 - "session_engine.py"
Cohesion: 0.14
Nodes (11): _altaz_now(), _centroid(), _drift_pct(), _finder_centroid(), _is_planetary(), _median(), _read_fits_gray(), run_session() (+3 more)

### Community 28 - "test_session_engine.py"
Cohesion: 0.14
Nodes (9): _field_rotation_cap(), _fresh(), _make_drifted_frame(), test_a_field_rotation_clamps_long_sub(), test_a_planetary_default_exposure(), test_a_user_sub_within_cap_not_clamped(), test_e_preflight_altitude_abort(), _vega_rig() (+1 more)

### Community 29 - "test_b_happy_path_stack"
Cohesion: 0.13
Nodes (6): _make_sharp_frame(), _make_soft_frame(), SessionFakeBus, test_b_happy_path_stack(), test_c_drift_triggers_recenter(), test_e_midsession_altitude_abort()

### Community 30 - ".__init__"
Cohesion: 0.33
Nodes (3): finder_available(), test_c1_finder_available_true(), test_c2_finder_available_false()

## Knowledge Gaps
- **13 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Rig` connect `.mount_state` to `celestial_tools.py`, `celestial_control.py`, `celestial_debug.py`, `.find_target`, `RigError`, `.__init__`, `.devices`, `_selftest`, `.apply_settings`, `.stack`?**
  _High betweenness centrality (0.156) - this node is a cross-community bridge._
- **Are the 2 inferred relationships involving `safe()` (e.g. with `run_session()` and `_visual_confirm()`) actually correct?**
  _`safe()` has 2 INFERRED edges - model-reasoned connections that need verification._
- **Should `celestial_tools.py` be split into smaller, more focused modules?**
  _Cohesion score 0.05916305916305916 - nodes in this community are weakly interconnected._
- **Why does `build_server()` connect `build_server` to `celestial_control.py`, `.__init__`, `test_visual_gate.py`?**
  _High betweenness centrality (0.112) - this node is a cross-community bridge._
- **Should `celestial_control.py` be split into smaller, more focused modules?**
  _Cohesion score 0.05955734406438632 - nodes in this community are weakly interconnected._
- **Why does `_register_equipment_tools()` connect `_register_equipment_tools` to `celestial_tools.py`?**
  _High betweenness centrality (0.034) - this node is a cross-community bridge._
- **Should `build_server` be split into smaller, more focused modules?**
  _Cohesion score 0.07993197278911565 - nodes in this community are weakly interconnected._