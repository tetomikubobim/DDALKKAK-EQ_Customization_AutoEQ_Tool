"""장치별 처리 체인: 저장·옮기기·엔진 설정 (엔진으로 실제 읽어 봄)."""
import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(TMP / "cfg")

from app.core import chains, engine_ctl  # noqa: E402

CHECK = ROOT / "engine" / "out" / "DdkCheck.exe"
GUID = "{8e8788ea-b71d-4344-bcad-eeae48a60c06}"


def _info(name):
    return engine_ctl.EngineInfo(True, "C:\\x", str(TMP / name / "config" / "config.txt"), 1)


def _check(cfg: Path, guid: str, freqs=(1000,), rate=48000):
    out = subprocess.run([str(CHECK), str(cfg), "--guid", guid, "--rate", str(rate), "--response",
                          ",".join(str(f) for f in freqs)], capture_output=True).stdout.decode("utf-8", "replace")
    resp = {(int(a), int(b), float(c)): float(d) for _, a, b, c, d in
            (ln.split("\t") for ln in out.splitlines() if ln.startswith("response"))}
    return out, resp


def test_roundtrip_and_labels():
    s = chains.Setup()
    m = s.main_chain()
    m.blocks += [chains.Block.new("profile"), chains.Block.new("preamp", db=-2), chains.Block.new("filter", type="HPQ", fc=30, q=0.7)]
    s.chains.append(chains.Chain(GUID, "SMSL", True, [chains.Block.new("room")]))
    s2 = chains.Setup.from_json(s.to_json())
    # 예전 블록은 읽을 때 옮김: 프리앰프 → 기본 조정, 필터 → PEQ 1개 (id 그대로)
    b2 = s2.main_chain().blocks
    assert [b.kind for b in b2] == ["profile", "basic", "peq"] and b2[2].id == m.blocks[2].id
    assert s2.chain_for(GUID.upper()).name == "SMSL" and s2.chain_for(GUID).blocks[0].id == s.chains[1].blocks[0].id
    assert "Auto EQ" in b2[0].label() and b2[1].label() == "기본 조정 · 프리앰프 -2.0 dB" and b2[2].label() == "PEQ · 필터 1"
    f = b2[2].params["filters"][0]
    assert f["type"] == "HP" and f["fc"] == 30 and abs(f["q"] - 0.7) < 1e-9 and f["slope"] == "12"
    assert chains.peq_lines(f) == ["Filter: ON HPQ Fc 30 Hz Q 0.7"]
    assert chains.cycle_profile(s2, ["a", "b"]) == "a" and chains.cycle_profile(s2, ["a", "b"]) == "b"
    assert chains.cycle_profile(s2, ["a", "b"]) == chains.LIVE


def test_raw_compare_text():
    """'원음과 비교' 중의 chains.txt: 장치마다 EQ 와 같은 크기, 스템은 늦는 시간만, 블록은 없음."""
    from app.core import stems
    folder = TMP / "raw"
    folder.mkdir(exist_ok=True)
    peq = lambda g: chains.Block.new("peq", filters=[chains.new_filter(fc=1000, gain=g, q=0.5)])   # noqa: E731
    s = chains.Setup(chains=[chains.Chain(blocks=[peq(-6)]), chains.Chain(GUID, "SMSL", True, [peq(-6)])], limiter=True, raw_ab=True)
    s.chains[1].stems = {**stems.default(), "on": True}
    s.chains[1].stems[stems.KEYS[0]]["gain"] = -6.0
    t, notes = chains.raw_text(s, folder)
    m, d = (chains.match_db(s, c, folder) for c in s.chains)
    assert d < m < -0.5 and f"Preamp: {m:.2f} dB" in t and f"Preamp: {d - m:.2f} dB" in t and not notes
    assert "Filter" not in t and t.count("StemSplit:") == 1 and "Copy:" not in t and "Limiter:" in t, t
    s.chains = [chains.Chain(blocks=[chains.Block.new("basic", items=[chains.new_item("preamp", db=5)])])]
    assert abs(chains.match_db(s, s.chains[0], folder) - 5) < 0.01
    t, notes = chains.raw_text(s, folder)
    assert "Preamp: 0.00 dB" in t and notes and "5.0 dB" in notes[0], "올리지는 않음"
    # 엔진으로 잰 곡선이 있으면 그것으로
    from app.core.fr import GRID
    import numpy as np
    assert abs(chains.match_db(s, s.chains[0], folder, curves=(np.full(len(GRID), -3.0),) * 2) + 3) < 0.01
    s2 = chains.Setup.from_json(s.to_json())
    assert s2.raw_ab and s2.limiter


def test_migrate_old_settings():
    info = _info("old")
    engine_ctl.write_profile("Preamp: -1 dB\n", True, info)
    src = TMP / "spk.txt"
    src.write_text("Preamp: -2 dB\n", "utf-8")
    r = engine_ctl.import_and_mark(src, info)
    engine_ctl.set_imported_enabled(r.folder.name, True, info)
    engine_ctl.save_plugins([engine_ctl.PluginEntry("Plug", "C:\\p.vst3", "VST3", False, "QUJD", 2)], info, bypass=True)
    folder = engine_ctl.config_path(info).parent
    (folder / "speaker.json").write_text(json.dumps({"enabled": True, "device": GUID, "device_name": "SMSL",
                                                      "xtc": True, "xtc_strength": 0.5, "correction": "art"}), "utf-8")
    s = chains.load(info)
    kinds = [(b.kind, b.enabled) for b in s.main_chain().blocks]
    assert kinds == [("profile", True), ("preset", True), ("vst", False)], kinds
    assert s.vst_bypass and s.main_chain().blocks[2].params["layout"] == 2
    spk = s.chain_for(GUID)
    assert spk is not None and [b.kind for b in spk.blocks] == ["room"] and spk.blocks[0].params["correction"] == "art"
    # 없어진 블록 종류 (예전 XTC · 3D 업믹스) 가 저장돼 있으면 읽을 때 빠짐 (그룹 안도)
    old = json.dumps({"version": 1, "chains": [{"device": "", "blocks": [
        {"kind": "xtc", "params": {}}, {"kind": "preamp", "params": {"db": -1}},
        {"kind": "group", "params": {"name": "g"}, "children": [{"kind": "upmix", "params": {}}, {"kind": "filter"}]}]}]})
    s3 = chains.Setup.from_json(old)
    assert [b.kind for b in s3.main_chain().blocks] == ["basic", "group"]
    assert [b.kind for b in s3.main_chain().blocks[1].children] == ["peq"]
    # 채널 고르기 → 뒤 블록들의 적용 채널 (같은 단계에서 다음 채널 고르기까지, 그룹 안은 그룹 안에서만)
    old = json.dumps({"version": 1, "chains": [{"device": "", "blocks": [
        {"kind": "preamp", "params": {"db": -1}}, {"kind": "channel", "params": {"channels": "L"}},
        {"kind": "preamp", "params": {"db": -2}}, {"kind": "group", "params": {"name": "g"}, "children": [
            {"kind": "preamp", "params": {"db": -3}}, {"kind": "channel", "params": {"channels": "R"}},
            {"kind": "preamp", "params": {"db": -4}}]},
        {"kind": "preamp", "params": {"db": -5}}, {"kind": "channel", "params": {"channels": "R"}},
        {"kind": "channel", "params": {"channels": "all"}}, {"kind": "preamp", "params": {"db": -6}}]}]})
    bl = chains.Setup.from_json(old).main_chain().blocks
    assert [(b.kind, b.params.get("ch", "")) for b in bl] == [("basic", ""), ("basic", "L"), ("group", ""), ("basic", ""),
                                                             ("basic", "")]
    assert [x.params["ch"] for x in bl[2].children] == ["", "R"]


def test_engine_reads_chains():
    if not CHECK.is_file():
        print("  (DdkCheck 없음 — 건너뜀)")
        return
    info = _info("eng")
    engine_ctl.write_profile("Preamp: -6.0206 dB\n", True, info)      # 실시간 프로필 = -6 dB
    s = chains.Setup()
    m = s.main_chain()
    m.blocks += [chains.Block.new("profile"), chains.Block.new("basic", items=[chains.new_item("preamp", db=-6.0206)], ch="R")]
    off = chains.Block.new("basic", items=[chains.new_item("preamp", db=-40)])
    off.enabled = False
    m.blocks.append(off)
    s.chains.append(chains.Chain(GUID, "SMSL", True, [chains.Block.new("basic", items=[chains.new_item("preamp", db=-3)])]))
    text, notes = chains.save(s, info)
    cfg = engine_ctl.config_path(info)
    assert "Include: chains.txt" in cfg.read_text("utf-8") and engine_ctl.is_enabled(info)
    assert "Device: all" in text and f"Device: {GUID}" in text and "(off) 기본 조정 · 프리앰프 -40.0 dB" in text
    out, r = _check(cfg, "{00000000-0000-0000-0000-000000000000}")
    assert "errors=0" in out, out
    assert abs(r[(0, 0, 1000.0)] + 6.02) < 0.01 and abs(r[(1, 1, 1000.0)] + 12.04) < 0.01, r
    out, r = _check(cfg, GUID)
    assert abs(r[(0, 0, 1000.0)] + 9.02) < 0.01 and abs(r[(1, 1, 1000.0)] + 15.04) < 0.01, "장치 체인은 모든 장치 체인 뒤에 더해짐 (채널은 다시 all)"
    # 끄기 → 원음
    s.enabled = False
    chains.save(s, info)
    assert not engine_ctl.is_enabled(info)
    out, r = _check(cfg, GUID)
    assert abs(r[(0, 0, 1000.0)]) < 0.01


def test_room_named_profile_blocks():
    if not CHECK.is_file():
        return
    info = _info("dsp")
    folder = engine_ctl.config_path(info).parent
    s = chains.Setup()
    s.main_chain().blocks.append(chains.Block.new("profile", profile="내 헤드폰"))
    x = chains.Block.new("room", correction="art")
    s.chains.append(chains.Chain(GUID, "SMSL", True, [x]))
    calls = []

    def ptext(name):
        calls.append(name)
        return "Preamp: -1 dB\n"
    text, notes = chains.save(s, info, profile_text=ptext)
    assert calls == ["내 헤드폰"] and (folder / "profiles" / "내 헤드폰.txt").is_file()
    assert any("측정하지 않았어요" in n for n in notes) and "MultiConvolution:" not in text
    out, _r = _check(engine_ctl.config_path(info), GUID)
    assert "errors=0" in out, out
    # 방 보정: 측정이 있으면 샘플레이트마다 필터가 생김 · 같은 값이면 다시 안 만듦, 바꾸면 다시 · 지우면 치움
    from app.core import speaker
    from tests import roomsim
    (folder / speaker.SPEAKER_DIR).mkdir(parents=True, exist_ok=True)
    roomsim.measurement(48000).save(folder / speaker.SPEAKER_DIR / speaker.MEAS_FILE)
    text, notes = chains.save(s, info, profile_text=ptext)
    assert text.count("MultiConvolution:") == 4 and text.count("If: sampleRate ==") == 4, notes
    wav = next((folder / "chains" / x.id).glob("*48000*.wav"))
    t0 = wav.stat().st_mtime_ns
    chains.save(s, info, profile_text=ptext)
    assert wav.stat().st_mtime_ns == t0
    for rate in (44100, 96000):
        out, _r = _check(engine_ctl.config_path(info), GUID, rate=rate)
        assert "errors=0" in out, out[:500]
    out, r = _check(engine_ctl.config_path(info), GUID, freqs=(100, 1000))
    assert "errors=0" in out and np.isfinite(list(r.values())).all(), out[:800]
    s.chains[1].blocks.remove(x)
    chains.save(s, info, profile_text=ptext)
    assert not (folder / "chains" / x.id).exists()


def test_convolution_import_and_preset_block():
    info = _info("conv")
    src = TMP / "ir.wav"
    from app.core.roomcorr import write_wav
    write_wav(src, np.array([[1.0, 0, 0], [0.5, 0, 0]]), 48000)
    rel = chains.import_convolution(src, info)
    assert rel == "convolution\\ir.wav" and chains.import_convolution(src, info) == rel
    p = TMP / "p.txt"
    p.write_text("Preamp: -2 dB\n", "utf-8")
    r = engine_ctl.import_and_mark(p, info)
    s = chains.Setup()
    s.main_chain().blocks += [chains.Block.new("convolution", file=rel), chains.Block.new("preset", name=r.name),
                              chains.Block.new("preset", name="없는 것"), chains.Block.new("text", text="Preamp: -1 dB")]
    text, notes = chains.save(s, info)
    assert f'Convolution: "{rel}"' in text and f"Include: imported\\{r.name}\\p.txt" in text and any("없는 것" in n for n in notes)
    if CHECK.is_file():
        out, rr = _check(engine_ctl.config_path(info), GUID)
        assert "errors=0" in out and abs(rr[(0, 0, 1000.0)] + 3.0) < 0.01, out


def test_graph_matches_engine():
    """그래프 계산(apo_response) 이 엔진과 같은 값을 내는지 — 필터 종류마다."""
    from app.core import apo_response as ar
    d = TMP / "graph"
    d.mkdir()
    (d / "sub.txt").write_text("Filter: ON HSC Fc 8000 Hz Gain -3 dB Q 0.7\n", "utf-8")
    text = ("Preamp: -2.5 dB\nFilter 1: ON PK Fc 1000 Hz Gain 5 dB Q 1.4\nFilter 2: ON LSC Fc 105 Hz Gain 4 dB Q 0.71\nFilter3: ON PK Fc 40 Hz Gain 9 dB Q 1\n"
            "Filter: ON LP Fc 18000 Hz\nFilter: ON HPQ Fc 30 Hz Q 0.9\nFilter: ON NO Fc 3000 Hz Q 8\n"
            "Filter: OFF PK Fc 500 Hz Gain 9 dB Q 1\nInclude: sub.txt\nChannel: R\nFilter: ON PK Fc 200 Hz Gain -6 dB Q 2\n"
            "GraphicEQ: 20 0; 2000 0; 4000 3; 20000 3\nChannel: all\nCopy: L=R\n")
    (d / "config.txt").write_text(text, "utf-8")
    freqs = (40, 105, 200, 1000, 2900, 6000, 12000)
    r = ar.evaluate(text, np.array(freqs, float), d)
    assert r.skipped == ["채널 섞기"] and r.preamp == {"L": -2.5, "R": -2.5}
    if not CHECK.is_file():
        return
    text_no_copy = text.replace("Copy: L=R\n", "")
    (d / "config.txt").write_text(text_no_copy, "utf-8")
    out, resp = _check(d / "config.txt", GUID, freqs)
    assert "errors=0" in out, out
    for i, f in enumerate(freqs):
        for ch, side in ((0, "L"), (1, "R")):
            want = resp[(ch, ch, float(f))]
            assert abs(r.db[side][i] - want) < 0.05, (f, side, r.db[side][i], want)


