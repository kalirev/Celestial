"""visual_gate: Stage-1 measurements, strict VLM schema, offline/timeout fallback, and the closed recovery loop in
build_server's center_and_track (FakeBus). Runs under pytest, or standalone: python tests/test_visual_gate.py"""
import os, tempfile as _tf; _T = _tf.mkdtemp(prefix="celestial-vg-test-")
os.environ.update(CELESTIAL_CAPTURE_DIR=_T + "/captures", CELESTIAL_CAL_LOG=_T + "/calibration.jsonl",
                  CELESTIAL_STATE=_T + "/session.json", CELESTIAL_HOME=_T + "/home.json",
                  CELESTIAL_SITE_FILE=_T + "/site.json", CELESTIAL_JOBS=_T + "/jobs", CELESTIAL_CABLE=_T + "/cable.json",
                  CELESTIAL_VLM_URL="http://127.0.0.1:9")      # port 9 (discard): nothing listens -> refused
import array, base64, http.server, json, math, random, sys, threading, time
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
import celestial_control as cc  # noqa: E402
import celestial_tools as ct  # noqa: E402
import visual_gate as vg  # noqa: E402

WHEN = "2026-12-23T00:30:00"


# ------------------------------------------------------------------------------------------------ fixtures
def _fresh(name):
    d = os.path.join(_T, name)
    os.makedirs(d, exist_ok=True)
    os.environ["CELESTIAL_CAPTURE_DIR"] = d + "/captures"
    cc.STATE_FILE.unlink(missing_ok=True)
    return d


def write_fits(path, w, h, vals, exptime=None):
    """unsigned 16-bit FITS (BZERO 32768), values clipped to 0-65535"""
    cards = [f"{'SIMPLE':<8}= {'T':>20}", f"{'BITPIX':<8}= {16:>20}", f"{'NAXIS':<8}= {2:>20}",
             f"{'NAXIS1':<8}= {w:>20}", f"{'NAXIS2':<8}= {h:>20}", f"{'BZERO':<8}= {32768:>20}",
             f"{'BSCALE':<8}= {1:>20}"] + ([f"{'EXPTIME':<8}= {exptime:>20}"] if exptime else []) + ["END"]
    hdr = "".join(c.ljust(80) for c in cards).ljust(2880).encode()
    a = array.array("h", (int(max(0, min(65535, v))) - 32768 for v in vals))
    a.byteswap()
    data = a.tobytes()
    with open(path, "wb") as fh:
        fh.write(hdr + data + b"\0" * (-len(data) % 2880))
    return path


