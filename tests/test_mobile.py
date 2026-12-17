"""폰으로 주고받기: 묶음 형식 · 서버(토큰·경로) · UDP 찾기. 실행: python tests/test_mobile.py"""
import json
import os
import socket
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(TMP / "cfg")           # 페어링 값이 실제 앱 설정에 안 들어가게
os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")

from app.core.balance import balance_channels  # noqa: E402
from app.core.export import equalizer_apo_text  # noqa: E402
from app.core.filters import Biquad  # noqa: E402
from app.core.fr import GRID  # noqa: E402
from app.core.mobile import FORMAT, GRAPH_N, build_bundle, loudness_offset_db  # noqa: E402
from app.core import phone_link as pl  # noqa: E402

FLT = [Biquad("LSC", 105, 4, 0.7), Biquad("PK", 3000, -3, 1.4), Biquad("PK", 8000, 2.5, 2.5),
       Biquad("PK", 5000, 0.0, 1.0)]


def _bundle(bal=None):
    ch = balance_channels(bal) if bal else None
    return build_bundle("IE200 + 폼팁", "IEM", "Harman", FLT, ch, bal, np.zeros(len(GRID)), np.ones(len(GRID)), None,
                        rates=(48000,))


def test_bundle():
    b, wavs = _bundle({"1k": 1.0, "3k": -1.0})
    assert b["format"] == FORMAT and b["version"] == 1
    # PEQ 는 EqualizerAPO txt 와 같은 값 (0dB 필터는 빠짐)
    apo = equalizer_apo_text(FLT, "x")
    assert f"Preamp: {b['peq']['preamp']:.1f} dB" in apo
    assert len(b["peq"]["filters"]) == 3
    assert b["balance"]["bands"] == {"1k": 1.0, "3k": -1.0} and b["balance"]["L"]["preamp"] < -0.9 and b["balance"]["R"]["preamp"] <= 0
    g = b["graph"]
    assert len(g["freq"]) == GRAPH_N and g["result"] is None and abs(g["target"][100] - 1.0) < 1e-9
    assert set(wavs) == {48000} and wavs[48000][:4] == b"RIFF" and b["convolution"][0]["path"] == "/v1/ir/48000.wav"
    assert b["bypass_match_db"] < 0, "프리앰프만큼 작아짐"
    b2, _ = _bundle(None)
    assert b2["balance"] is None
    json.dumps(b)


def test_recipe_from_state():
    """묶음의 recipe 로 PC 와 같은 최종 필터를 다시 만들 수 있는지 (폰이 쓰는 식 그대로 파이썬으로)."""
    import json
    from app.state import AppState
    from app.core.mobile import bundle_from_state, recipe_from_state
    from app.core.export import final_filters
    from app.core.targets import Pref, MOA_AVG
    from app.core.calibration import EarOffsets
    from tests.test_core import _fake_iem
    st = AppState()
    st.select_rig("5128", "IEM")
    st.profile_name = "레시피"
    assert recipe_from_state(st) is None                   # 측정이 없으면 필터만
    m = _fake_iem(st.df_curve)
    st.measurement_channels = [m + 0.2, m - 0.2]
    st.measurement = np.mean(np.vstack(st.measurement_channels), axis=0)
    st.run_fit()
    st.pref = Pref(st.pref.bass + 1.5, st.pref.treble, 0.0)
    st.ear.gains.update({"3.5k": -1.0, "8k": 2.0, "air": 1.0})
    b, _ = bundle_from_state(st)
    r = json.loads(json.dumps(b["recipe"], ensure_ascii=False))      # JSON 왕복
    assert r["version"] == 1 and len(r["measurement"]["channels"]) == 2 and len(r["target"]["curve"]) == len(GRID)
    dev = [Biquad(f["type"], f["fc"], f["gain"], f["q"], enabled=f.get("enabled", True)) for f in r["device_fit"]]
    baked = Pref(*MOA_AVG) if r["target"]["is_moa"] else Pref()
    p = Pref.from_dict(r["pref"])
    delta = Pref(round(p.bass - baked.bass, 2), round(p.treble - baked.treble, 2), round(p.mid - baked.mid, 2))
    ear = EarOffsets.from_dict(r["ear"]["gains"], r["ear"]["fc"])
    tr = p.treble - Pref.from_dict(r["target"]["preset"]).treble
    got = final_filters(dev, delta.filters(), ear.filters(treble_rel=tr))
    want = st.all_filters()
    assert [(f.kind, f.fc, f.gain, f.q) for f in got] == [(f.kind, f.fc, f.gain, f.q) for f in want]
    assert np.allclose(r["target"]["curve"], st.base_curve, atol=1e-4)
    assert r["df"] is not None and r["ear"]["off"] is False
    # 폰 → PC: recipe 가 오면 PC 프로필로 그대로 (불러오면 같은 최종 필터, 개인화·측정까지)
    from app.core.phone_link import profile_from_phone
    pp = profile_from_phone({"format": "ddalkkak-phone-preset", "version": 1, "name": "레시피 (폰)", "filters": [],
                             "balance": {"1k": 0.5}, "recipe": r})
    st2 = AppState()
    st2.apply_profile(pp)
    got2 = st2.all_filters()
    assert [(f.kind, round(f.fc, 2), round(f.gain, 2), round(f.q, 3)) for f in got2] ==         [(f.kind, round(f.fc, 2), round(f.gain, 2), round(f.q, 3)) for f in want]
    assert st2.ear.gains == st.ear.gains and st2.balance == {"1k": 0.5} and len(st2.measurement_channels) == 2