def test_loudness_and_dither():
    """라우드니스 보정 블록 · 디더: 저장/읽기 · 엔진이 오류 없이 읽음 · 볼륨을 낮추면 저음이 덜 줄어듦 · 디더는 맨 끝."""
    from app.core import apo_response as ar
    from app.core.fr import GRID
    s = chains.Setup(dither=16, dither_hp=True)
    s.main_chain().blocks += [chains.Block.new("loudness", ref_db=-10.0)]
    s = chains.Setup.from_json(s.to_json())
    assert (s.dither, s.dither_hp) == (16, True) and s.main_chain().blocks[0].label() == "라우드니스 보정 · 100%"
    assert chains.Setup.from_json(s.to_json().replace('"dither": 16', '"dither": 7')).dither == 0
    d = TMP / "loud"
    d.mkdir()
    text, _n = chains.build_text(s, d)
    assert "LoudnessCorrection: State 1 ReferenceLevel 75 ReferenceOffset -10.00 Attenuation 1" in text
    assert text.rstrip().endswith("Dither: Bits 16 HighPass") and "Limiter" not in text
    s.limiter = True
    assert chains.Setup.from_json(s.to_json()).limiter and not chains.Setup.from_json("{}").limiter
    text, _n = chains.build_text(s, d)
    assert text.index("Limiter: Ceiling -0.1") < text.index("Dither:")
    r = chains.chain_response(s, s.main_chain(), GRID, d)
    assert r.skipped == ["라우드니스 보정"]                                     # 그래프는 엔진으로 잼
    s.dither = 0
    text, _n = chains.build_text(s, d)
    assert "Dither" not in text
    if not CHECK.is_file():
        return
    (d / "config.txt").write_text(text, "utf-8")
    at = lambda db, f: float(np.interp(f, GRID, db["L"]))
    flat, err = ar.engine_response(d / "config.txt", GRID, "", 2, exe=CHECK, volume=-10)
    assert not err and abs(at(flat, 50)) < 0.1 and abs(at(flat, 1000)) < 0.1
    low, err = ar.engine_response(d / "config.txt", GRID, "", 2, exe=CHECK, volume=-25)
    assert not err and at(low, 50) - at(low, 1000) > 6 and max(low["L"]) < 0.1


def test_vital():
    """딸깍 인핸서: 설정 줄 · 파이썬 응답 = 엔진 · 음량 맞춤 · 바이패스 · 자동 프리앰프."""
    import numpy as np
    from app.core import vital, vital_tables as tables
    from app.core.fr import GRID
    assert chains.DSP_KINDS == ("level", "vital", "deepbass", "virtualbass", "tube", "deesser", "crossfeed", "reverb", "loudness")
    b = chains.Block.new("vital")
    assert vital.line(b.params).startswith("VitalDSP: Process 40 Bass -12 BassComp 0 MidHi 2000 LCFreq 8000 LCGain 0 ")
    # 항목마다 끄기: 값은 남고 엔진에는 0 으로
    full = {**vital.DEFAULTS, "bass": 40, "bass_comp": 30, "lc_gain": 20, "expander": 10, "drive": 40}
    part = {**full, "bass_on": 0, "lc_on": 0, "harmonics_on": 0}
    assert " Bass 0 BassOn 0 BassComp 0 " in vital.line(part) and " LCGain 0 Expander 10 Drive 0 Harmonics 0 " in vital.line(part) and part["bass"] == 40
    assert vital.clean(part)["bass"] == 40 and vital.trim_db(part) == vital.trim_db({**vital.DEFAULTS, "bass_on": 0, "expander": 10})
    assert vital.line({k: v for k, v in full.items() if k not in ("bass_on", "lc_on", "expander_on", "harmonics_on")}) == vital.line(full), "예전 설정은 다 켜진 것"
    off = {**vital.DEFAULTS, "mid_hi_on": 0, "bass_on": 0, "process": 100}
    assert " MidHiOn 0 " in vital.line(off) and vital.trim_db(off) == 0
    # Drive: 필터로 들어가는 크기 dB (원본 -20.7 ~ +5.6). Bass · Mid-Hi 가 한꺼번에 진해지고, 걸 것이 없으면 그대로
    assert " Drive 3.642 Harmonics 1 " in vital.line(full) and [round(vital.drive_db(x), 1) for x in (-100, -50, 0, 50, 100)] == [-20.7, -10.6, 0, 4.4, 5.6]
    f3 = np.array([57.0, 1000, 10000])
    deep = {**vital.DEFAULTS, "process": 80, "bass": -60}
    lo, mid, hi = (vital.response({**deep, "drive": x}, f3) for x in (-100, 0, 100))
    assert np.allclose(hi - mid, mid - lo) and np.abs(mid - lo).min() > 0.1, "더하는 양에 그대로 곱해짐 (0.0925 · 1 · 1.9075 배)"
    assert np.allclose(vital.response({**deep, "drive": 100, "harmonics_on": 0}, f3), mid) and np.allclose(vital.response({"process": 0, "drive": 100}, f3), 1)
    # Split Bass: Bass 대신 Soft · Tight 를 따로, Drive 는 Soft 단에만, Bass 를 끄면 나누기도 꺼짐
    sp = {**full, "split": 1, "soft": 70, "tight": 30, "drive": 0}
    assert " Bass 30 BassComp 30 " in vital.line(sp) and " Split 1 Soft 70 " in vital.line(sp) and "Split" not in vital.line(full) + vital.line({**sp, "bass_on": 0})
    assert vital.live(vital.live(sp)) == vital.live(sp) and vital.live({**sp, "bass_on": 0})["bass"] == 0 and vital.clean(sp)["bass"] == 40
    one = vital.response({**sp, "tight": 30, "process": 0, "lc_gain": 0}, f3)
    rear = vital.response({**sp, "split": 0, "bass": 30}, f3)
    assert np.allclose(vital.response(sp, f3)[1:], (one * rear)[1:], rtol=0.01)          # 57 Hz 는 입력단 고역통과가 두 번 들어가서 뺌
    soft = [vital.response({**sp, "drive": x}, f3) / rear for x in (-100, 0, 100)]
    assert np.allclose(soft[2] - soft[1], soft[1] - soft[0]) and np.abs(soft[1] - soft[0]).min() > 0.02
    assert vital.bass_up_db({**sp, "process": 0}) > 5
    old = {**{k: v for k, v in full.items() if k not in ("drive", "rev")}, "harmonics": 20}
    assert vital.upgrade({"harmonics": 20}) == {"drive": 0, "rev": vital.REV}, "예전 '배음'은 옮길 자리가 없음 → 가운데"
    assert vital.upgrade({"drive": 40, "bass": -12, "rev": 3}) == {"drive": 0, "bass": -12, "rev": vital.REV}
    j = chains.Setup(chains=[chains.Chain(blocks=[chains.Block("vital", dict(old))])]).to_json()
    p = chains.Setup.from_json(j).chains[0].blocks[0].params
    assert p["drive"] == 0 and "harmonics" not in p and set(p) - {"ch"} == set(vital.DEFAULTS)
    # 예전 눈금은 읽을 때 한 번만 옮김: 1판의 Bass 0 (원래 저음이던 것) → 2판 Soft 30 → 지금 Soft 12
    up = lambda **k: vital.upgrade(k).get("bass")     # noqa: E731
    assert [up(bass=x) for x in (-100, 0, 100)] == [-100, vital.BASS_FLAT, 100] and [up(bass=x, rev=2) for x in (-100, -30, 100)] == [-100, vital.BASS_FLAT, 100]
    assert p["bass"] == up(bass=40) == up(bass=44, rev=2) and up() is None and up(bass="x") is None
    again = chains.Setup.from_json(chains.Setup.from_json(j).to_json()).chains[0].blocks[0].params
    now = {"bass": 0, "process": 50, "bass_comp": 20, "drive": 40, "rev": vital.REV}
    assert again == p and vital.upgrade(now) == now and vital.upgrade({**now, "rev": vital.REV + 1}) == {**now, "rev": vital.REV + 1} and vital.clean({"bass": 0})["bass"] == 0
    v2 = vital.upgrade({"process": 50, "bass": -30, "bass_comp": 20, "mid_hi": 2000, "lc_gain": 40, "expander": 30, "rev": 2})
    assert v2 == {"process": 37, "bass": -12, "bass_comp": 15, "mid_hi": 1600, "lc_gain": 74, "expander": 51, "drive": 0, "rev": vital.REV}, v2
    # 세기 셋은 크기가 같은 자리로: 예전엔 중역을 줄인 만큼(1 - 0.72·Process) 나눠야 지금과 같은 크기
    amount = lambda old: 0.72 * old / 100 / (1 - 0.72 * old / 100)     # noqa: E731
    for old in (0, 20, 50, 80, 100):
        new = 1.927 * vital._curve(tables.PROCESS, vital.upgrade({"process": old, "rev": 2})["process"])
        assert abs(new - min(amount(old), 1.927)) < 0.08, (old, new)
    assert vital._curve(tables.WIDE, v2["expander"]) - 0.65 * 0.3 < 0.005 and vital.upgrade({"lc_gain": 0, "rev": 2})["lc_gain"] == 0
    # 원본처럼: 가운데는 57 Hz 가 파이고 Soft 12 가 원래 저음에 가까움, Tight 를 약하게 걸면 50 Hz 가 파임. Bass 를 끄면 저음은 중역과 같음
    low = lambda f, **k: vital.response_db({**vital.DEFAULTS, **k}, np.array([f, 500.0]))     # noqa: E731
    rel = lambda f, **k: float(np.subtract(*low(f, **k)))     # noqa: E731
    assert -6 < rel(57, bass=0) < -3 and abs(rel(57)) < 1 and abs(rel(35)) < 1 and rel(50, bass=20) < -9, rel(57)
    assert rel(57, bass=-100, process=100) > 16 and rel(57, bass=100, process=100) > 10 and abs(rel(57, bass_on=0)) < 0.2
    assert abs(vital.bass_up_db(vital.DEFAULTS)) < 1 and vital.bass_up_db({**vital.DEFAULTS, "bass": -80}) > 8
    lc = vital.response_db({**vital.DEFAULTS, "process": 0, "lc_gain": 80, "lc_freq": 2600}, np.array([100.0, 15000.0]))
    assert abs(lc[0]) < 0.1 and abs(lc[1] - 5) < 0.3, lc
    assert vital.clean({"process": "x", "bass": 999, "mid_hi": float("nan")})["bass"] == 100
    assert vital.trim_db({**vital.DEFAULTS, "process": 0, "lc_gain": 0}) == 0
    deep = {**vital.DEFAULTS, "process": 100, "bass": -100}
    assert vital.trim_db(deep) < vital.trim_db({**deep, "bass": vital.BASS_FLAT}) - 5
    # 저음 컴프레서가 눌러 줄 만큼은 음량 맞춤에서 덜 내림 (안 그러면 켰을 때 작아짐), 자동 프리앰프도 눌린 저음 기준
    trims = [vital.trim_db({**deep, "bass_comp": c}) for c in (0, 20, 50, 100)]
    assert trims == sorted(trims) and trims[2] > trims[0] + 4
    assert abs(vital.trim_db({**deep, "bass": 0, "bass_comp": 100}) - vital.trim_db({**deep, "bass": 0})) < 0.5, "Bass 가운데는 누를 것이 거의 없음"
    pres = [chains.auto_preamp_db(chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("vital", **{**deep, "bass_comp": c})])]), Path("."))
            for c in (0, 50, 100)]
    assert pres[1] > pres[0] - 5 and pres[2] > -8, pres
    info = _info("vital")
    folder = chains.folder_of(info)
    folder.mkdir(parents=True, exist_ok=True)
    exe = engine_ctl.check_exe()
    for p in ({}, {"process": 100, "bass": -80, "mid_hi_on": 0}, {"process": 100, "bass": 100, "mid_hi": 1000.0}, {"process": 80, "bass": -90, "lc_gain": 100, "lc_freq": 2000.0},
              {"process": 100, "bass": 0, "mid_hi": 22000.0, "drive": 100, "bass_comp": 100}, {"process": 20, "bass": 60, "mid_hi": 8000.0}):
        s = chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("vital", **p)])])
        text, notes = chains.build_text(s, folder)
        assert "VitalDSP:" in text and not notes
        r = chains.chain_response(s, s.main_chain(), GRID, folder)
        if exe is not None:
            f = folder / "v.txt"
            f.write_text(text, "utf-8")
            _out, resp = _check(f, GUID, [f"{x:.6g}" for x in GRID[::4]])      # 저음 골이 좁아서 FFT 눈금 말고 그 주파수에서 바로 잼
            got = [v for (a, b, _f), v in resp.items() if a == b == 0]
            assert len(got) == len(GRID[::4]) and np.max(np.abs(got - r.db["L"][::4])) < 0.01, (p, np.abs(got - r.db["L"][::4]).max())
        pre = chains.auto_preamp_db(s, folder)
        more = -pre - max(0.0, float(np.max(r.db["L"])))           # 컴프레서가 저음을 누르면 20 kHz 쪽은 조금 커지기도 함 (원본도 그럼)
        assert abs(more) < 0.02 or p.get("bass_comp") and 0 < more < 1, (p, more)
        s.vst_bypass = True                                        # VST/DSP 바이패스
        assert "VitalDSP:" not in chains.build_text(s, folder)[0] and chains.auto_preamp_db(s, folder) == 0
    s = chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("vital", expander=100)])])
    wide = chains.auto_preamp_db(s, folder)
    s.main_chain().blocks[0].params["expander"] = 0
    assert abs(wide - chains.auto_preamp_db(s, folder) + 20 * np.log10(1.625)) < 0.02
    # 표는 vital_tables.py 하나로: 엔진 머리 파일이 지금 표로 만든 것인지
    made = runpy.run_path(str(ROOT / "tools" / "make_vital_tables.py"))["header"]()
    assert (ROOT / "engine" / "core" / "VitalTables.h").read_text("utf-8") == made, "표를 바꿨으면 tools/make_vital_tables.py 를 돌릴 것"


