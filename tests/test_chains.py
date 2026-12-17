"""장치별 처리 체인: 저장·옮기기·엔진 설정 (엔진으로 실제 읽어 봄)."""
import json
import os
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
    """Vital DSP: 설정 줄 · 파이썬 응답 = 엔진 · 음량 맞춤 · 원음과 비교 · 자동 프리앰프."""
    import numpy as np
    from app.core import apo_response as ar, vital
    from app.core.fr import GRID
    assert chains.DSP_KINDS[0] == "vital"
    b = chains.Block.new("vital")
    assert vital.line(b.params).startswith("VitalDSP: Process 50 Bass 0 BassComp 0 MidHi 2000 LCFreq 8000 LCGain 0 ")
    off = {**vital.DEFAULTS, "mid_hi_on": 0, "process": 100}
    assert " MidHiOn 0 " in vital.line(off) and vital.trim_db(off) == 0
    assert vital.clean({"process": "x", "bass": 999, "mid_hi": float("nan")})["bass"] == 100
    assert vital.trim_db({**vital.DEFAULTS, "process": 0, "lc_gain": 0}) == 0
    deep = {**vital.DEFAULTS, "process": 100, "bass": -100}
    assert vital.trim_db(deep) < -6
    # 저음 컴프레서가 눌러 줄 만큼은 음량 맞춤에서 덜 내림 (안 그러면 켰을 때 작아짐), 자동 프리앰프도 눌린 저음 기준
    trims = [vital.trim_db({**deep, "bass_comp": c}) for c in (0, 20, 50, 100)]
    assert trims == sorted(trims) and trims[2] > trims[0] + 5
    pres = [chains.auto_preamp_db(chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("vital", **{**deep, "bass_comp": c})])]), Path("."))
            for c in (0, 50, 100)]
    assert pres[1] > pres[0] - 5 and pres[2] > -8, pres
    info = _info("vital")
    folder = chains.folder_of(info)
    folder.mkdir(parents=True, exist_ok=True)
    exe = engine_ctl.check_exe()
    for p in ({}, {"process": 100, "bass": -80, "mid_hi_on": 0}, {"process": 100, "bass": 100, "mid_hi": 1000.0}, {"process": 80, "bass": -90, "lc_gain": 100, "lc_freq": 2000.0},
              {"process": 100, "bass": 0, "mid_hi": 22000.0, "harmonics": 100, "bass_comp": 100}):
        s = chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("vital", **p)])])
        text, notes = chains.build_text(s, folder)
        assert "VitalDSP:" in text and not notes
        r = chains.chain_response(s, s.main_chain(), GRID, folder)
        if exe is not None:
            f = folder / "v.txt"
            f.write_text(text, "utf-8")
            db, err = ar.engine_response(f, GRID, "", 2)
            assert db is not None, err
            assert np.max(np.abs(db["L"] - r.db["L"])[GRID > 40]) < 0.1, p
        pre = chains.auto_preamp_db(s, folder)
        assert abs(pre + max(0.0, float(np.max(r.db["L"])))) < 0.02
        s.vital_ab = True                                          # 비교 중: 빼고, 프리앰프는 그대로
        assert "VitalDSP:" not in chains.build_text(s, folder)[0] and chains.auto_preamp_db(s, folder) == pre
        assert chains.Setup.from_json(s.to_json()).vital_ab
    s = chains.Setup(chains=[chains.Chain(blocks=[chains.Block.new("vital", expander=100)])])
    wide = chains.auto_preamp_db(s, folder)
    s.main_chain().blocks[0].params["expander"] = 0
    assert abs(wide - chains.auto_preamp_db(s, folder) + 3.52) < 0.02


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
    if CHECK.is_file():                                   # 엔진도 그대로 읽음
        spk.enabled, hp.children[0].enabled = True, True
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


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    print(f"{n} passed")