def test_loudness_offset():
    assert abs(loudness_offset_db([], 0.0)) < 1e-9
    assert abs(loudness_offset_db([], -6.0) + 6.0) < 1e-9
    # 넓게 +6 올리고 -6 프리앰프 → 거의 원래 음량
    assert abs(loudness_offset_db([Biquad("PK", 1000, 6, 0.1)], -6.0)) < 1.5
    # 2~5k 가 고역보다 더 크게 반영 (K-가중)
    lo = loudness_offset_db([Biquad("PK", 60, 6, 1.0)], 0.0)
    mid = loudness_offset_db([Biquad("PK", 3000, 6, 1.0)], 0.0)
    assert mid > lo > 0


def _get(port, path, token):
    r = urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                               headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(r, timeout=5) as resp:
            return resp.status, resp.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_server():
    b, w = _bundle({"1k": 1.0})
    link = pl.PhoneLink(lambda: (b, w), pc_name="PC")
    link.start(host="127.0.0.1", port=0)
    try:
        assert _get(link.port, "/v1/info", None)[0] == 401
        assert _get(link.port, "/v1/info", "wrong")[0] == 401
        code, body = _get(link.port, "/v1/info", link.token)
        assert code == 200 and json.loads(body)["pc_id"] == link.pc_id
        code, body = _get(link.port, f"/v1/bundle?t={link.token}", None)
        assert code == 200 and json.loads(body)["peq"] == b["peq"]
        code, body = _get(link.port, "/v1/ir/48000.wav", link.token)
        assert code == 200 and body == w[48000]
        assert _get(link.port, "/v1/ir/96000.wav", link.token)[0] == 404
        assert _get(link.port, "/v1/nothing", link.token)[0] == 404
        assert [e[2] for e in link.events] == ["bundle", "ir48000"]
        uri = link.uri()
        assert uri.startswith("ddeq://pair?v=1&") and f"id={link.pc_id}" in uri and f"p={link.port}" in uri
        if link.discovery_ok:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.settimeout(3)
            s.sendto(b"DDEQ_DISCOVER otherpc", ("127.0.0.1", pl.PORT_DISCOVERY))
            s.sendto(f"DDEQ_DISCOVER {link.pc_id}".encode(), ("127.0.0.1", pl.PORT_DISCOVERY))
            data, _ = s.recvfrom(100)
            assert data.decode() == f"DDEQ_HERE {link.pc_id} {link.port}", "다른 PC id 엔 답하지 않음"
            s.close()
    finally:
        link.stop()
    assert not link.running