def test_backup_and_rescue():
    """바꾸기 전 설정을 백업 · 깨진 chains.json 은 남겨 두고 마지막 저장본으로 · 백업도 없으면 처음 상태 (알림)."""
    import shutil
    from app.core import setup_backup as sb
    shutil.rmtree(sb.folder(), ignore_errors=True)
    info = _info("bak")
    p = chains.folder_of(info) / chains.CHAINS_JSON
    N = lambda g: chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("peq", filters=[chains.new_filter(fc=100, gain=g)])])])
    gain = lambda s: s.main_chain().blocks[0].params["filters"][0]["gain"]
    assert not chains.load(info).rescued and not sb.folder().exists(), "처음 (파일 없음) 은 조용히"
    chains.save(N(1), info)
    assert not sb.snapshots(p.parent)
    chains.save(N(2), info)
    chains.save(N(3), info)
    snaps = sb.snapshots(p.parent)
    assert len(snaps) == 1 and snaps[0].blocks == 1 and gain(chains.parse(snaps[0].path.read_text("utf-8"), p.parent)) == 1, "10분에 하나"
    for bad in (b"", b"\0" * 500, b'{"chains": [{"dev', b"[1]", b"{}", b"\xff\xfe"):
        p.write_bytes(bad)
        s = chains.load(info)
        assert gain(s) == 3 and "되살렸어요" in s.rescued and p.read_bytes() == bad, bad
        assert "rescued" not in s.to_json() and not chains.Setup().rescued
    assert len(list(sb.folder().glob("chains.broken-*"))) >= 1
    (sb.folder() / sb.LAST).write_bytes(b"x")
    assert gain(chains.load(info)) == 1, "마지막 저장본도 깨졌으면 날짜 백업"
    chains.save(N(4), info)
    assert gain(chains.load(info)) == 4 and not chains.load(info).rescued
    shutil.rmtree(sb.folder())
    p.write_bytes(b"x")
    s = chains.load(info)
    assert "처음 상태" in s.rescued and [b.kind for b in s.main_chain().blocks] == ["profile"]
    # 오래된 것 정리: 최근 10개 + 하루에 하나씩 14일
    import time
    now = time.time()
    for h in range(0, 24 * 30, 3):
        sb._write(sb.folder() / f"chains-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now - h * 3600))}.json", b"{}")
    sb.prune()
    left = [t for t, _p in sb._files()]
    assert 22 <= len(left) <= 25 and min(left) > now - 15 * 86400, len(left)
    shutil.rmtree(sb.folder())


def test_auto_preamp_per_device():
    """자동 프리앰프: 장치마다 따로 (엔진으로 재도 장치마다 딱 0 dB) · C · LFE · 서라운드도 봄 · 수동이면 모두 같은 값."""
    peq = lambda fc, g, ch="": chains.Block.new("peq", ch=ch, filters=[chains.new_filter(fc=fc, gain=g, q=1.0)])
    G2 = "{11111111-b71d-4344-bcad-eeae48a60c06}"
    s = chains.Setup(preamp_auto=True, chains=[chains.Chain(blocks=[peq(1000, 3)]), chains.Chain(GUID, "헤드폰", True, [peq(60, 9)]),
                                               chains.Chain(G2, "스피커", True, [peq(1000, -6)])])
    d = TMP / "autopre"
    d.mkdir()
    chains.set_auto_preamp(s, d)
    assert abs(s.preamp_db + 3) < 0.05 and abs(s.preamp_dev[GUID] + 9) < 0.2 and s.preamp_dev[G2] > -0.2, (s.preamp_db, s.preamp_dev)
    assert s.preamp_for(s.chains[1]) == s.preamp_dev[GUID] and s.preamp_for(None) == s.preamp_for(s.chains[0]) == s.preamp_db
    s2 = chains.Setup.from_json(s.to_json())
    assert s2 == s
    text, _n = chains.build_text(s, d)
    (d / "c.txt").write_text(text, "utf-8")
    if CHECK.is_file():
        for guid, f in ((GUID, 60), (G2, 100), ("{22222222-0000-0000-0000-000000000000}", 1000)):
            _o, resp = _check(d / "c.txt", guid, (f,))
            assert abs(resp[(0, 0, float(f))]) < 0.35, (guid, resp)
    s.preamp_auto = False
    assert s.preamp_for(s.chains[1]) == s.preamp_db and "auto preamp for" not in chains.build_text(s, d)[0]
    # 채널: 스테레오면 C 는 없는 것, 5.1 은 RL = SL (두 번 걸림), 모르면 크게 봄
    m = chains.Setup(chains=[chains.Chain(blocks=[peq(1000, 6, "C"), peq(1000, 4, "RL RR"), peq(1000, 4, "SL SR")])])
    pre = lambda *n: round(chains.auto_preamp_db(m, d, channels=n), 1)
    assert pre(2) == 0 and pre(6) == -8 and pre(8) == -6 and pre(0) == -8 and pre(2, 8) == -6, [pre(x) for x in (2, 6, 8, 0)]
    if CHECK.is_file():
        (d / "m.txt").write_text(chains.build_text(m, d)[0], "utf-8")
        out = subprocess.run([str(CHECK), str(d / "m.txt"), "--guid", GUID, "--rate", "48000", "--channels", "6", "--mask", "0x3F", "--response", "1000"],
                             capture_output=True).stdout.decode("utf-8", "replace")
        got = {ln.split("\t")[2]: float(ln.split("\t")[4]) for ln in out.splitlines() if ln.startswith("response") and ln.split("\t")[1] == ln.split("\t")[2]}
        assert abs(max(got.values()) - 8) < 0.1, got


def test_auto_preamp_convolution():
    """자동 프리앰프가 컨볼루션 · 채널 섞기까지 봄 (블록 · 가져온 프리셋 · 파일 통째 프리셋) · 넘는 게 없으면 안 내림."""
    if not CHECK.is_file():
        return
    from app.core.roomcorr import write_wav
    info = _info("preconv")
    d = chains.folder_of(info)
    d.mkdir(parents=True)
    src = TMP / "preconv_src"
    src.mkdir()
    write_wav(src / "loud.wav", np.array([[2.0, 0.0, 0.0], [0.5, 0.0, 0.0]]), 48000)       # 왼쪽 +6.02 · 오른쪽 -6.02
    write_wav(src / "quiet.wav", np.array([[0.5, 0.0, 0.0]] * 2), 48000)
    N = chains.Block.new
    peq = lambda g, ch="": N("peq", ch=ch, filters=[chains.new_filter(fc=1000, gain=g, q=1.0)])
    loud, quiet = (chains.import_convolution(src / n, info) for n in ("loud.wav", "quiet.wav"))

    def pre(*blocks, dev=False):
        c = chains.Chain(GUID, "d", True, list(blocks)) if dev else chains.Chain(blocks=list(blocks))
        s = chains.Setup(preamp_auto=True, chains=[chains.Chain(), c] if dev else [c])
        chains.set_auto_preamp(s, d, channels={GUID: 2})
        return s.preamp_for(c)
    near = lambda a, b: abs(a - b) < 0.1                                                  # noqa: E731
    assert near(pre(N("convolution", file=loud)), -6.02) and near(pre(N("convolution", file=loud), dev=True), -6.02)
    assert pre(N("convolution", file=quiet)) == 0
    assert near(pre(N("convolution", file=quiet), peq(9)), -(9 - 6.02)), "줄인 만큼은 덜 내림"
    assert near(pre(N("convolution", file=loud), peq(9, "R")), -6.02), "귀마다 따로 더함"
    off = N("convolution", file=loud)
    off.enabled = False
    assert pre(off) == 0
    assert near(pre(N("basic", items=[chains.new_item("copy", expr="L=L+R R=R")])), -6.02), "모노 소리가 두 배"
    # 프리셋: 블록으로 펼친 것 = 파일 통째 (Include)
    (src / "p.txt").write_text("Preamp: -2 dB\nConvolution: loud.wav\nFilter: ON PK Fc 1000 Hz Gain 3 dB Q 1\n", "utf-8")
    r = engine_ctl.import_and_mark(src / "p.txt", info)
    g = N("group", name="p", source=r.name)
    g.children = chains.expand_preset((r.folder / "p.txt").read_text("utf-8"), f"imported\\{r.name}\\")
    assert near(pre(g), -7.02) and near(pre(N("preset", name=r.name)), -7.02), (pre(g), pre(N("preset", name=r.name)))
    # 크로스피드는 스스로 내려 두므로 거의 그대로 · 리버브는 조금만
    assert pre(N("crossfeed")) > -0.6 and -6 < pre(N("crossfeed"), N("reverb")) <= 0, (pre(N("crossfeed")), pre(N("crossfeed"), N("reverb")))
    # 5.1 · 7.1: 채널마다 그 채널에 걸리는 WAV 로 (C · RL 만 커도 앎), 그래프도 채널 이름을 앎
    write_wav(src / "six.wav", np.array([[g, 0.0, 0.0] for g in (1, 1, 1, 1, 4.0, 1)]), 48000)      # 다섯째(RL)만 +12.04
    six = chains.import_convolution(src / "six.wav", info)
    at = lambda n, *bs: chains.auto_preamp_db(chains.Setup(chains=[chains.Chain(blocks=list(bs))]), d, channels=(n,))      # noqa: E731
    assert at(2, N("convolution", file=six)) == 0 and near(at(6, N("convolution", file=six)), -12.04) and near(at(8, N("convolution", file=six)), -12.04)
    for ch, n, want in (("C", 6, -6.02), ("C", 2, 0), ("RL RR", 6, -6.02), ("SL", 8, -6.02), ("R", 8, -6.02)):
        assert near(at(n, N("convolution", file=loud, ch=ch)), want), (ch, n, at(n, N("convolution", file=loud, ch=ch)))
    # WAV 내용이 바뀌면 다시 잼
    write_wav(d / loud, np.array([[4.0, 0.0, 0.0, 0.0]] * 2), 48000)
    assert near(pre(N("convolution", file=loud)), -12.04)


def test_convolution_multichannel():
    """컨볼루션: WAV 채널이 적용 채널에 차례로 (모자라면 돌아가며) — 스테레오 · 5.1 · 7.1, 채널끼리 안 섞임."""
    if not CHECK.is_file():
        return
    from concurrent.futures import ThreadPoolExecutor
    from app.core import apo_response as ar
    from app.core.roomcorr import write_wav
    d = TMP / "multich"
    d.mkdir()
    for wc in (1, 2, 6, 8):
        write_wav(d / f"w{wc}.wav", np.array([[10 ** (-(i + 1) / 20), 0.0, 0.0] for i in range(wc)]), 48000)      # 채널 i 는 -(i+1) dB

    def one(case):
        n, wc, ch = case
        s = chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("convolution", file=f"w{wc}.wav", ch=ch)])])
        cfg = d / f"c{n}_{wc}_{ch}.txt"
        cfg.write_text(chains.build_text(s, d)[0], "utf-8")
        out = subprocess.run([str(CHECK), str(cfg), "--rate", "48000", "--channels", str(n), "--mask", ar.MASKS[n], "--response", "1000"],
                             capture_output=True).stdout.decode("utf-8", "replace")
        return case, {(int(a), int(b)): float(v) for _, a, b, _f, v in (ln.split("\t") for ln in out.splitlines() if ln.startswith("response"))}
    cases = [(n, wc, ch) for n in (2, 6, 8) for wc, ch in ((1, ""), (2, ""), (6, ""), (8, ""), (2, "RL RR"), (1, "C"), (2, "R"))]
    with ThreadPoolExecutor(6) as ex:
        for (n, wc, ch), got in ex.map(one, cases):
            names = ar.LAYOUTS[n]
            sel = [c for c in names if not ch or c in ch.split()]
            for i, c in enumerate(names):
                want = -(sel.index(c) % wc + 1) if c in sel else 0
                assert abs(got[i, i] - want) < 0.01, (n, wc, ch, c, got[i, i], want)
            assert max(v for (a, b), v in got.items() if a != b) < -200


def test_convolution_note():
    """WAV 채널 수 ≠ 적용 채널 수일 때의 설명."""
    from app.core.roomcorr import write_wav
    d = TMP / "convnote"
    d.mkdir()
    for n in (1, 2, 4):
        write_wav(d / f"{n}.wav", np.full((n, 3), 0.1), 48000)
    note, five = lambda n, *c: chains.convolution_note(d / f"{n}.wav", list(c)), ("L", "R", "C", "LFE", "RL", "RR")
    assert note(2, "L", "R") == note(1, *five) == note(9, "L") == note(4, "L", "R", "RL", "RR") == ""
    assert "4채널" in note(4, "L", "R") and "앞의 2개만" in note(4, "L", "R")
    assert "C ← 1번" in note(2, *five) and "RR ← 2번" in note(2, *five)