def star_field(path, sigma_px=0.9, n=25, w=200, h=200, clip_box=0, seed=1, exptime=2.0):
    rng = random.Random(seed)
    img = [1000 + rng.gauss(0, 20) for _ in range(w * h)]
    flux = 8000 * 2 * math.pi * 0.9 ** 2
    pos = [(20 + 32 * (i % 5) + rng.uniform(-3, 3), 20 + 32 * (i // 5) + rng.uniform(-3, 3)) for i in range(n)]
    r = int(4 * sigma_px) + 2
    for sx, sy in pos:
        for y in range(max(0, int(sy) - r), min(h, int(sy) + r + 1)):
            for x in range(max(0, int(sx) - r), min(w, int(sx) + r + 1)):
                img[y * w + x] += flux / (2 * math.pi * sigma_px ** 2) * math.exp(-((x - sx) ** 2 + (y - sy) ** 2) / (2 * sigma_px ** 2))
    for y in range(clip_box):
        for x in range(clip_box):
            img[(90 + y) * w + 90 + x] = 65535
    return write_fits(path, w, h, img, exptime)


DEEP = {"name": "M42", "kind": "deep_sky", "scale_arcsec_px": 1.2, "expected_fov_arcmin": [38, 21],
        "altitude_deg": 60.6, "moon_separation_deg": 33.2}


class ExposureFakeBus(cc.FakeBus):
    """FakeBus whose Moon brightness scales with the exposure (fake_scale ADU-multiplier per second), clipped at the
    16-bit top: long exposures saturate. fixed_scale ignores the exposure (always saturated: circuit breaker)."""
    ref_exp = 0.0015
    fixed_scale = None

    def _fake_fits(self, w=320, h=180):
        raw = super()._fake_fits(w, h)
        hdr, data = raw[:2880], raw[2880:2880 + 2 * w * h]
        a = array.array("h")
        a.frombytes(data)
        a.byteswap()
        f = self.fixed_scale or float(self._exp) / self.ref_exp
        b = array.array("h", (min(32767, int(v * f)) for v in a))
        b.byteswap()
        return hdr + b.tobytes() + raw[2880 + 2 * w * h:]


class AutofocusFakeBus(cc.FakeBus):
    """FakeBus whose Ekos autofocus actually moves the focuser to best focus (unless it 'cannot')."""
    fixes = True

    def call(self, path, iface, method, sig="", *a):
        if path == cc.P_FOCUS and method == "start":
            self.af_runs = getattr(self, "af_runs", 0) + 1
        r = super().call(path, iface, method, sig, *a)
        if path == cc.P_FOCUS and method == "status" and r == [1] and self.fixes:
            self.focus_pos = getattr(self, "focus_best", self.focus_pos)
        return r


def moon_rig(bus_cls=cc.FakeBus, radius=0.08):
    fb = bus_cls(when=WHEN, parked=False)
    mr, md = ct.moon_radec(ct.julian_day(ct._when(WHEN)))[:2]
    fb.bright = (mr, md, radius)
    r = cc.Rig(fb)
    srv = cc.build_server(r)
    return r, fb, {t.name: t.fn for t in srv._tool_manager.list_tools()}


class FakeVLM:
    """local HTTP server standing in for a vision model: mode good | malformed | wrong_schema | slow"""

    def __init__(self, mode="good", reply=None, delay=0.0):
        self.mode, self.reply, self.delay, self.requests = mode, reply, delay, []
        outer = self

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_POST(self):
                n = int(self.headers.get("Content-Length", 0))
                outer.requests.append(json.loads(self.rfile.read(n)))
                if outer.delay:
                    time.sleep(outer.delay)
                body = {"good": lambda: json.dumps(outer.reply), "malformed": lambda: "{verdict: ON_TARGET,,",
                        "chat": lambda: json.dumps({"choices": [{"message": {"role": "assistant",
                                                                             "content": json.dumps(outer.reply)}}]}),
                        "wrong_schema": lambda: json.dumps(dict(outer.reply, extra_key=1))}[outer.mode]().encode()
                try:
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                except (BrokenPipeError, ConnectionResetError):
                    pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.srv.daemon_threads = True
        path = "/v1/chat/completions" if mode == "chat" else "/verify"
        self.url = f"http://127.0.0.1:{self.srv.server_address[1]}{path}"
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def vlm_reply(verdict="ON_TARGET", conf=0.9, action="none", exp=None, gain=None, visible=True):
    return {"verdict": verdict, "confidence": conf, "target_visible": visible, "recommended_action": action,
            "suggested_exposure_ms": exp, "suggested_gain": gain, "reasoning": f"looks {verdict.lower()}"}


# ------------------------------------------------------------------------------------------------ (a) clean pass
def test_a_stage1_clean_star_field_on_target():
    d = _fresh("a1")
    v = vg.verify_frame(star_field(d + "/sharp.fits"), DEEP, vlm_url="")
    assert v["verdict"] == "ON_TARGET", v["reasoning"]
    assert v["recommended_action"] == "none" and v["target_visible"] is True
    s = v["stage1"]
    assert s["snr"] > 50 and s["saturation_ratio"] == 0 and s["stars_found"] >= 20 and s["fwhm_arcsec"] < 5.5
    assert set(vg.VLM_KEYS) <= set(v) and v["fallback_mode"] is True


def test_a_center_and_track_moon_confirmed_first_frame():
    _fresh("a2")
    r, fb, t = moon_rig()
    out = t["center_and_track"]("Moon")
    vc = out["visual_confirm"]
    assert out["result"] == "on target, tracking"
    assert vc["result"] == "confirmed" and len(vc["attempts"]) == 1 and vc["recoveries"] == []
    assert vc["last"]["stage1"]["blob"] is not None and vc["last"]["target_visible"]
    assert "Frame check: Moon confirmed" in out["say"]


def test_a_vlm_agreeing_reply_is_used_and_gets_png_and_meta():
    d = _fresh("a3")
    vlm = FakeVLM("good", vlm_reply("ON_TARGET", 0.95))
    try:
        v = vg.verify_frame(star_field(d + "/sharp.fits"), DEEP, vlm.url)
    finally:
        vlm.close()
    assert v["fallback_mode"] is False and v["verdict"] == "ON_TARGET" and v["vlm"]["confidence"] == 0.95
    req = vlm.requests[0]
    png = base64.b64decode(req["image_png_base64"])
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and v["png_size"] == [200, 200]
    assert req["target"]["name"] == "M42" and req["target"]["moon_separation_deg"] == 33.2
    assert req["target"]["altitude_deg"] == 60.6 and req["target"]["expected_fov_arcmin"] == [38, 21]
    assert req["response_keys"] == list(vg.VLM_KEYS)


def test_a_default_url_is_serve_fish_llama_server_chat_endpoint():
    assert vg.DEFAULT_VLM_URL == "http://127.0.0.1:8080/v1/chat/completions"
    d = _fresh("a3c")
    vlm = FakeVLM("chat", vlm_reply("ON_TARGET", 0.9))
    try:
        v = vg.verify_frame(star_field(d + "/sharp.fits"), DEEP, vlm.url)
    finally:
        vlm.close()
    assert v["fallback_mode"] is False and v["vlm"]["verdict"] == "ON_TARGET"
    msg = vlm.requests[0]["messages"][0]["content"]
    assert msg[1]["image_url"]["url"].startswith("data:image/png;base64,") and '"name": "M42"' in msg[0]["text"]
    assert vlm.requests[0]["response_format"] == {"type": "json_object"}


def test_a_confident_vlm_can_add_a_fault_but_not_clear_one():
    d = _fresh("a4")
    vlm = FakeVLM("good", vlm_reply("OFF_TARGET", 0.9, "recenter", visible=False))
    try:
        v = vg.verify_frame(star_field(d + "/sharp.fits"), DEEP, vlm.url)
        assert v["verdict"] == "OFF_TARGET" and v["recommended_action"] == "recenter"
        vlm.reply = vlm_reply("ON_TARGET", 0.99)
        v = vg.verify_frame(star_field(d + "/clip.fits", clip_box=20), DEEP, vlm.url)
        assert v["verdict"] == "OVEREXPOSED" and v["fallback_mode"] is False, "measured clipping must win"
        vlm.reply = vlm_reply("DEFOCUSED", 0.4, "autofocus")       # below MIN_VLM_CONFIDENCE: ignored
        v = vg.verify_frame(star_field(d + "/sharp2.fits"), DEEP, vlm.url)
        assert v["verdict"] == "ON_TARGET"
    finally:
        vlm.close()


def test_a_strict_schema_rejects_bad_replies():
    good = vlm_reply()
    assert vg.validate_vlm(dict(good)) == good
    bad = [dict(good, extra=1), {k: v for k, v in good.items() if k != "reasoning"}, dict(good, verdict="GREAT"),
           dict(good, confidence=1.5), dict(good, confidence=True), dict(good, confidence=float("nan")),
           dict(good, target_visible="yes"), dict(good, recommended_action="slew_to_sun"),
           dict(good, suggested_exposure_ms=-3), dict(good, suggested_exposure_ms="10"), dict(good, suggested_gain=-1),
           dict(good, reasoning=""), [good], "ON_TARGET"]
    for b in bad:
        try:
            vg.validate_vlm(b)
        except vg.VLMError:
            continue
        raise AssertionError(f"accepted bad reply {b!r}")


# ------------------------------------------------------------------------------------------------ (b) overexposed
def test_b_stage1_clipped_frame_is_overexposed_with_shorter_exposure():
    d = _fresh("b1")
    v = vg.verify_frame(star_field(d + "/clip.fits", clip_box=20, exptime=4.0), DEEP, vlm_url="")
    assert v["verdict"] == "OVEREXPOSED" and v["recommended_action"] == "reduce_exposure"
    assert v["stage1"]["saturation_ratio"] > 0.005 and 0 < v["suggested_exposure_ms"] < 4000


def test_b_overexposed_moon_auto_adjusts_exposure_via_apply_settings():
    _fresh("b2")
    r, fb, t = moon_rig(ExposureFakeBus)
    calls = []
    real = r.apply_settings
    r.apply_settings = lambda *a, **k: calls.append((a, k)) or real(*a, **k)
    r.apply_settings.__name__ = "apply_settings"
    out = t["center_and_track"]("Moon")
    vc = out["visual_confirm"]
    a0, a1 = vc["attempts"][0], vc["attempts"][-1]
    assert a0["verdict"] == "OVEREXPOSED", a0
    assert vc["result"] == "confirmed" and a1["verdict"] == "ON_TARGET"
    rec = vc["recoveries"]
    assert len(rec) == 1 and rec[0]["action"] == "apply_settings" and rec[0]["result"] in ("applied", "partly applied")
    assert rec[0]["exposure_s"] < a0["exposure_s"] and a1["exposure_s"] == rec[0]["exposure_s"]
    plan = [c for c in calls if len(c[0]) > 2 and c[0][2]][-1][0][2]        # the recovery call carries the new plan
    assert abs(plan["settings"]["exposure_ms"] - rec[0]["exposure_s"] * 1000) < 1e-3
    stream = [v for k, v in fb.store.items() if "STREAM" in k[1] and "EXPOSURE" in k[1]]
    assert stream and abs(stream[-1] - rec[0]["exposure_s"]) < 1e-4, f"camera read-back {stream}"
    assert "after exposure ->" in out["say"]


# ------------------------------------------------------------------------------------------------ (c) defocused
def test_c_stage1_soft_stars_are_defocused():
    d = _fresh("c1")
    v = vg.verify_frame(star_field(d + "/soft.fits", sigma_px=3.0), DEEP, vlm_url="")
    assert v["verdict"] == "DEFOCUSED" and v["recommended_action"] == "autofocus", v["reasoning"]
    assert v["stage1"]["fwhm_arcsec"] > 5.5


def test_c_defocused_moon_triggers_autofocus_and_recovers():
    _fresh("c2")
    r, fb, t = moon_rig(AutofocusFakeBus)
    first = t["center_and_track"]("Moon")["visual_confirm"]
    assert first["result"] == "confirmed"                            # in focus: becomes the sharpness reference
    assert any(cc._state_load()["visual_sharpness"].values())
    fb.focus_best = fb.focus_pos + 4000                              # focus drifted (temperature, Barlow swap)
    out = t["center_and_track"]("Moon")
    vc = out["visual_confirm"]
    assert vc["attempts"][0]["verdict"] == "DEFOCUSED", vc["attempts"][0]
    assert vc["recoveries"] == [{"action": "autofocus", "result": "complete", "manual": False}]
    assert fb.af_runs == 1 and fb.focus_pos == fb.focus_best
    assert vc["result"] == "confirmed" and vc["attempts"][-1]["verdict"] == "ON_TARGET"


def test_c_manual_focuser_stops_and_asks_for_knob():
    _fresh("c3")
    r, fb, t = moon_rig(AutofocusFakeBus)
    t["center_and_track"]("Moon")
    fb.focus_best = fb.focus_pos + 4000
    r.devices = lambda refresh=False, _d=r.devices(): dict(_d, focuser=None)       # Rev's StarBlast: no motor
    vc = t["center_and_track"]("Moon")["visual_confirm"]
    assert vc["result"] == "needs manual focus" and vc["recoveries"][0]["manual"] is True
    assert "help me focus" in vc["say"]


# ------------------------------------------------------------------------------------------------ (d) fallback
def _no_raise(url, **kw):
    d = _fresh("d")
    t0 = time.time()
    v = vg.verify_frame(star_field(d + "/sharp.fits"), DEEP, url)
    return v, time.time() - t0


def test_d_offline_vlm_falls_back_to_stage1():
    v, _ = _no_raise("http://127.0.0.1:9/verify")
    assert v["fallback_mode"] is True and v["verdict"] == "ON_TARGET" and v["vlm"] is None
    assert v["fallback_reason"].startswith("unreachable") and "Measured only" in v["say"]
    v, _ = _no_raise("not-a-url")
    assert v["fallback_mode"] is True and v["verdict"] == "ON_TARGET"


def test_d_timeout_falls_back_within_the_limit():
    assert vg.VLM_TIMEOUT_S == 8.0
    vlm = FakeVLM("good", vlm_reply(), delay=3.0)
    saved, vg.VLM_TIMEOUT_S = vg.VLM_TIMEOUT_S, 0.5
    try:
        v, dt = _no_raise(vlm.url)
    finally:
        vg.VLM_TIMEOUT_S = saved
        vlm.close()
    assert v["fallback_mode"] is True and v["fallback_reason"].startswith("timeout") and dt < 2.5, (v["fallback_reason"], dt)


def test_d_malformed_and_wrong_schema_fall_back():
    for mode in ("malformed", "wrong_schema"):
        vlm = FakeVLM(mode, vlm_reply("DEFOCUSED", 0.99, "autofocus"))
        try:
            v, _ = _no_raise(vlm.url)
        finally:
            vlm.close()
        assert v["fallback_mode"] is True and v["verdict"] == "ON_TARGET", (mode, v)
        assert ("malformed" if mode == "malformed" else "schema") in v["fallback_reason"]


def test_d_unreadable_file_is_an_error_result_not_an_exception():
    v = vg.verify_frame(os.path.join(_T, "missing.fits"), DEEP, "")
    assert v["result"] == "error" and "cannot read" in v["error"]


def test_d_mcp_verify_frame_tool_offline():
    d = _fresh("d5")
    r, fb, t = moon_rig()
    v = t["verify_frame"](star_field(d + "/sharp.fits"), "", 38.0, 60.6, 33.2, "http://127.0.0.1:9")
    assert v["verdict"] == "ON_TARGET" and v["fallback_mode"] is True and v["say"].startswith("Frame check: ON_TARGET")


# ------------------------------------------------------------------------------------------------ (e) breaker
def test_e_circuit_breaker_stops_after_two_exposure_fixes():
    _fresh("e1")
    ExposureFakeBus.fixed_scale = 3.0           # saturated whatever the exposure
    try:
        r, fb, t = moon_rig(ExposureFakeBus)
        out = t["center_and_track"]("Moon")
    finally:
        ExposureFakeBus.fixed_scale = None
    vc = out["visual_confirm"]
    assert vc["result"] == "circuit_breaker" and vc["max_recoveries"] == 2
    assert len(vc["recoveries"]) == 2 and all(x["action"] == "apply_settings" for x in vc["recoveries"])
    assert len(vc["attempts"]) == 3 and all(a["verdict"] == "OVEREXPOSED" for a in vc["attempts"])
    assert "stopped retrying" in out["say"]


def test_e_circuit_breaker_stops_after_two_autofocus_runs():
    _fresh("e2")
    r, fb, t = moon_rig(AutofocusFakeBus)
    t["center_and_track"]("Moon")
    fb.fixes, fb.focus_best = False, fb.focus_pos + 4000          # autofocus 'completes' but never helps
    vc = t["center_and_track"]("Moon")["visual_confirm"]
    assert vc["result"] == "circuit_breaker" and fb.af_runs == 2 and len(vc["attempts"]) == 3


def test_e_safe_busy_stops_the_loop_and_gate_can_be_turned_off():
    _fresh("e3")
    r, fb, t = moon_rig()
    busy = lambda fn, *a, **k: ({"result": "busy", "say": "A background job is running"}
                                if fn.__name__ == "capture" else fn(*a, **k))
    vc = vg.acquire_confirm(r, busy, "Moon", vlm_url="")
    assert vc["result"] == "busy" and vc["attempts"] == []
    assert "visual_confirm" not in t["center_and_track"]("Moon", verify=False)
    os.environ["CELESTIAL_VISUAL_GATE"] = "0"
    try:
        assert "visual_confirm" not in t["center_and_track"]("Moon")
    finally:
        del os.environ["CELESTIAL_VISUAL_GATE"]


def test_e_gate_never_moves_the_mount():
    _fresh("e4")
    ExposureFakeBus.fixed_scale = 3.0
    try:
        r, fb, t = moon_rig(ExposureFakeBus)
        t["center_and_track"]("Moon", verify=False)
        sent = []
        real = fb.call
        fb.call = lambda p, i, m, s="", *a: sent.append(m) or real(p, i, m, s, *a)
        vg.acquire_confirm(r, lambda fn, *a, **k: fn(*a, **k), "Moon", vlm_url="")
    finally:
        ExposureFakeBus.fixed_scale = None
    assert not {"gotoTarget", "slew", "park", "unpark", "abort"} & set(sent), sorted(set(sent))


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items()) if n.startswith("test_") and callable(f)]
    bad = 0
    for n, f in tests:
        try:
            f()
            print("PASS", n)
        except Exception as e:   # noqa: BLE001
            bad += 1
            import traceback
            print("FAIL", n, "\n" + traceback.format_exc())
    print(f"\n{len(tests) - bad}/{len(tests)} passed")
    sys.exit(1 if bad else 0)