def _post(port, path, token, obj):
    data = json.dumps(obj).encode("utf-8")
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method="POST",
                                 headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {token}"} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def test_upload_phone_preset():
    b, w = _bundle()
    link = pl.PhoneLink(lambda: (b, w), pc_name="PC")
    link.start(host="127.0.0.1", port=0, discovery=False)
    preset = {"format": pl.UPLOAD_FORMAT, "version": 1, "name": "IE200 (폰 수정)", "preamp": -3.0,
              "filters": [{"type": "PK", "fc": 3000, "gain": -3, "q": 1.4}, {"type": "XX", "fc": 1, "gain": 1, "q": 1}],
              "channels": {"L": {"preamp": -1.0, "filters": []}, "R": {"preamp": 0.0, "filters": []}}}
    try:
        assert _post(link.port, "/v1/upload", None, preset)[0] == 401
        assert _post(link.port, "/v1/upload", link.token, {"format": "x"})[0] == 400
        code, body = _post(link.port, "/v1/upload", link.token, preset)
        assert code == 200 and body["name"] == "IE200 (폰 수정)" and not body["overwritten"]
        assert _post(link.port, "/v1/upload", link.token, preset)[0] == 409, "같은 이름은 물어봄"
        code, body = _post(link.port, "/v1/upload?overwrite=1", link.token, preset)
        assert code == 200 and body["overwritten"]
        # 따로 폴더 없이 PC 프로필 폴더에 프로필로 (목록에 바로 보임)
        from app.core.profile import list_profiles, load_profile, profile_path, save_profile
        from app.core import paths as _paths
        assert profile_path("IE200 (폰 수정)") in list_profiles()
        p = load_profile(profile_path("IE200 (폰 수정)"))
        assert [(f.kind, f.fc, f.gain) for f in p.device_fit] == [("PK", 3000.0, -3.0)], "이상한 필터는 버림"
        # 덮어쓰기: PC 쪽 크로스피드 설정은 그대로, 필터만 왔으면 타겟도 그대로
        p.spatial = {"on": True, "room": False, "amount": 40}; p.target_name = "Harman 2025 MoA Average"
        save_profile(p)
        assert _post(link.port, "/v1/upload?overwrite=1", link.token, preset)[0] == 200
        p = load_profile(profile_path("IE200 (폰 수정)"))
        assert p.spatial["on"] and p.target_name == "Harman 2025 MoA Average"
        assert link.events[-1][2].startswith("upload:")
        # 예전 '폰에서 받은 프리셋' 폴더 → 프로필 폴더로 한 번 옮김 (같은 이름이 있으면 새 이름)
        old = _paths.user_dir() / "phone_presets"
        old.mkdir(exist_ok=True)
        (old / "IE200 (폰 수정).json").write_text(json.dumps(preset, ensure_ascii=False), encoding="utf-8")
        assert pl.migrate_phone_presets() == ["IE200 (폰 수정) (폰)"]
        assert not old.exists() and (_paths.user_dir() / "phone_presets_old").is_dir() and pl.migrate_phone_presets() == []
    finally:
        link.stop()


def test_pairing_persist_and_reset():
    a = pl.pairing()
    assert pl.pairing() == a, "저장된 값을 그대로"
    c = pl.pairing(reset=True)
    assert c["id"] != a["id"] and c["token"] != a["token"]