def test_bad_preset_files():
    """깨진 프리셋: 이상한 숫자가 있는 줄은 그대로 '직접 쓰기'로 · 읽을 수 없는 파일은 알 수 있는 오류로 (폴더도 안 남김)."""
    bs = chains.expand_preset("Preamp: 1.2.3 dB\nFilter: ON PK Fc 1.2.3 Hz Gain 2 dB Q 1\nDelay: 1..2 ms\nFilter: ON PK Fc .5 Hz Gain -2. dB Q 1", "x\\")
    assert [b.kind for b in bs] == ["text", "peq"] and bs[0].params["text"].count("\n") == 2 and bs[1].params["filters"][0]["fc"] == 0.5
    info = _info("badpre")
    src = TMP / "badpre_src"
    src.mkdir()
    for name, text in (("a.yml", "filters: [\n"), ("b.yml", "- 1\n"), ("c.yml", ""), ("d.yml", "pipeline: 3\n")):
        (src / name).write_text(text, "utf-8")
        try:
            engine_ctl.import_and_mark(src / name, info)
            raise AssertionError(name)
        except ValueError as e:
            assert "CamillaDSP" in str(e)
    try:
        engine_ctl.import_and_mark(src / "gone.txt", info)
        raise AssertionError("gone")
    except OSError:
        pass
    assert not engine_ctl.list_imported_all(chains.folder_of(info)) and not (chains.folder_of(info) / "imported" / "gone").exists()


def test_dsp_blocks_at_tail():
    """크로스피드 · 리버브 · 라우드니스 보정은 체인 맨 끝에 정해진 차례로 (그룹 안의 것 · 두 번째 것은 그대로)."""
    N = chains.Block.new
    g = N("group", name="g")
    g.children = [N("crossfeed")]
    c = chains.Chain(blocks=[N("loudness"), g, N("reverb"), N("peq"), N("crossfeed"), N("reverb")])
    s = chains.Setup.from_json(chains.Setup(chains=[c]).to_json())
    top = s.main_chain().blocks
    assert [b.kind for b in top] == ["group", "peq", "reverb", "crossfeed", "reverb", "loudness"]
    assert top[0].children[0].kind == "crossfeed" and chains.dsp_blocks(s.main_chain())[0] is top[3]


def test_import_apo_loudness():
    """EqualizerAPO 라우드니스 줄: ReferenceLevel = 75 dB 가 되는 Windows 볼륨. 펼친 블록 = 엔진이 원래 줄을 읽은 것."""
    from app.core import apo_response as ar
    from app.core.fr import GRID
    line = "LoudnessCorrection: State 1 ReferenceLevel 4 ReferenceOffset 0 Attenuation 0.4"
    (b,) = chains.expand_preset(line, "x\\")
    assert b.kind == "loudness" and (b.params["ref_db"], b.params["phon"], b.params["amount"]) == (4.0, 75.0, 40) and b.enabled
    assert chains.expand_preset(line.replace("Offset 0", "Offset 3"), "x\\")[0].kind == "text"
    assert chains.expand_preset("LoudnessCorrection: State 1 ReferenceLevel 80 ReferenceOffset -9", "x\\")[0].kind == "text"
    if not CHECK.is_file():
        return
    d = TMP / "apo_loud"
    d.mkdir()
    (d / "a.txt").write_text(line, "utf-8")
    (d / "b.txt").write_text(chains.build_text(chains.Setup(chains=[chains.Chain(blocks=[b])]), d)[0], "utf-8")
    x, y = (ar.engine_response(d / n, GRID, "", 2, exe=CHECK, volume=-20)[0]["L"] for n in ("a.txt", "b.txt"))
    assert np.max(np.abs(x - y)) < 0.01 and x[np.argmin(abs(GRID - 50))] - x[np.argmin(abs(GRID - 1000))] > 3


def test_engine_measured_graph():
    """VST · 컨볼루션처럼 파이썬이 못 그리는 것은 엔진(DdkCheck --ir)으로 잼 — 필터만 있을 때 둘이 같아야 함."""
    from app.core import apo_response as ar
    from app.core.fr import GRID
    from app.core.roomcorr import write_wav
    if not CHECK.is_file():
        return
    d = TMP / "enggraph"
    d.mkdir()
    write_wav(d / "half.wav", np.array([[0.5, 0.0, 0.0], [0.25, 0.0, 0.0]]), 48000)
    text = "Preamp: -2 dB\nFilter 1: ON PK Fc 1000 Hz Gain 6 dB Q 1.4\nFilter 2: ON HSC Fc 8000 Hz Gain -4 dB Q 0.7\n"
    (d / "config.txt").write_text(text, "utf-8")
    db, err = ar.engine_response(d / "config.txt", GRID, "", 2, exe=CHECK)
    assert not err, err
    py = ar.evaluate(text, GRID)
    band = (GRID >= 30) & (GRID <= 18000)
    assert np.max(np.abs(db["L"][band] - py.db["L"][band])) < 0.1
    (d / "config.txt").write_text(text + 'Convolution: "half.wav"\n', "utf-8")
    db, err = ar.engine_response(d / "config.txt", GRID, "", 2, exe=CHECK)
    assert abs(np.median(db["L"][band] - py.db["L"][band]) - 20 * np.log10(0.5)) < 0.1
    assert abs(np.median(db["R"][band] - py.db["R"][band]) - 20 * np.log10(0.25)) < 0.1
    assert np.max(db["LR"]) < -100 and np.max(db["RL"]) < -100            # 섞는 게 없으면 반대쪽 경로도 없음
    (d / "config.txt").write_text("Copy: L=L+0.5*R R=R\n", "utf-8")       # 오른쪽 입력이 왼쪽 출력으로 -6 dB
    db, err = ar.engine_response(d / "config.txt", GRID, "", 2, exe=CHECK)
    assert abs(np.median(db["RL"][band]) - 20 * np.log10(0.5)) < 0.1 and np.max(db["LR"]) < -100
    db, err = ar.engine_response(d / "nothere.txt", GRID, "", 2, exe=CHECK)
    assert db is None or np.allclose(db["L"][band], 0, atol=0.01)


def test_group_blocks():
    """그룹: 끄면 안의 블록이 한꺼번에 빠짐 · 안은 '모든 채널'에서 시작하고 끝나면 돌아감 · 저장/읽기 · 그래프."""
    from app.core import apo_response as ar
    from app.core.fr import GRID
    d = TMP / "group"
    d.mkdir()
    spk = chains.Block.new("group", name="스피커")
    pre = lambda db, **kw: chains.Block.new("basic", items=[chains.new_item("preamp", db=db)], **kw)  # noqa: E731
    spk.children += [pre(-6.0, ch="L")]
    hp = chains.Block.new("group", name="헤드폰")
    hp.children += [chains.Block.new("peq", filters=[chains.new_filter(type="PK", fc=1000.0, gain=6.0, q=1.0)])]
    s = chains.Setup(chains=[chains.Chain(blocks=[spk, hp, pre(-1.0)])])
    s2 = chains.Setup.from_json(s.to_json())
    assert [b.kind for b in s2.chains[0].blocks] == ["group", "group", "basic"]
    assert [x.kind for x in s2.chains[0].blocks[0].children] == ["basic"]
    assert [b.kind for _c, b in s2.blocks()] == ["basic", "peq", "basic"]
    text, _ = chains.build_text(s, d)
    assert "Preamp: -6 dB" in text and "Filter" in text and "스피커  (1개)" in text
    assert text.index("Channel: L") < text.index("# [1] end of group") < text.index("Filter")
    r = chains.chain_response(s, s.chains[0], GRID, d)
    k = np.argmin(abs(GRID - 1000))
    assert abs(r.db["L"][k] - (6 - 6 - 1)) < 0.2 and abs(r.db["R"][k] - (6 - 1)) < 0.2   # -6 은 L 만, 그 뒤는 다시 양쪽
    spk.enabled = False
    text, _ = chains.build_text(s, d)
    assert "Preamp: -6 dB" not in text and "Channel: L" not in text and "(off) 스피커" in text
    assert [b.kind for _c, b in s.blocks(enabled_only=True)] == ["peq", "basic"]
    r = chains.chain_response(s, s.chains[0], GRID, d)
    assert abs(r.db["L"][k] - 5) < 0.2 and abs(r.db["R"][k] - 5) < 0.2
    hp.children[0].enabled = False
    text, _ = chains.build_text(s, d)
    assert "Filter" not in text and "(off) PEQ" in text
    spk.enabled, hp.children[0].enabled = True, True
    if CHECK.is_file():                                   # 엔진도 그대로 읽음
        text, _ = chains.build_text(s, d)
        (d / "config.txt").write_text(text, "utf-8")
        db, err = ar.engine_response(d / "config.txt", GRID, "", 2, exe=CHECK)
        assert not err and abs(db["L"][k] + 1) < 0.2 and abs(db["R"][k] - 5) < 0.2, (db["L"][k], db["R"][k])
    # 그룹 안 그룹 (예: 직접 만든 그룹 안에 가져온 프리셋): 저장 · 엔진 글 · 그래프 · 옮기기
    inner = chains.Block.new("group", name="secs", source="secs", ch="R")
    inner.children += [pre(-4.0), pre(-2.0, ch="L")]
    spk.children.append(inner)
    s3 = chains.Setup.from_json(s.to_json())
    assert [x.kind for x in s3.chains[0].blocks[0].children] == ["basic", "group"]
    assert len(s3.chains[0].blocks[0].children[1].children) == 2
    text, _ = chains.build_text(s, d)
    assert "#   [1.2] 프리셋 · secs" in text and "#     [1.2.1]" in text and "#   [1.2] end of group" in text
    seg = text[text.index("[1.2.1]"):text.index("[1.2] end")]
    assert "Channel: R\nPreamp: -4 dB" in seg and "Channel: L\nPreamp: -2 dB" in seg, seg
    r = chains.chain_response(s, s.chains[0], GRID, d)
    assert abs(r.db["L"][k] - (-6 - 2 + 6 - 1)) < 0.2 and abs(r.db["R"][k] - (-4 + 6 - 1)) < 0.2
    inner.enabled = False
    text, _ = chains.build_text(s, d)
    assert "#   [1.2] (off) 프리셋 · secs" in text and "#     [1.2.1] 기본 조정" in text and "Preamp: -4 dB" not in text
    inner.enabled = True
    c0 = s.chains[0]
    assert chains.find_parent(c0, inner.children[0]) == (inner.children, inner)
    assert not chains.move_to(c0, spk, inner, 0), "그룹을 자기 안 그룹으로는 못 옮김"
    assert chains.move_to(c0, inner, hp, 0) and hp.children[0] is inner and inner not in spk.children
    assert chains.move_to(c0, inner, None, 0) and c0.blocks[0] is inner


def test_new_blocks_engine():
    """PEQ(모든 종류·필터별 채널) · 기본 조정 · 그래픽 EQ · 크로스피드 · 리버브 → 엔진이 오류 없이 읽고, 그래프 = 엔진."""
    from app.core import apo_response as ar
    from app.core.fr import GRID
    info = _info("newblocks")
    folder = engine_ctl.config_path(info).parent
    nf = chains.new_filter
    peq = chains.Block.new("peq", filters=[
        nf(type="PK", fc=1000, gain=4, q=1.4), nf(type="LSC", fc=100, gain=3, q=0.7), nf(type="HSC", fc=8000, gain=-2, q=0.7),
        nf(type="HP", fc=25, slope="48"), nf(type="LP", fc=19000, slope="LR24"), nf(type="NO", fc=3000, q=8, ch="R"),
        nf(type="AP", fc=500, q=0.7), nf(type="AP1", fc=800), nf(type="BP", fc=2000, q=0.5, on=False)])
    basic = chains.Block.new("basic", items=[chains.new_item("preamp", db=-4), chains.new_item("delay", ms=1.5, ch="L"),
                                             chains.new_item("balance", db=2.0)])
    geq = chains.Block.new("geq", points=[[100, 0], [1000, 2], [10000, 2]])
    s = chains.Setup()
    s.main_chain().blocks += [peq, basic, geq]
    text, notes = chains.build_text(s, folder)
    assert text.count("Filter: ON HPQ") == 4 and text.count("Filter: ON LPQ") == 2 and "Order 1" in text and " BP " not in text
    assert "Channel: R\nFilter: ON NO" in text and "Delay: 1.5 ms" in text
    r = chains.chain_response(s, s.main_chain(), GRID, folder)
    k = np.argmin(abs(GRID - 1000))
    assert abs(r.db["R"][k] - r.db["L"][k] - 2.0) < 0.3          # 밸런스 +2 → 왼쪽만 -2
    if not CHECK.is_file():
        return
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "t.txt").write_text(text, "utf-8")
    db, err = ar.engine_response(folder / "t.txt", GRID, "", 2, exe=CHECK)
    band = (GRID >= 30) & (GRID <= 16000)
    assert not err and np.max(np.abs(db["L"][band] - r.db["L"][band])) < 0.1, np.max(np.abs(db["L"][band] - r.db["L"][band]))
    away = band & (np.abs(np.log2(GRID / 3000)) > 0.2)            # 노치 둘레는 엔진 쪽 IR 스무딩 때문에 비교 안 함
    assert np.max(np.abs(db["R"][away] - r.db["R"][away])) < 0.1
    # 크로스피드 · 리버브 (그래프는 건너뜀, 엔진은 오류 없이)
    s.main_chain().blocks += [chains.Block.new("crossfeed"), chains.Block.new("reverb", amount=40)]
    text, notes = chains.save(s, info)
    assert "Copy: XL=R XR=L" in text and text.count("Convolution:") == 2 * len(chains.RATES), notes
    for rate in (44100, 48000):
        out, rr = _check(engine_ctl.config_path(info), GUID, freqs=(1000,), rate=rate)
        assert "errors=0" in out, out[:600]
    assert rr[(0, 1, 1000.0)] > -60                                # 크로스피드 + 리버브 → 반대쪽으로도 감