def test_scope_classify_and_convert():
    from app.core import engine_ctl, phone_scope as ps
    peq = "Preamp: -3 dB\nFilter 1: ON PK Fc 1000 Hz Gain -2.5 dB Q 1.4\nFilter 2: ON LSC Fc 105 Hz Gain 4 dB Q 0.7\n" \
          "Filter 3: OFF HP Fc 20 Hz\nChannel: all\n"
    assert ps.classify_preset_text(peq)[0] == ps.CONVERTIBLE
    w, why = ps.classify_preset_text("Convolution: brir.wav\nCopy: L=R\nFilter: ON HP Fc 30 Hz\nChannel: C\n")
    assert w == ps.PC_ONLY and "컨볼루션" in why and "채널 섞기" in why and "PK" in why and "L/R" in why, why
    assert ps.apo_peq_filters(peq) == [{"type": "PK", "fc": 1000.0, "gain": -2.5, "q": 1.4},
                                       {"type": "LSC", "fc": 105.0, "gain": 4.0, "q": 0.7}]
    name = ps.preset_to_profile("HD600 AutoEQ", peq)
    name2 = ps.preset_to_profile("HD600 AutoEQ", peq)
    assert name == "HD600 AutoEQ" and name2 == "HD600 AutoEQ (2)"
    from app.core.profile import load_profile, profile_path
    p = load_profile(profile_path(name))
    assert [(f.kind, f.fc, f.gain) for f in p.device_fit] == [("PK", 1000.0, -2.5), ("LSC", 105.0, 4.0)]
    try:
        ps.preset_to_profile("x", "VSTPlugin: Library a.vst3\n")
        raise AssertionError("VST 프리셋은 거부해야 함")
    except ValueError:
        pass
    # 엔진 설정 폴더 (예전 형식 → 체인으로 옮겨짐): 프리셋 2개(하나는 PEQ) · VST · 방 보정 (업믹스는 이제 없어서 빠짐)
    info = engine_ctl.EngineInfo(True, "C:\\x", str(TMP / "eng" / "config" / "config.txt"), 1)
    engine_ctl.write_profile("Preamp: -1 dB\n", True, info)
    for n, text in (("peq", peq), ("brir", "Convolution: brir.wav\n")):
        src = TMP / f"{n}.txt"
        src.write_text(text, "utf-8")
        r = engine_ctl.import_and_mark(src, info)
        engine_ctl.set_imported_enabled(r.folder.name, True, info)
    engine_ctl.save_plugins([engine_ctl.PluginEntry("XTC Plug", "C:\\x.vst3", "VST3"),
                             engine_ctl.PluginEntry("꺼둔 것", "C:\\y.vst3", "VST3", enabled=False)], info)
    (engine_ctl.config_path(info).parent / "speaker.json").write_text('{"enabled": true, "upmix": true, "correction": "single"}', "utf-8")
    blocks = ps.engine_blocks(info)
    got = {(b.kind, b.name): b.where for b in blocks}
    assert got[("profile", "지금 프로필")] == ps.PHONE
    assert got[("preset", "peq")] == ps.CONVERTIBLE and got[("preset", "brir")] == ps.PC_ONLY
    assert got[("vst", "XTC Plug")] == ps.PC_ONLY and ("vst", "꺼둔 것") not in got
    assert got[("room", "방 보정 · 유사 디락")] == ps.PC_ONLY and not any(k == "upmix" for k, _n in got)
    txt = ps.summary_text(blocks)
    assert "PC 에서만" in txt and "방 보정" in txt and "프로필로 옮기면" in txt
    # v2 블록: 크로스피드 · 리버브 블록 → '폰 앱에 내장' 한 줄, PEQ 블록 → PC 에서만
    from app.core import chains as _ch
    setup = _ch.load(info)
    setup.main_chain().blocks += [_ch.Block.new("crossfeed"), _ch.Block.new("reverb"),
                                  _ch.Block.new("peq", filters=[_ch.new_filter()])]
    _ch.save(setup, info)
    got2 = {(b.kind, b.where) for b in ps.engine_blocks(info)}
    assert ("crossfeed", ps.BUILTIN) in got2 and ("peq", ps.PC_ONLY) in got2 and ("reverb", ps.PC_ONLY) not in got2
    # /v1/info 에 실림
    b, w = _bundle()
    link = pl.PhoneLink(lambda: (b, w), pc_name="PC")
    link.scope = ps.info_payload(blocks)
    link.start(host="127.0.0.1", port=0, discovery=False)
    try:
        code, body = _get(link.port, "/v1/info", link.token)
        sc = json.loads(body)["scope"]
        assert code == 200 and {"kind": "vst", "name": "XTC Plug", "where": "pc", "why": "VST3 플러그인"} in sc
    finally:
        link.stop()


def test_upload_limits():
    """폰이 보낸 값이 터무니없으면 범위 안으로, 숫자가 아니면 거절. 파일 이름도 안전하게."""
    from app.core import profile, squig
    from app.core.phone_link import profile_from_phone
    r = {"version": 1, "target": {"rig": "5128"}, "device_fit": [{"type": "PK", "fc": 1000, "gain": 900, "q": 0.0001}]}
    p = profile_from_phone({"name": "x", "recipe": r})
    assert p.device_fit[0].gain == 30 and p.device_fit[0].q == 0.1
    r["device_fit"][0]["gain"] = float("nan")
    for bad in (lambda: profile_from_phone({"name": "x", "recipe": r}), lambda: squig.http_get("file:///C:/Windows/win.ini")):
        try:
            bad()
            raise AssertionError("거부해야 함")
        except ValueError:
            pass
    assert profile.safe_filename("CON") == "_CON" and profile.safe_filename("a\n..\\b") == "a_.._b"


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"OK   {name}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                import traceback
                traceback.print_exc()
                print(f"FAIL {name}: {e}")
    print("모두 통과" if not fails else f"{fails}개 실패")
    sys.exit(1 if fails else 0)