def test_expand_preset_same_sound():
    """가져온 프리셋을 블록으로 펼쳐도 엔진 응답이 그대로 (L · R · 반대쪽으로 넘어가는 것까지)."""
    from app.core import apo_response as ar
    from app.core.fr import GRID
    info = _info("expand")
    src = TMP / "exp_src"
    src.mkdir()
    (src / "sub.txt").write_text("Filter: ON PK Fc 2000 Hz Gain -3 dB Q 2\n", "utf-8")
    (src / "p.txt").write_text(
        "Preamp: -3.25 dB\nFilter 1: ON PK Fc 1000.123 Hz Gain 4.5 dB Q 1.41421\nFilter 2: OFF PK Fc 50 Hz Gain 9 dB Q 1\n"
        "Channel: R\nFilter: ON HPQ Fc 40 Hz Q 0.6\nDelay: 0.5 ms\nChannel: L R\nCopy: L=0.8*L+0.2*R R=R\n"
        "Include: sub.txt\nIf: sampleRate == 48000\nFilter: ON PK Fc 8000 Hz Gain 2 dB Q 1\nEndIf:\n"
        "GraphicEQ: 20 0; 1000 0; 5000 -2; 20000 -2\nFilter: ON LS 6dB Fc 100 Hz Gain 3 dB\n", "utf-8")
    r = engine_ctl.import_and_mark(src / "p.txt", info)
    folder = engine_ctl.config_path(info).parent
    blocks = chains.expand_preset(engine_ctl._decode(r.main.read_bytes()), f"imported\\{r.name}\\")
    assert [b.kind for b in blocks] == ["basic", "peq", "peq", "basic", "basic", "text", "geq", "text"], [b.kind for b in blocks]
    assert blocks[2].params["ch"] == "R" == blocks[3].params["ch"] and blocks[4].params["ch"] == "L R"
    assert blocks[1].params["filters"][1]["on"] is False
    assert f"Include: imported\\{r.name}\\sub.txt" in blocks[5].params["text"] and "If: sampleRate" in blocks[5].params["text"]
    assert chains.expand_preset("Device: all\nPreamp: -1 dB", "x\\") is None
    if not CHECK.is_file():
        return
    g = chains.Block.new("group", name="p", source=r.name)
    g.children = blocks
    res = []
    for setup, nm in ((chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("preset", name=r.name)])]), "a.txt"),
                      (chains.Setup(chains=[chains.Chain(blocks=[g])]), "b.txt")):
        text, _ = chains.build_text(setup, folder)
        (folder / nm).write_text(text, "utf-8")
        db, err = ar.engine_response(folder / nm, GRID, "", 2, exe=CHECK)
        assert not err, err
        res.append(db)
    band = (GRID >= 25) & (GRID <= 18000)
    for k in ("L", "R", "LR", "RL"):
        assert np.max(np.abs(np.maximum(res[0][k][band], -80) - np.maximum(res[1][k][band], -80))) < 0.001, k


def test_crossfeed_split_from_v1():
    """v1 체인: 크로스피드가 켜진 프로필(profile.txt 에 XL/XR) → 프로필 뒤에 크로스피드 블록. v2 로 저장한 뒤엔 다시 안 함."""
    info = _info("xfeed")
    folder = engine_ctl.config_path(info).parent
    folder.mkdir(parents=True, exist_ok=True)
    (folder / engine_ctl.PROFILE_FILE).write_text("Preamp: -3 dB\nCopy: XL=R XR=L\n", "utf-8")
    old = {"version": 1, "chains": [{"device": "", "blocks": [{"kind": "profile", "params": {"profile": ""}}]}]}
    (folder / chains.CHAINS_JSON).write_text(json.dumps(old), "utf-8")
    s = chains.load(info)
    assert [b.kind for b in s.main_chain().blocks] == ["profile", "crossfeed"]
    s.main_chain().blocks.pop()
    (folder / chains.CHAINS_JSON).write_text(s.to_json(), "utf-8")
    assert [b.kind for b in chains.load(info).main_chain().blocks] == ["profile"]


def test_import_safety():
    """가져온 프리셋이 폴더 밖에 쓰거나, 남의 서버를 열거나, 플러그인을 몰래 데려오지 못하게."""
    root = Path(tempfile.mkdtemp())
    info = engine_ctl.EngineInfo(True, "", str(root / "cfg" / "config.txt"))
    src = root / "받은 것"
    (src / "sub").mkdir(parents=True)
    (src / "evil.dll").write_bytes(b"MZ")
    (src / "sub" / "b.txt").write_text("Filter: ON PK Fc 100 Hz Gain 1 dB Q 1\nVSTPlugin: Library ..\\evil.dll\n", "utf-8")
    outside = root / "outside.txt"
    outside.write_text("Preamp: -1 dB\n", "utf-8")
    rooted = str(outside)[2:]                                  # 드라이브 글자 없는 "\\폴더\\…"
    (src / "a.txt").write_text(f"Include: sub\\b.txt\nInclude: {rooted}\nInclude: \\\\example.invalid\\s\\x.txt\nPreamp: -2 dB\n", "utf-8")
    assert engine_ctl.preset_plugins(src / "a.txt") == ["evil.dll"]
    assert engine_ctl.preset_plugins(outside) == []
    before = {p for p in root.rglob("*") if "cfg" not in p.parts}
    r = engine_ctl.import_preset(src / "a.txt", info)
    assert {p for p in root.rglob("*") if "cfg" not in p.parts} == before, "원본 폴더 · 바깥에 아무것도 안 만듦"
    assert [m for m in r.missing if "example.invalid" in m] and "example.invalid" not in r.main.read_text("utf-8")
    assert all(Path(c).resolve().is_relative_to(r.folder.resolve()) for c in r.copied), r.copied
    # 이름 속 줄바꿈이 엔진 명령이 되지 않게
    s = chains.Setup()
    b = chains.Block.new("profile", profile="이름\nPreamp: 12 dB")
    s.main_chain().blocks[:] = [b]
    text, _ = chains.build_text(s, root, profile_text=lambda *_a: "")
    assert not any(ln.startswith("Preamp: 12") for ln in text.splitlines()), text


def test_crossfeed_reverb_matches_design():
    """엔진으로 잰 크로스피드 + 리버브 = 설계(RoomProcessor · 폰과 같은 식). 예전엔 리버브가 크로스피드를 두 번 거쳤음."""
    if not CHECK.is_file():
        return
    from app.core import apo_response as ar, spatial
    m, fs = spatial.default_model(), 48000
    d = TMP / "cf_rv"
    d.mkdir()
    for wrap in (False, True):                                        # DSP 탭 · 그룹 안
        cf, rv = chains.Block.new("crossfeed"), chains.Block.new("reverb", amount=100)
        g = chains.Block.new("group", name="g")
        g.children = [cf, rv]
        s = chains.Setup(chains=[chains.Chain(blocks=[g] if wrap else [cf, rv])])
        (d / "c.txt").write_text(chains.build_text(s, d)[0], "utf-8")
        subprocess.run([str(CHECK), str(d / "c.txt"), "--guid", GUID, "--rate", str(fs), "--channels", "2",
                        "--ir", str(d / "o.ddkir"), "--ir-len", "65536"], capture_output=True)
        got = ar.read_ir_file(d / "o.ddkir")[1][:2, :2]
        want = spatial.true_stereo_paths(m, fs, got.shape[2], 100).transpose(1, 2, 0) * 10 ** (-round(spatial.headroom_db(m), 2) / 20)
        err = 10 * np.log10(np.sum((got - want) ** 2) / np.sum(want ** 2))
        assert err < -45, (wrap, err)
    rv.enabled = False                                                # 크로스피드만이면 그대로
    assert "DRYL" not in chains.build_text(s, d)[0]
    rv.enabled, cf.enabled = True, False
    assert "DRYL" not in chains.build_text(s, d)[0]


def test_modes():
    """모드 = 켜고 끈 상태 (DSP 값은 test_mode_knobs). 블록 값은 모든 모드가 같이 쓰고, 다른 모드의 소리는 모르는 사이에 안 바뀜."""
    B = chains.Block.new
    pk = lambda fc: {"filters": [chains.new_filter(fc=fc, gain=3)]}   # noqa: E731
    s = chains.Setup()
    c = chains.Chain(GUID, "SMSL")
    s.chains.append(c)
    spk, hp, cf = B("group", name="스피커"), B("group", name="헤드폰"), B("crossfeed")
    spk.children, hp.children = [B("peq", **pk(100))], [B("peq", **pk(200)), B("peq", **pk(300))]
    hp.enabled = cf.enabled = hp.children[1].enabled = False
    c.blocks += [spk, hp, cf]
    c.stems = {**chains.stems.default(), "on": True}
    folder = TMP / "modes"
    folder.mkdir()
    text = lambda: chains.build_text(s, folder)[0]                    # noqa: E731
    live = lambda: {f for f in (100, 200, 300, 900) if f"Fc {f} " in text()}   # noqa: E731
    before = text()
    chains.keep_mode(c)
    assert chains.mode_of(c) is None and text() == before, "모드를 안 만들면 그대로"

    a = chains.add_mode(c)
    assert a.name == "스피커" and chains.mode_of(c) is a and text() == before, "만들어도 소리는 그대로"
    spk.enabled, hp.enabled, cf.enabled, c.stems["on"] = False, True, True, False
    chains.keep_mode(c)
    assert chains.mode_dirty(c) and a.on[spk.id] and not a.on[hp.id] and a.stems, "켜고 꺼도 모드에는 저절로 안 적힘"
    b = chains.add_mode(c)
    assert b.name == "헤드폰" and b.on[hp.id] and not b.stems and not a.on[hp.id] and a.stems and not chains.mode_dirty(c)

    assert chains.use_mode(c, a.id) is a and live() == {100} and not cf.enabled and c.stems["on"]
    assert chains.use_mode(c, b.id) is b and live() == {200} and cf.enabled and not c.stems["on"]
    assert chains.use_mode(c, "없음") is None and c.mode == b.id
    # 저장 안 하면 없어지고, 저장해야 남음 (껐다 켜도 '저장 안 됨'은 그대로). 값은 같이
    hp.children[1].enabled = True
    assert live() == {200, 300} and chains.mode_dirty(c) and chains.mode_dirty(chains.Setup.from_json(s.to_json()).chain_for(GUID))
    chains.use_mode(c, b.id)
    assert live() == {200} and not chains.mode_dirty(c)
    c.stems["on"] = True
    assert chains.mode_dirty(c)
    c.stems["on"], hp.children[1].enabled = False, True
    chains.save_mode(c, b)
    assert not chains.mode_dirty(c)
    spk.children[0].params["filters"][0]["gain"] = -5
    chains.use_mode(c, a.id)
    assert live() == {100} and "Gain -5" in text()
    chains.use_mode(c, b.id)
    assert live() == {200, 300}
    # 끄기: 소리는 그대로, 바꿔도 '저장 안 됨'이 아님. 다시 고르면 저장해 둔 켜짐으로, 값은 고친 그대로
    before = text()
    chains.mode_off(c)
    assert chains.mode_of(c) is None and text() == before and not chains.mode_dirty(c)
    spk.enabled, hp.children[0].params["filters"][0]["gain"] = True, 6
    assert live() == {100, 200, 300} and not chains.mode_dirty(c)
    chains.use_mode(c, b.id)
    assert live() == {200, 300} and "Fc 200 Hz Gain 6 dB" in text()
    hp.children[0].params["filters"][0]["gain"] = 3
    # 새 블록은 저장한 모드에서만 켜짐, 그룹 안에 넣은 것은 같이
    new = B("peq", **pk(900))
    c.blocks.insert(0, new)
    assert chains.mode_dirty(c)
    chains.save_mode(c, b)
    chains.use_mode(c, a.id)
    assert not new.enabled and live() == {100} and b.on[new.id]
    c.blocks.remove(new)
    new = B("peq", **pk(900))
    spk.children.append(new)
    chains.use_mode(c, b.id)
    chains.use_mode(c, a.id)
    assert live() == {100, 900}
    # 묶어도 다른 모드 소리는 그대로, 지운 블록은 적어 둔 것에서도 빠짐
    g = B("group", name="묶음")
    chains.use_mode(c, b.id)
    g.enabled = False
    c.blocks.insert(0, g)
    chains.move_many(c, [spk], g, 0)
    chains.save_mode(c, b)
    chains.use_mode(c, a.id)
    assert g.enabled and live() == {100, 900}
    hp.children.pop()
    chains.keep_mode(c)
    assert set(b.on) == set(a.on) == {x.id for x, _d, _e in chains.walk(c.blocks)}
    # 저장 · 다시 읽기, 깨진 값
    s2 = chains.Setup.from_json(s.to_json())
    c2 = s2.chain_for(GUID)
    assert s2.to_json() == s.to_json() and chains.mode_of(c2).name == "스피커"
    d = json.loads(s.to_json())
    d["chains"][1].update(mode="x", modes=[1, {"on": 3}, {"name": "ㄱ", "on": {"q": 1}}])
    c3 = chains.Setup.from_json(json.dumps(d)).chain_for(GUID)
    assert c3.mode == "" and [x.name for x in c3.modes] == ["모드", "ㄱ"]
    del d["chains"][1]["modes"], d["chains"][1]["mode"]             # 예전 버전 파일
    assert chains.Setup.from_json(json.dumps(d)).chain_for(GUID).modes == []

    # 카드 곡선: 컨볼루션처럼 엔진으로 재는 것도, 실제 설정 폴더는 안 건드리고
    if CHECK.is_file():
        import soundfile as sf
        live_dir, view = TMP / "modes_live", TMP / "modes_view"
        (live_dir / "convolution").mkdir(parents=True)
        x = np.zeros((256, 2), "float32")
        x[0] = 0.5
        sf.write(str(live_dir / "convolution" / "half.wav"), x, 48000, subtype="FLOAT")
        t = chains.Setup(chains=[chains.Chain(), chains.Chain(GUID, "d", True, [B("convolution", file="convolution\\half.wav"), B("reverb")])])
        d = t.chain_for(GUID)
        d.blocks[1].enabled = False
        m1 = chains.add_mode(d)
        d.blocks[0].enabled = False
        m2 = chains.add_mode(d, "빈 것")
        files, js = sorted(live_dir.rglob("*")), t.to_json()
        c1, c2 = (chains.mode_curve(chains.with_mode(t, GUID, m.id), GUID, live_dir, view) for m in (m1, m2))
        assert c1[1] == c2[1] == "" and np.allclose(c1[0]["L"], -6.02, atol=0.05) and np.allclose(c2[0]["L"], 0), (c1, c2)
        assert sorted(live_dir.rglob("*")) == files and t.to_json() == js
        y = chains.smooth(np.linspace(-6, 6, 480))
        assert len(y) == 480 and np.allclose(y[20:-20], np.linspace(-6, 6, 480)[20:-20], atol=0.05), "모양은 그대로"
        assert not chains.ripples(t, d)
        chains.use_mode(d, m1.id)
        assert chains.ripples(t, d) and not chains.ripples(t, t.main_chain())

    # 다른 장치에도: 그 모드가 켜는 것만 복사, dst 에 있던 것은 그대로 (새 모드에서는 꺼짐), 뒤로는 따로
    ids = lambda ch: {x.id for x, _d, _e in chains.walk(ch.blocks)}   # noqa: E731
    dst = chains.Chain("{b}", "HiBy", True, [B("peq", **pk(900)), B("crossfeed")])
    dst.blocks[1].enabled = False
    s.chains.append(dst)
    chains.use_mode(c, b.id)
    src_was = json.dumps(chains.asdict(c))
    n = chains.send_mode(dst, c, b)
    assert json.dumps(chains.asdict(c)) == src_was, "원래 장치는 그대로"
    assert n.name == "헤드폰" and dst.mode == "" and dst.blocks[0].enabled and not dst.blocks[1].enabled, "dst 의 지금 소리도 그대로"
    assert not ids(dst) & ids(c) and [x.kind for x in dst.blocks].count("crossfeed") == 1
    chains.use_mode(dst, n.id)
    assert [x.label() for x in dst.blocks if x.enabled] == ["헤드폰  (1개)", "HRTF 크로스피드"] and not dst.blocks[0].enabled
    dst.blocks[1].children[0].params["filters"][0]["gain"] = 7
    assert hp.children[0].params["filters"][0]["gain"] == 3
    empty = chains.Chain("{e}", "빈 DAC")
    chains.send_mode(empty, c, a)
    assert chains.mode_of(empty).name == "스피커" and empty.stems["on"] and all(x.enabled for x in empty.blocks), "빈 장치면 바로 켬"
    # '모든 장치'로는 옮김: 그 모드만 쓰던 블록은 빠지고, 같이 쓰던 것은 남되 꺼짐
    t2 = chains.Setup.from_json(s.to_json())
    m2, c2 = t2.main_chain(), t2.chain_for(GUID)
    one, both = c2.modes[1], B("peq", **pk(500))
    c2.blocks.insert(0, both)
    chains.save_mode(c2, one)
    c2.modes[0].on[both.id] = True
    chains.send_mode(m2, c2, one)
    assert [x.name for x in c2.modes] == ["스피커"] and c2.mode == "" and not any(x.enabled for x in c2.blocks)
    assert both in c2.blocks and hp.id not in ids(c2) and chains.mode_of(m2).name == "헤드폰" and len(m2.blocks) == 3
    # 이름 · 단축키가 바꿀 곳
    assert chains.mode_name(dst) == "모드 2" and chains.mode_name(chains.Chain()) == "모드 1"
    assert chains.mode_chain(s, GUID) is c and chains.mode_chain(s, "{x}") is None
    m = chains.add_mode(s.main_chain())
    assert m.name == "모드 1" and chains.mode_chain(s, "{x}") is s.main_chain() and chains.mode_chain(s, GUID) is c


def test_shortcut():
    """모드에 직접 정하는 단축키: 글 ↔ 키, 못 쓰는 조합, 저장."""
    from app.core import shortcut as sc
    assert sc.text(sc.CTRL | sc.SHIFT, ord("1")) == "Ctrl+Shift+1" and sc.parse("Ctrl+Shift+1") == (sc.CTRL | sc.SHIFT, ord("1"))
    assert all(sc.parse(sc.text(sc.CTRL | sc.ALT, vk)) == (sc.CTRL | sc.ALT, vk) for vk in sc.KEYS)
    assert sc.parse("Ctrl+") is None and sc.parse("Hyper+A") is None and sc.parse("") is None
    ok = lambda s: sc.problem(*sc.parse(s)) == ""
    assert ok("Ctrl+F5") and ok("F13") and ok("Alt+Shift+Q") and ok("Ctrl+Alt+Num3") and ok("Ctrl+Alt+2")
    assert not any(ok(s) for s in ("A", "Ctrl+C", "Shift+A", "F5", "Alt+F4", "Ctrl+Alt+E")) and sc.problem(sc.CTRL, 0x2E)
    c = chains.Chain(modes=[chains.Mode("가", key="Ctrl+F5"), chains.Mode("나")])
    back = chains.Setup.from_json(chains.Setup(chains=[c]).to_json()).chains[0].modes
    assert [m.key for m in back] == ["Ctrl+F5", ""] and [m.id for m in back] == [m.id for m in c.modes]
    assert [chains._mode_from({"key": k}).key for k in ("Ctrl+C", 5, None, "x")] == [""] * 4, "망가진 값은 버림"
    dev = chains.Chain("{A}", "가")
    assert chains.send_mode(dev, c, c.modes[0]).key == "Ctrl+F5" and [m.name for m in c.modes] == ["나"], "옮기면 키도 따라감"
    assert chains.send_mode(chains.Chain("{B}", "나"), dev, dev.modes[0]).key == "", "복사하면 원래 것에만"


def test_auto_mode():
    """앱별 자동 전환: 켜지면 바꾸고 끄면 원래대로 · 여러 개 · 직접 바꾼 것이 이김 · 앱을 껐다 켜도 원래 모드를 기억."""
    from app.core import auto_mode
    from app.core.auto_mode import AutoMode
    c = chains.Chain(GUID, "DAC", blocks=[chains.Block.new("peq")])
    s = chains.Setup(chains=[chains.Chain(), c])
    base, game, movie = (chains.add_mode(c, n) for n in ("기본", "게임", "영화"))
    auto_mode.set_apps(c, game, ["Game.exe", "game.EXE", " "])
    auto_mode.set_apps(c, movie, ["vlc.exe"])
    assert game.apps == ["game.EXE"] or game.apps == ["Game.exe"]
    chains.use_mode(c, base.id)
    a = AutoMode()

    def step(*names, auto=a):
        for ch, i in auto.step(s, set(names)):
            chains.use_mode(ch, i)
        return chains.mode_of(c).name
    assert step("x.exe") == "기본" and a.saved() == {}
    assert step("game.exe") == "게임" and a.saved() == {GUID: base.id} and step("game.exe") == "게임"
    assert step("game.exe", "vlc.exe") == "영화" and step("game.exe") == "게임" and step() == "기본" and a.saved() == {}
    # 켜진 차례와 다르게 꺼도
    step("vlc.exe")
    assert step("vlc.exe", "game.exe") == "게임" and step("game.exe") == "게임" and step() == "기본"
    # 직접 바꾸면 그대로 두고, 껐다 켜면 다시
    step("game.exe")
    chains.use_mode(c, movie.id)
    assert step("game.exe") == "영화" and step() == "영화" and step("game.exe") == "게임" and step() == "영화"
    # 켜진 모드가 마침 그 모드여도 끄면 그대로
    assert step("vlc.exe") == "영화" and step() == "영화"
    # 프로그램이 켜진 채로 앱을 다시 켬: 원래 모드를 기억. 그사이 꺼졌으면 바로 되돌림
    chains.use_mode(c, base.id)
    step("game.exe")
    again = AutoMode(a.saved())
    assert not again.step(chains.Setup(), {"game.exe"}) and again.saved() == {GUID: base.id}, "설정을 읽기 전"
    s = chains.Setup.from_json(s.to_json())
    c = s.chain_for(GUID)
    assert c.modes[1].apps == game.apps and step("game.exe", auto=again) == "게임" and step(auto=AutoMode(a.saved())) == "기본"
    # 돌아갈 모드를 지웠으면 그대로
    b = AutoMode()
    step("game.exe", auto=b)
    c.modes.remove(c.modes[0])
    assert step(auto=b) == "게임"
    # 저장 안 한 것 · 모드를 꺼 둔 상태에서 켜져도, 끄면 그 켜짐으로 돌아옴 (앱을 껐다 켜도)
    c.blocks[0].enabled = True
    chains.save_mode(c, c.modes[0])
    chains.use_mode(c, c.modes[1].id)
    for off in (False, True):
        c.blocks[0].enabled = False
        if off:
            chains.mode_off(c)
        was, b = c.mode, AutoMode()
        for ch, i in b.step(s, {"game.exe"}):
            chains.auto_use(ch, i)
        assert chains.mode_of(c).name == "게임" and c.blocks[0].enabled and b.saved() == {GUID: was}
        s = chains.Setup.from_json(s.to_json())
        c, b = s.chain_for(GUID), AutoMode(b.saved())
        for names in ({"game.exe"}, set()):
            for ch, i in b.step(s, names):
                chains.auto_use(ch, i)
        assert c.mode == was and not c.blocks[0].enabled and c.away is None, off
    # 게임 중에 직접 고르면 그것이 이기고, 남겨 둔 것은 버림
    chains.mode_off(c)
    chains.auto_use(c, c.modes[0].id)
    assert c.away is not None
    chains.use_mode(c, c.modes[1].id)
    assert c.away is None
    # 한 프로그램은 모드 하나에만, 다른 장치에 보내면 같이 감 (거기서 이미 쓰면 빼고)
    auto_mode.set_apps(c, c.modes[1], ["GAME.exe"])
    assert c.modes[0].apps == [] and c.modes[1].apps == ["GAME.exe"]
    d = chains.Chain("{d}", "다른 DAC")
    assert chains.send_mode(d, c, c.modes[1]).apps == ["GAME.exe"] and chains.send_mode(d, c, c.modes[1]).apps == []
    assert AutoMode(["x"]).saved() == {}
    r = auto_mode.running()
    assert r is None or any("python" in x for x in r)


def test_mode_vital_parts():
    """모드마다 딸깍 인핸서 항목별 켜짐을 따로 기억, 예전 모드는 그대로, 다른 장치로 보내기."""
    from app.core import vital
    c = chains.Chain(GUID, "DAC")
    b = chains.Block.new("vital", bass=30, lc_gain=20)
    c.blocks.append(b)
    flags = lambda x=None: [(x or b).params[k] for k in vital.SWITCHES]     # noqa: E731
    one = chains.add_mode(c, "하나")
    two = chains.add_mode(c, "둘")
    b.params.update(bass_on=0, mid_hi_on=0, harmonics_on=0, expander_on=0)
    assert chains.mode_dirty(c)
    chains.save_mode(c, two)
    chains.use_mode(c, one.id)
    assert flags() == [1] * 5
    chains.use_mode(c, two.id)
    assert flags() == [0, 0, 0, 1, 0]
    s = chains.Setup(chains=[chains.Chain(), c, chains.Chain("{other}", "B")])
    back = chains.Setup.from_json(s.to_json()).chains[1]
    chains.use_mode(back, one.id)
    assert flags(back.blocks[0]) == [1] * 5
    chains.use_mode(back, two.id)
    assert flags(back.blocks[0]) == [0, 0, 0, 1, 0]
    # 항목이 없던 때의 모드: 켜져 있던 그대로
    old = chains.Mode("옛", {b.id: True})
    c.modes.append(old)
    j = chains.Setup.from_json(chains.Setup(chains=[chains.Chain(), c]).to_json()).chains[1]
    chains.use_mode(j, one.id)
    chains.use_mode(j, old.id)
    assert flags(j.blocks[0]) == [0, 0, 0, 1, 0] and j.blocks[0].enabled
    c.modes.remove(old)
    dst = s.chains[2]
    new = chains.send_mode(dst, c, two)
    chains.use_mode(dst, new.id)
    assert flags(chains.dsp_block(dst, "vital")) == [0, 0, 0, 1, 0]


def test_mode_knobs():
    """모드마다 DSP 값을 따로: 저장해야 남음, 예전 파일은 소리 그대로, 다른 장치로 보내면 그 값도, 블록 · 스템EQ 값은 같이."""
    from app.core import vital
    B = chains.Block.new
    s = chains.Setup(chains=[chains.Chain(), chains.Chain(GUID, "DAC"), chains.Chain("{b}", "다른 DAC")])
    c, dst = s.chains[1:]
    inner = B("reverb", amount=11)
    c.blocks += [B("peq", filters=[chains.new_filter(fc=100, gain=3)]), B("group", name="묶음"), B("level"), B("vital", process=20, bass=40), B("deesser"),
                 B("crossfeed"), B("reverb", amount=30), B("loudness", ref_db=-20.0)]
    c.blocks[1].children = [inner]
    chains.settle_dsp(c)
    x = {k: chains.dsp_block(c, k) for k in chains.DSP_KINDS}
    vals = lambda ch=c: {k: {n: v for n, v in b.params.items() if n not in vital.SWITCHES and n != "ch"}
                         for k in chains.DSP_KINDS if (b := chains.dsp_block(ch, k)) is not None}   # noqa: E731
    one = chains.add_mode(c, "하나")
    two = chains.add_mode(c, "둘")
    first = vals()
    assert set(one.knobs) == {b.id for b in chains.dsp_blocks(c)} and not chains.mode_dirty(c)
    # 하나씩 바꿔도 '저장 안 됨'이고, 저장 전에는 어느 모드에도 안 적힘
    new = {"level": {"target": -18.0}, "vital": {"process": 70.0, "bass": -60.0, "mid_hi": 5000.0, "drive": 12.0}, "deesser": {"amount": 80, "freq": 6000},
           "reverb": {"amount": 90}, "loudness": {"ref_db": -8.0, "phon": 82.0, "amount": 40}}
    for k, v in new.items():
        for n, y in v.items():
            keep, x[k].params[n] = x[k].params[n], y
            assert chains.mode_dirty(c), (k, n)
            x[k].params[n] = keep
            assert not chains.mode_dirty(c), (k, n)
    for k, v in new.items():
        x[k].params.update(v)
    chains.keep_mode(c)
    assert one.knobs == two.knobs and chains.mode_dirty(chains.Setup.from_json(s.to_json()).chains[1]), "껐다 켜도 '저장 안 됨'"
    chains.use_mode(c, two.id)
    assert vals() == first and not chains.mode_dirty(c), "저장 안 했으면 없어짐"
    for k, v in new.items():
        x[k].params.update(v)
    chains.save_mode(c, two)
    second = vals()
    assert second != first and not chains.mode_dirty(c)
    # 오가기 · 껐다 켜기. 블록과 그룹 안의 DSP 값은 같이 씀
    c.blocks[0].params["filters"][0]["gain"], inner.params["amount"] = -5, 77
    assert not chains.mode_dirty(c)
    for ch in (c, chains.Setup.from_json(s.to_json()).chains[1]):
        for m, want in ((one, first), (two, second), (one, first)):
            chains.use_mode(ch, m.id)
            assert vals(ch) == want and not chains.mode_dirty(ch), m.name
            assert ch.blocks[0].params["filters"][0]["gain"] == -5 and ch.blocks[1].children[0].params["amount"] == 77
    assert chains.Setup.from_json(s.to_json()).to_json() == s.to_json()
    # 엔진 줄 · 카드 곡선에도 그 모드의 값
    line = lambda m: [ln for ln in chains.build_text(chains.with_mode(s, GUID, m.id), TMP)[0].splitlines() if ln.strip().startswith(("Vital", "DeEsser"))]   # noqa: E731
    assert "Process 20" in line(one)[0] and "Amount 50" in line(one)[1] and "Process 70" in line(two)[0] and "Amount 80 Freq 6000" in line(two)[1]
    # 새로 켠 DSP: 다른 모드에는 그때 값으로 (꺼진 채)
    c.blocks.remove(x["reverb"])
    chains.keep_mode(c)
    assert x["reverb"].id not in one.knobs and not chains.mode_dirty(c)
    again = B("reverb", amount=55)
    c.blocks.append(again)
    chains.settle_dsp(c)
    chains.keep_mode(c)
    again.params["amount"] = 66
    chains.save_mode(c, one)
    chains.use_mode(c, two.id)
    assert again.params["amount"] == 55 and not again.enabled
    # 다른 장치로: 켜지 않은 모드를 보내도 그 모드의 값으로, 거기 있던 DSP 의 지금 값 · 다른 모드는 그대로
    dst.blocks += [B("peq"), B("vital", process=5)]
    old = chains.add_mode(dst, "원래")
    n = chains.send_mode(dst, c, one)
    assert chains.mode_of(dst) is old and chains.dsp_block(dst, "vital").params["process"] == 5 and not chains.mode_dirty(dst)
    chains.use_mode(dst, n.id)
    assert vals(dst)["vital"] == first["vital"] and vals(dst)["deesser"] == first["deesser"] and vals(dst)["reverb"] == {"amount": 66}
    chains.dsp_block(dst, "vital").params["process"] = 99
    assert not chains.mode_dirty(c) and chains.use_mode(dst, old.id) and chains.dsp_block(dst, "vital").params["process"] == 5
    empty = chains.Chain("{e}", "빈 DAC")
    chains.send_mode(empty, c, one)
    assert vals(empty) == vals(dst) | {"vital": first["vital"]} and not chains.mode_dirty(empty), "빈 장치면 바로 그 값으로"
    # 값이 안 적힌 예전 모드: 지금 값 그대로 → 소리가 안 바뀜
    chains.use_mode(c, two.id)
    d = json.loads(s.to_json())
    for m in d["chains"][1]["modes"]:
        del m["knobs"]
    o = chains.Setup.from_json(json.dumps(d)).chains[1]
    assert not chains.mode_dirty(o)
    chains.use_mode(o, one.id)
    assert vals(o) == vals()
    # 모드에 적힌 예전 눈금 · 빠진 값 · 망가진 값
    vid = x["vital"].id
    d["chains"][1]["modes"][0]["knobs"] = {vid: {"process": 40, "bass": 0, "harmonics": 12.0}, x["deesser"].id: {"amount": 7, "vocal": True}, "없는것": {"a": 1}, "q": 3}
    d["chains"][1]["modes"][1]["knobs"] = [1]
    o = chains.Setup.from_json(json.dumps(d)).chains[1]
    assert set(o.modes[0].knobs) == {b.id for b in chains.dsp_blocks(o)}
    old_v = chains._block_from({"kind": "vital", "params": {"process": 40, "bass": 0, "harmonics": 12.0}})
    assert o.modes[0].knobs[vid] == chains._knobs(old_v) and o.modes[0].knobs[vid]["bass"] == vital.BASS_FLAT
    assert o.modes[0].knobs[x["deesser"].id] == {"amount": 7, "freq": 7000}


def test_deesser_and_level_lines():
    """디에서 · 자동 노멀라이즈: 줄의 자리 (맨 앞 · Vital 뒤), 장치마다, 비교 중, 엔진이 읽는지."""
    from app.core import stems
    N = chains.Block.new
    s = chains.Setup(chains=[chains.Chain(), chains.Chain(GUID, "DAC")])
    main, c = s.main_chain(), s.chains[1]
    c.blocks += [N("deesser", amount=40, freq=6500), N("peq", filters=[chains.new_filter(fc=100, gain=3)]), N("reverb"), N("level", target=-18.0), N("vital", process=30)]
    chains.settle_dsp(c)
    assert [b.kind for b in c.blocks] == ["peq", "level", "vital", "deesser", "reverb"]
    folder = Path(tempfile.mkdtemp())
    t = chains.build_text(s, folder)[0]
    at = [t.index(x) for x in ("LevelMatch: On", "Fc 100 ", "VitalDSP:", "DeEsser: Amount 40 Freq 6500")]
    assert at == sorted(at) and t.count("DeEsser:") == 1 and t.index(f"Device: {GUID}") < at[0]
    assert chains.level_block(s, c).params["target"] == -18 and chains.level_block(s, main) is None
    main.blocks.append(N("level"))
    assert chains.level_block(s, None).params["target"] == -14 and chains.level_block(s, c).params["target"] == -18
    # 스템EQ 를 켜고 꺼도 늘 소리 전체에 한 번 (스템 줄 밖, 필터 뒤)
    c.stems = {**stems.default(), "on": True}
    t = chains.build_text(s, folder)[0]
    assert t.count("DeEsser:") == 1 and t.index("LevelMatch: On") < t.index("StemSplit") < t.index("Fc 100 ") < t.index("DeEsser:")
    c.stems, main.stems = {}, {**stems.default(), "on": True}
    t = chains.build_text(s, folder)[0]
    assert t.count("StemSplit") == 1 and t.count("DeEsser:") == 1 and t.index(f"Device: {GUID}") < t.index("DeEsser:")
    raw = chains.raw_text(s, folder)[0]
    assert raw.count("LevelMatch: On") == 2 and "DeEsser" not in raw and "StemSplit" in raw, "비교할 때도 크기 맞춤은 그대로"
    chains.dsp_block(c, "deesser").params["vocal"] = True           # 예전에 '보컬에만'으로 저장한 것: 소리 전체에
    back = chains.Setup.from_json(s.to_json())
    assert chains.dsp_block(back.chains[1], "deesser").params == {"amount": 40, "freq": 6500, "ch": ""}
    assert "DeEsser: Amount 40 Freq 6500" in chains.build_text(back, folder)[0]


def test_deepbass():
    """딥 베이스: 헤드폰 앰프의 저음 스위치를 잰 곡선과 같은지 (모든 샘플레이트), 세기, 자리, 모드마다, 자동 프리앰프."""
    from app.core.fr import GRID
    N = chains.Block.new
    # 측정 그래프에서 읽은 값 (dB): 고르는 자리 → {Hz: dB}
    measured = {10: {20: 5.6, 30: 3.5, 40: 2.3, 50: 1.7, 60: 1.2, 80: 0.7, 100: 0.5, 150: 0.2}, 20: {20: 10.3, 30: 8.7, 40: 7.3, 50: 6.1, 60: 5.1, 80: 3.7, 100: 2.8, 150: 1.5},
                40: {20: 11.8, 30: 11.2, 40: 10.5, 50: 9.8, 60: 9.1, 80: 7.7, 100: 6.6, 150: 4.4}}
    folder = Path(tempfile.mkdtemp())
    one = lambda **p: chains.Setup(chains=[chains.Chain(blocks=[N("deepbass", **p)])])     # noqa: E731
    draw = lambda s: chains.chain_response(s, s.main_chain(), GRID, folder).db["L"]        # noqa: E731
    at = lambda s, f: float(np.interp(f, GRID, draw(s)))                                   # noqa: E731
    for hz, want in measured.items():
        s = one(hz=hz, amount=100)
        assert max(abs(at(s, f) - v) for f, v in want.items()) < 0.16, (hz, {f: round(at(s, f), 1) for f in want})
        assert abs(at(s, 1000)) < 0.2 and np.all(np.diff(draw(s)) <= 1e-9), "중역은 그대로, 봉우리나 골 없이"
        if CHECK.is_file():
            cfg = folder / "c.txt"
            cfg.write_text(chains.build_text(s, folder)[0], "utf-8")
            for rate in (44100, 48000, 192000):
                _out, resp = _check(cfg, GUID, tuple(want), rate)
                for f, v in want.items():
                    assert abs(resp[(0, 0, float(f))] - v) < 0.16 and resp[(0, 0, float(f))] == resp[(1, 1, float(f))], (hz, rate, f)
    # 세기: 어디서나 고르게 줄고, 0 이면 아무 줄도 없음
    half, full = one(hz=40, amount=50), one(hz=40, amount=100)
    assert np.max(np.abs(draw(half) - draw(full) / 2)) < 0.3 and "Filter" not in chains.build_text(one(amount=0), folder)[0]
    assert chains.auto_preamp_db(full, folder) == -round(float(np.max(draw(full))), 2) < -11
    assert chains.Block.new("deepbass").label() == "딥 베이스 · 20 Hz 50%" and chains.deepbass_line({"hz": 7, "amount": 999}) == chains.deepbass_line({"hz": 20, "amount": 100})
    # 자리: 딸깍 인핸서 뒤 · 디에서 앞. 모드마다 값을 따로
    s = chains.Setup(chains=[chains.Chain(), chains.Chain(GUID, "DAC", True, [N("deesser"), N("deepbass", hz=10), N("vital"), N("peq", filters=[chains.new_filter(fc=1234, gain=1)])])])
    c = s.chains[1]
    chains.settle_dsp(c)
    text = chains.build_text(s, folder)[0]
    where = [text.index(x) for x in ("Fc 1234 ", "VitalDSP:", "Fc 17.9 ", "DeEsser:")]
    assert where == sorted(where) and "Fc 17.9 " not in chains.raw_text(s, folder)[0]
    a = chains.add_mode(c, "가")
    chains.dsp_block(c, "deepbass").params.update(hz=40, amount=80)
    b = chains.add_mode(c, "나")
    got = [chains.with_mode(s, GUID, m.id) for m in (a, b)]
    assert ["Fc 17.9 " in chains.build_text(x, folder)[0] for x in got] == [True, False] and "Fc 106.7 " in chains.build_text(got[1], folder)[0]


def test_virtual_bass():
    """가상 저음(배음 저음): 엔진 줄, 엔진이 알아듣는지, 그래프, 자리, 자동 프리앰프, 예전 딥 베이스의 '작은 스피커'에서 옮기기."""
    from app.core.fr import GRID
    N, folder = chains.Block.new, Path(tempfile.mkdtemp())
    b = N("virtualbass")
    s = chains.Setup(chains=[chains.Chain(), chains.Chain(GUID, "DAC", True, [N("tube"), b, N("deepbass"), N("vital")])])
    c = s.chains[1]
    chains.settle_dsp(c)
    assert [x.kind for x in c.blocks] == ["vital", "deepbass", "virtualbass", "tube"]
    text = lambda x=s: chains.build_text(x, folder)[0]         # noqa: E731
    where = [text().index(x) for x in ("VitalDSP:", "LSC", "BassHarmonics: Freq 80 Amount 50 Original 100", "Tube:")]
    assert where == sorted(where) and "BassHarmonics" not in chains.raw_text(s, folder)[0] and b.label() == "가상 저음 · 80 Hz 50%"
    b.params.update(fc=120, harm=0)
    assert "BassHarmonics:" not in text()
    b.params.update(orig=0)
    assert "BassHarmonics: Freq 120 Amount 0 Original 0" in text()
    # 그래프: 원래 저음을 줄인 만큼 (엔진이 잰 것과 같음)
    draw = chains.chain_response(s, c, GRID, folder, only={"virtualbass"}).db["L"]
    at = lambda f: float(np.interp(f, GRID, draw))             # noqa: E731
    assert abs(at(120) + 3) < 0.1 and at(30) < -23 and abs(at(1000)) < 0.1
    one = lambda *x: chains.Setup(chains=[chains.Chain(blocks=list(x))])     # noqa: E731
    if CHECK.is_file():
        cfg = folder / "c.txt"
        for orig in (0, 50):
            u = one(N("virtualbass", fc=120, harm=60, orig=orig))
            cfg.write_text(chains.build_text(u, folder)[0], "utf-8")
            want = chains.chain_response(u, u.main_chain(), GRID, folder).db["L"]
            out, resp = _check(cfg, GUID, (40, 120, 400))
            assert all(abs(resp[(0, 0, float(f))] - float(np.interp(f, GRID, want))) < 0.1 for f in (40, 120, 400)), (orig, resp)
    # 순간의 소리가 커질 자리
    assert chains.auto_preamp_db(one(N("virtualbass", harm=100)), folder) == -3 and chains.auto_preamp_db(one(N("virtualbass", harm=0)), folder) == 0
    # 예전 설정 (한 카드에 헤드폰 · 작은 스피커, 타격감 · 여운): 모드마다 고른 종류대로 나눔
    both = {"type": 1, "hz": 40, "amount": 70, "fc": 110, "harm": 60, "orig": 30}
    old = {"version": 2, "chains": [{"device": "", "name": "모든 장치", "blocks": [
        {"kind": "transient", "id": "t", "params": {"attack": 30}}, {"kind": "deepbass", "id": "d", "params": both}], "mode": "m1", "modes": [
            {"id": "m1", "name": "스피커", "on": {"d": True, "t": True}, "knobs": {"d": both}},
            {"id": "m2", "name": "헤드폰", "on": {"d": True}, "knobs": {"d": {**both, "type": 0}}}, {"id": "m3", "name": "끔", "on": {"d": False}, "knobs": {"d": both}}]}]}
    c = chains.Setup.from_json(json.dumps(old)).main_chain()
    state = lambda: {x.kind: x.enabled for x in c.blocks}      # noqa: E731
    assert state() == {"deepbass": False, "virtualbass": True} and not chains.mode_dirty(c)
    assert chains.dsp_block(c, "virtualbass").params == {"fc": 110, "harm": 60, "orig": 30, "ch": ""} and chains.dsp_block(c, "deepbass").params == {"hz": 40, "amount": 70, "ch": ""}
    chains.use_mode(c, "m2")
    assert state() == {"deepbass": True, "virtualbass": False}
    chains.use_mode(c, "m3")
    assert not any(state().values())
    again = chains.Setup.from_json(chains.Setup(chains=[c]).to_json()).main_chain()
    assert [x.id for x in again.blocks] == [x.id for x in c.blocks], "한 번만 나눔"
    solo = {"version": 2, "chains": [{"device": "", "blocks": [{"kind": "deepbass", "id": "d", "params": both}]}]}
    assert [x.kind for x in chains.Setup.from_json(json.dumps(solo)).main_chain().blocks] == ["virtualbass"]


def test_bypass():
    """VST/DSP 바이패스: VST 와 DSP 를 모두 빼고, 블록(EQ) · 자동 노멀라이즈 · 리미터는 그대로."""
    N, folder = chains.Block.new, Path(tempfile.mkdtemp())
    s = chains.Setup(limiter=True, chains=[chains.Chain(blocks=[N("peq", filters=[chains.new_filter(fc=1234, gain=3)]), N("vst", name="P", path="C:\\p.vst3", kind="VST3")]
                                                        + [N(k) for k in chains.DSP_KINDS])])
    words = ("VSTPlugin", "VitalDSP:", "LSC", "BassHarmonics:", "Tube:", "DeEsser:", "LoudnessCorrection:", "Convolution:")
    text = chains.build_text(s, folder)[0]
    assert all(w in text for w in words), [w for w in words if w not in text]
    s.vst_bypass = True
    text = chains.build_text(s, folder)[0]
    assert not any(w in text for w in words) and all(w in text for w in ("Fc 1234 ", "LevelMatch: On", "Limiter:"))
    from app.core.fr import GRID
    eq = chains.Setup(chains=[chains.Chain(blocks=[s.main_chain().blocks[0]])])
    draw = [chains.chain_response(x, x.main_chain(), GRID, folder) for x in (s, eq)]
    assert np.allclose(draw[0].db["L"], draw[1].db["L"]) and chains.auto_preamp_db(s, folder) == chains.auto_preamp_db(eq, folder)
    assert chains.Setup.from_json(s.to_json()).vst_bypass


def test_tube():
    """딸깍 진공관: 엔진 줄, 음색 곡선 = 엔진, 왜곡 표 = 엔진의 곡선표, 예전 종류의 값은 버림, 모드마다."""
    import re
    from app.core import tube
    from app.core.fr import GRID
    N, folder = chains.Block.new, Path(tempfile.mkdtemp())
    b = N("tube")
    s = chains.Setup(chains=[chains.Chain(), chains.Chain(GUID, "DAC", True, [N("deesser"), b, N("deepbass"), N("vital")])])
    c = s.chains[1]
    chains.settle_dsp(c)
    text = lambda x=s: chains.build_text(x, folder)[0]         # noqa: E731
    where = [text().index(x) for x in ("VitalDSP:", "LSC", "Tube: Warm 30 Clear 0", "DeEsser:")]
    assert where == sorted(where) and "Tube:" not in chains.raw_text(s, folder)[0] and b.label() == "딸깍 진공관 · 따뜻함 30 · 또렷함 0"
    b.params.update(warm=0)
    assert "Tube:" not in text(), "0 · 0 이면 아무 줄도 없음"
    b.params.update(warm=999, clear=-5)
    assert "Tube: Warm 100 Clear 0" in text()
    old = json.loads(s.to_json())
    old["chains"][1]["blocks"][2]["params"] = {"type": 1, "pentode": 60, "mix": 100, "ch": ""}
    assert chains.dsp_block(chains.Setup.from_json(json.dumps(old)).chains[1], "tube").params == {"warm": 30, "clear": 0, "ch": ""}
    a = chains.add_mode(c, "가")
    b.params.update(warm=20, clear=40)
    z = chains.add_mode(c, "나")
    assert ["Warm 20 Clear 40" in text(chains.with_mode(s, GUID, m.id)) for m in (a, z)] == [False, True]
    # 음색: 그래프 = 엔진 (배음은 빼고 재짐)
    for clear in (0, 35, 100):
        u = chains.Setup(chains=[chains.Chain(blocks=[N("tube", warm=60, clear=clear)])])
        want = chains.chain_response(u, u.main_chain(), GRID, folder).db["L"]
        if CHECK.is_file():
            cfg = folder / "t.txt"
            cfg.write_text(text(u), "utf-8")
            for rate in (44100, 48000, 192000):
                out, resp = _check(cfg, GUID, (100, 1000, 3000, 7000, 12000), rate)
                off = {f: round(resp[(0, 0, float(f))] - float(np.interp(f, GRID, want)), 2) for f in (100, 1000, 3000, 7000, 12000)}
                assert "errors=0" in str(out) and "unknown" not in str(out).lower() and max(map(abs, off.values())) < 0.35, (clear, rate, off)      # 그래프의 식은 엔진 표를 어림한 것
        assert abs(chains.auto_preamp_db(u, folder) + max(0.0, float(want.max()))) < 0.01
    # 왜곡 표는 엔진의 곡선으로 계산한 것
    src = (ROOT / "engine" / "core" / "TubeTables.h").read_text("utf-8")
    curves = np.array([[float(v[:-1]) for v in re.findall(r"-?[\d.]+(?:e-?\d+)?f", r)] for r in re.findall(r"\{(-?\d[^{}]*)\}", src[src.index("kTubeCurves["):])])
    assert curves.shape == (21, 81)
    soft = re.search(r"kTubeSoft\[.*?= \{(.*?)\};", src, re.S).group(1)
    soft = [[float(v) for v in r.split(",")] for r in re.findall(r"\{([^{}]*)\}", soft)]
    assert len(soft) == 6 and tuple(soft[1]) == tube.SOFT, "고음 덜기 = 엔진 표의 48 kHz 줄"
    x0, t = np.sinh(np.linspace(-1, 1, 81) * np.arcsinh(16)) / 4, np.linspace(-5, 5, 2001)
    w = np.exp(-t * t / 2) / np.exp(-t * t / 2).sum()
    for i in (0, 6, 20):
        for j, db in enumerate(range(-40, 1, 5)):
            x = t * 10 ** (db / 20)
            y = np.interp(x, x0, curves[i])
            y = y - (w * y).sum()
            rest = y - (w * x * y).sum() / (w * x * x).sum() * x
            assert abs(100 * np.sqrt((w * rest * rest).sum() / (w * y * y).sum()) - tube.DIST[i][j]) < 0.02, (i, db)
    d = [tube.distortion({"warm": v, "clear": 0}) for v in range(0, 101, 5)]
    assert d[0] == 0 and d == sorted(d) and d[6] < tube.LAMPS[0] and d[20] > tube.LAMPS[1]
    assert tube.distortion({"warm": 30}, -40) < 0.4 < 7 < tube.distortion({"warm": 30}, -10) and tube.distortion({"warm": 30, "clear": 80}) > tube.distortion({"warm": 30})


def test_menu_plugins():
    """VST 고르기 메뉴: 같은 플러그인의 VST3 가 있으면 VST2 는 안 보임."""
    ps = [Path(x) for x in ("C:/V3/Foo.vst3", "C:/V3/Bar.vst3", "C:/V2/foo.dll", "C:/V2/Bar_x64.dll", "C:/V2/Only.dll", "C:/V2/Bar (64-bit).dll", "C:/V2/Bar 2.dll")]
    assert [p.name for p in engine_ctl.menu_plugins(ps)] == ["Foo.vst3", "Bar.vst3", "Only.dll", "Bar 2.dll"]
    assert [p.name for p in engine_ctl.menu_plugins(ps[2:3])] == ["foo.dll"]


def test_song_level():
    """자동 노멀라이즈: LUFS, 처음 듣는 곡은 막기만, 다시 틀면 제 크기, 키우는 한도, 저장."""
    from app.audio.loudness import integrated_lufs
    from app.core import song_level as sl
    from app.core.now_playing import State
    import numpy as np
    ms = lambda lufs: 10 ** ((lufs + 0.691) / 10)            # noqa: E731
    path = Path(tempfile.mkdtemp()) / "l.json"
    # 앱의 LUFS 계산과 같은 값 (조용한 부분은 빼고)
    rng, fs = np.random.default_rng(0), 48000
    x = rng.normal(0, 0.1, (fs * 6, 2))
    x[fs * 2:fs * 3] *= 0.01
    from scipy.signal import sosfilt
    from app.audio.loudness import K_SOS_48K
    y = sosfilt(K_SOS_48K, x, axis=0).reshape(60, -1, 2)
    got, sec = sl.integrated([(float(np.mean(np.sum(b ** 2, axis=1))), 1.0) for b in y])
    assert abs(got - integrated_lufs(x)) < 0.05 and 4 < sec < 5.5 and sl.integrated([(0.0, 0.0)] * 50) == (-70.0, 0.0)

    m = sl.Matcher(sl.Store(path))
    t = [100.0]

    def play(title, lufs, secs, peak=0.9, pos=0.0, dur=60.0, app="a", loud=None):
        out = None
        for i in range(int(secs * 4)):
            s = State(app, title, "가수", "", True, pos + i / 4, t[0], dur) if title else None
            one = [(ms(lufs), peak)] * (3 if i % 2 else 2)
            if loud is not None and i % 40 == 20:
                one[0] = (ms(loud), peak)
            m.feed(s, one, t[0])
            out = m.want(-14.0)
            t[0] += 0.25
        return out                                            # (크기, ms, 막을 크기, 곡 번호, 나온 ms, 재생 중)
    first = play("큰 곡", -8, 2)
    assert first[0] == 0 and first[2] == -14 + sl.GUARD_DB and first[5]
    now = play("큰 곡", -8, 58, pos=2)
    assert now[0] == 0 and now[3] == first[3], "처음 듣는 동안은 엔진이 큰 소리만 막고, 크기는 안 바뀜"
    # 같은 곡을 바로 다시: 제 크기
    again = play("큰 곡", -8, 1)
    assert abs(again[0] + 6) < 0.05 and again[3] == now[3] + 1 and again[1] == 300
    assert play("작은 곡", -20, 0.5, peak=0.4)[0] == 0
    play("작은 곡", -20, 58, peak=0.4, pos=0.5, loud=-15)
    m2 = sl.Matcher(sl.Store(path))
    m2.feed(State("a", "큰 곡", " 가수 ", "", True, 0, t[0], 60), [], t[0])
    m2.feed(State("a", "큰 곡", "가수", "", True, 0, t[0], 60), [], t[0] + 0.3)
    assert abs(m2.gain(-14) + 6) < 0.05 and m2.song_ms == 300 and abs(m2.gain(-18) + 10) < 0.05, "들어 본 곡은 처음부터"
    assert abs(play("큰 곡", -8, 1)[0] + 6) < 0.05                 # 앞 곡을 저장하고 옴
    g = play("작은 곡", -20, 1, peak=0.4)
    assert abs(g[0] - 5.9) < 0.05, "끝까지 들어 본 작은 곡은 키움 (-19.9 LUFS, 피크 -8 dB)"
    k = sl.key_of(State("a", "작은 곡", "가수"))
    assert abs(m.store.songs[k][4] + 15) < 0.05 and abs(g[2] + 7.1) < 0.05, "그 곡의 가장 큰 곳(-15 + 5.9)보다 2 dB 위까지는 안 건드림"
    m.store.songs[k][1] = -3.0
    assert m.gain(-14) == 2.0, "피크 -1 dBFS 까지만"
    m.store.songs[k][3] = False
    assert m.gain(-14) == 0.0, "끝까지 안 들었으면 안 키움"
    # 다른 앱의 같은 곡은 따로, 조금만 다시 들은 것은 안 덮어씀
    assert play("큰 곡", -14, 1, app="b")[0] == 0
    play("큰 곡", -30, 25, app="a")
    m.finish()
    assert abs(m.store.songs[sl.key_of(State("a", "큰 곡", "가수"))][0] + 8) < 0.05
    # 한 곡 반복 · 긴 방송: 끝없이 안 쌓이고, 한 바퀴 돌면 들어 본 곡이 됨
    play("반복", -10, 190, app="c")
    assert len(m.slots) < 700 and m.known is not None and abs(m.gain(-14) + 4) < 0.05
    play("방송", -10, 1500, app="c", dur=0.0)
    assert len(m.slots) < 12100 and m.known is not None and not m.known[3]
    # 멈춘 동안은 안 재고 안 막음 · 곡이 끝나면 잠시 뒤 원래 크기
    assert play("새 곡", -30, 1)[0] == 0
    n = len(m.slots)
    m.feed(State("a", "새 곡", "가수", "", False, 1, t[0], 60), [(1.0, 1.0)] * 5, t[0])
    assert len(m.slots) == n and not m.want(-14)[5]
    play("큰 곡", -8, 1)
    assert play("", -30, 5)[0] < -5 and play("", -30, 8)[:3] == (0.0, 3000, 0.0)
    path.write_text('{"old": [-9, -1, 60, true]}', "utf-8")
    assert sl.Store(path).songs == {"old": [-9.0, -1.0, 60.0, True, 3.0]}
    path.write_text('{"a": [1], "b": ["x", 0, 0, 0]}', "utf-8")
    assert sl.Store(path).songs == {}


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    print(f"{n} passed")
