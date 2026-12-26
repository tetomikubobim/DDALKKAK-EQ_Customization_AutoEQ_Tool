"""딸깍EQ 엔진(C++)과 앱(파이썬)이 같은 소리를 내는지 + 엔진 제어 모듈. engine\\out\\DdkCheck.exe 가 없으면 건너뜀."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["APPDATA"] = tempfile.mkdtemp()             # chains.save 가 백업을 남기므로 사용자의 진짜 폴더를 안 쓰게

from app.core import engine_ctl  # noqa: E402
from app.core.balance import ChannelEQ  # noqa: E402
from app.core.export import equalizer_apo_text  # noqa: E402
from app.core.filters import Biquad, chain_response_db  # noqa: E402
from app.core.spatial import SpatialProcessor, default_model  # noqa: E402

CHECK = ROOT / "engine" / "out" / "DdkCheck.exe"
FREQS = np.geomspace(20, 20000, 41)
EQ = [Biquad("LSC", 105, 6.5, 0.7), Biquad("PK", 210, -2.3, 1.4), Biquad("PK", 3100, 4.2, 2.1),
      Biquad("PK", 6200, -5.5, 4.0), Biquad("HSC", 10000, -3.0, 0.7), Biquad("PK", 900, 0.01, 1.0)]


def _check(text: str, *args) -> tuple[dict, list[str]]:
    """config 텍스트를 엔진으로 → {(입력, 출력): dB 배열}, 진단 줄."""
    d = Path(tempfile.mkdtemp())
    cfg = d / "config.txt"
    cfg.write_text(text, encoding="utf-8")
    r = subprocess.run([str(CHECK), str(cfg), "--rate", "48000", "--response", ",".join(f"{f:.6f}" for f in FREQS),
                        *args], capture_output=True)
    resp: dict = {}
    diags = []
    for line in r.stdout.decode("utf-8").splitlines():
        p = line.split("\t")
        if p[0] == "response":
            resp.setdefault((int(p[1]), int(p[2])), []).append(float(p[4]))
        elif p[0] in ("error", "warning", "note"):
            diags.append(line)
    return {k: np.array(v) for k, v in resp.items()}, diags


def _skip() -> bool:
    if not CHECK.is_file():
        print("  (engine\\out\\DdkCheck.exe 없음 — 건너뜀)")
        return True
    return False


def test_plain_eq_matches_app():
    if _skip():
        return
    text = equalizer_apo_text(EQ, "test")
    resp, diags = _check(text)
    assert not diags, diags
    pre = float(next(ln for ln in text.splitlines() if ln.startswith("Preamp:")).split()[1])
    want = pre + chain_response_db([f for f in EQ if abs(f.gain) >= 0.05], FREQS)
    for c in (0, 1):
        err = np.max(np.abs(resp[(c, c)] - want))
        assert err < 0.02, (c, err)
        assert np.all(resp[(c, 1 - c)] < -200)


def test_balance_channels_match_app():
    if _skip():
        return
    chans = (ChannelEQ(-0.8, [Biquad("PK", 4000, -1.5, 2.0)]), ChannelEQ(0.0, []))
    text = equalizer_apo_text(EQ, "bal", channels=chans)
    resp, diags = _check(text)
    assert not diags, diags
    pre = float(next(ln for ln in text.splitlines() if ln.startswith("Preamp:")).split()[1])
    base = pre + chain_response_db([f for f in EQ if abs(f.gain) >= 0.05], FREQS)
    assert np.max(np.abs(resp[(0, 0)] - (base + chans[0].response_db(FREQS)))) < 0.02
    assert np.max(np.abs(resp[(1, 1)] - base)) < 0.02


def test_crossfeed_matches_app():
    if _skip():
        return
    m = default_model()
    assert m is not None
    text = equalizer_apo_text(EQ, "xf", spatial=m)
    resp, diags = _check(text)
    assert not diags, diags
    pre = float(next(ln for ln in text.splitlines() if ln.startswith("Preamp:")).split()[1])
    eq = pre + chain_response_db([f for f in EQ if abs(f.gain) >= 0.05], FREQS)
    # 앱의 실시간 처리기로 임펄스 응답 (L 에만 임펄스)
    n = 1 << 16
    x = np.zeros((n, 2))
    x[0, 0] = 1.0
    y = SpatialProcessor(m, 48000).process(x)
    k = np.exp(-2j * np.pi * np.outer(FREQS / 48000, np.arange(n)))
    ipsi = 20 * np.log10(np.abs(k @ y[:, 0]))
    contra = 20 * np.log10(np.abs(k @ y[:, 1]))
    e1 = np.max(np.abs(resp[(0, 0)] - (ipsi + eq)))
    e2 = np.max(np.abs(resp[(0, 1)] - (contra + eq)))
    assert e1 < 0.05 and e2 < 0.05, (e1, e2)


def test_parse_list_and_commands():
    text = ("#\tid\tdevice\tconnection\tdefault\tLFX\tGFX\tSFX\tMFX\tEFX\tattached\tbackup\n"
            "device\t{8e8788ea-b71d-4344-bcad-eeae48a60c06}\tSMSL USB DAC\t스피커\t1\t\t\tequalizerapo\t\tequalizerapo\t0\t0\n"
            "device\t{e6e3c705-a659-44ce-a5f6-c08d55621003}\tVB-Audio Virtual Cable\tCABLE In 16ch\t0\t\t\tddalkkak\tddalkkak"
            "\t\t1\t1\n"
            "engine\tinstalled\tC:\\Program Files\\DDALKKAK_EQ\\engine\tC:\\ProgramData\\DDALKKAK_EQ\\config\\config.txt"
            "\tprotectedAudioDG=1\n")
    devs, info = engine_ctl.parse_list(text)
    assert len(devs) == 2 and devs[0].default and devs[0].others == ["equalizerapo"]
    assert devs[0].label == "스피커 (SMSL USB DAC)" and not devs[0].attached
    assert devs[1].attached and devs[1].backup and devs[1].slots == {"SFX": "ddalkkak", "MFX": "ddalkkak"}
    assert info.installed and info.protected_dg == 1 and info.config_path.endswith("config.txt")
    args = engine_ctl.build_commands(attach=["{a}", "{b}"], detach=["{c}"], mode="lfx-gfx")
    assert args == ["attach", "{a}", "lfx-gfx", ";", "attach", "{b}", "lfx-gfx", ";", "detach", "{c}"]
    assert engine_ctl.build_commands(attach=["{a}"], mode="bogus") == ["attach", "{a}", "sfx-mfx"]
    assert engine_ctl.build_commands(uninstall=True, attach=["{a}"]) == ["uninstall"]
    devs, _i = engine_ctl.parse_list("asio\t{w1}\tUSB DAC ASIO\t{t1}\t0\t1\nasio\t{w2}\tGone\t{t2}\t1\t0\n")
    assert [(d.kind, d.label, d.attached, d.present) for d in devs] == [
        ("asio", "ASIO · USB DAC ASIO", False, True), ("asio", "ASIO · Gone", True, False)]
    assert engine_ctl.build_commands(attach=[devs[0]], detach=[devs[1]]) == ["asio-attach", "{w1}", ";", "asio-detach", "{w2}"]
    assert engine_ctl._quote("C:\\Program Files\\x.dll") == '"C:\\Program Files\\x.dll"'


def test_write_profile_and_status():
    d = Path(tempfile.mkdtemp())
    info = engine_ctl.EngineInfo(installed=True, config_path=str(d / "config" / "config.txt"))
    cfg = engine_ctl.write_profile("Preamp: -3 dB\n", True, info)
    assert cfg.read_text("utf-8").count("Include:") == 1 and engine_ctl.is_enabled(info), "user.txt 는 줄이 있을 때만"
    assert (d / "config" / "chains.txt").read_text("utf-8").count("Include: profile.txt") == 1, "처음엔 체인 = 프로필"
    assert (d / "config" / "profile.txt").read_text("utf-8") == "Preamp: -3 dB\n"
    (d / "config" / "user.txt").write_text("# mine\nPreamp: -1 dB\n", "utf-8")
    engine_ctl.set_enabled(False, info)
    assert not engine_ctl.is_enabled(info) and "Include: user.txt" in cfg.read_text("utf-8"), "예전에 넣어 둔 줄은 계속 읽음"
    engine_ctl.write_profile("Preamp: -4 dB\n", True, info)
    assert (d / "config" / "user.txt").read_text("utf-8").startswith("# mine"), "user.txt 는 그대로"
    (d / "config" / "user.txt").write_text("# only a comment\n", "utf-8")
    engine_ctl.write_profile("Preamp: -4 dB\n", True, info)
    assert "user.txt" not in cfg.read_text("utf-8"), "빈 user.txt 는 안 읽음"
    sd = d / "status"
    sd.mkdir()
    (sd / "e6e3c705-a659-44ce-a5f6-c08d55621003_post-mix.txt").write_text(
        "device=VB-Audio Virtual Cable\nsampleRate=48000\nchannels=16\nloaded=2026-12-14 20:00:00\nerrors=1\n"
        "error\tconfig.txt:3\tFilter: bad\n", "utf-8")
    st = engine_ctl.read_status(info)
    assert len(st) == 1 and st[0].guid == "{e6e3c705-a659-44ce-a5f6-c08d55621003}" and st[0].stage == "post-mix"
    assert st[0].channels == 16 and st[0].errors == 1 and st[0].messages[0] == ("error", "config.txt:3", "Filter: bad")
    # 부하 기록: 상태로 잘못 읽지 않고, 따로 읽힘 · 오래되면 None
    lp = sd / "e6e3c705-a659-44ce-a5f6-c08d55621003_post-mix_load.txt"
    lp.write_text("time=x\nperiodMs=10.000\navgPct=14.9\np50Pct=14\np99Pct=28\np999Pct=31\nmaxMs=3.414\nover=0\n"
                  "totalBlocks=500\ntotalOver=0\ntotalMaxMs=3.414\n", "utf-8")
    assert len(engine_ctl.read_status(info)) == 1, "부하 파일은 장치 상태가 아님"
    ld = engine_ctl.read_load("{E6E3C705-a659-44ce-a5f6-c08d55621003}", info=info)
    assert ld and ld.p999_pct == 31 and abs(ld.max_pct - 34.14) < 0.01 and ld.level == "ok", ld
    assert engine_ctl.load_text(ld) == "엔진 CPU 15%", engine_ctl.load_text(ld)
    import time as _t
    assert engine_ctl.read_load("{e6e3c705-a659-44ce-a5f6-c08d55621003}", info=info, now=_t.time() + 30) is None
    old = engine_ctl.read_load("{e6e3c705-a659-44ce-a5f6-c08d55621003}", info=info, now=_t.time() + 30, keep_stale=True)
    assert old.stale and engine_ctl.load_text(old) == "엔진 CPU 15% (마지막 재생 때)"
    bad = engine_ctl.parse_load("periodMs=10\navgPct=50\np999Pct=90\nmaxMs=12\nover=2\ntotalOver=7\n")
    assert bad.level == "over" and engine_ctl.load_text(bad) == "엔진 CPU 50% · 끊김 7번"
    assert engine_ctl.parse_load("periodMs=10\navgPct=20\np999Pct=70\nmaxMs=8\n").level == "busy"
    # 엔진이 2초마다 부하를 써도, 설정을 다시 읽은 것으로 오해하지 않음
    import os as _os
    _os.utime(sd / "e6e3c705-a659-44ce-a5f6-c08d55621003_post-mix.txt", (1, 1))
    assert engine_ctl.wait_for_status("{e6e3c705-a659-44ce-a5f6-c08d55621003}", after=_t.time() - 5, timeout=0.3,
                                      info=info) is None
    # 엔진으로 실제 읽어 봄: 빈 user.txt 는 빠졌으니 -4 만
    if CHECK.is_file():
        r = subprocess.run([str(CHECK), str(cfg), "--response", "1000"], capture_output=True)
        line = [ln for ln in r.stdout.decode().splitlines() if ln.startswith("response\t0\t0")][0]
        assert abs(float(line.split("\t")[4]) + 4.0) < 1e-3, line


def _wav(path: Path, data: np.ndarray, rate: int = 48000):
    import struct
    x = np.asarray(data, "<f4")
    if x.ndim == 1:
        x = x[:, None]
    b = x.tobytes()
    ch = x.shape[1]
    path.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(b)) + b"WAVEfmt " +
                     struct.pack("<IHHIIHH", 16, 3, ch, rate, rate * 4 * ch, 4 * ch, 32) + b"data" +
                     struct.pack("<I", len(b)) + b)


def test_import_preset():
    src = Path(tempfile.mkdtemp()) / "내 프리셋"
    (src / "irs").mkdir(parents=True)
    other = Path(tempfile.mkdtemp())
    _wav(src / "irs" / "half.wav", [0.5, 0, 0])
    _wav(other / "far away.wav", np.array([[1.0, 0.0], [0.0, 0.0]]))
    (src / "sub.txt").write_text("Preamp: -2 dB\n", "utf-8")
    (src / "main.txt").write_text(
        "Include: sub.txt\n"
        "Channel: L\nConvolution: irs\\half.wav\n"
        f"Channel: all\nMultiConvolution: R=1+0 \"{other / 'far away.wav'}\"\n"
        "Include: nothere.txt\n", "cp949")  # ANSI 파일도
    d = Path(tempfile.mkdtemp())
    info = engine_ctl.EngineInfo(installed=True, config_path=str(d / "config" / "config.txt"))
    r = engine_ctl.import_and_mark(src / "main.txt", info)
    assert r.folder.parent.name == "imported" and r.name == "main"
    assert (r.folder / "irs" / "half.wav").is_file() and (r.folder / "far away.wav").is_file()
    assert (r.folder / "sub.txt").is_file() and len(r.missing) == 1 and r.missing[0].endswith("nothere.txt")
    text = r.main.read_text("utf-8")
    assert 'MultiConvolution: R=1+0 "far away.wav"' in text and "Convolution: irs\\half.wav" in text, text
    items = engine_ctl.list_imported(info)
    assert [(i.name, i.enabled) for i in items] == [("main", False)]
    engine_ctl.set_imported_enabled("main", True, info)
    assert engine_ctl.list_imported(info)[0].enabled
    from app.core import chains
    s = chains.Setup()
    s.main_chain().blocks.append(chains.Block.new("preset", name="main"))
    chains.save(s, info)
    # 엔진으로: L = -2 dB × 0.5 (= -8.02 dB), R = -2 dB × (L→0, R ch1=0 + ch0... R 자기 신호 ⊛ (ch1 + ch0) = 1)
    if CHECK.is_file():
        out = subprocess.run([str(CHECK), str(d / "config" / "config.txt"), "--response", "1000"],
                             capture_output=True).stdout.decode()
        resp = {tuple(ln.split("\t")[1:3]): float(ln.split("\t")[4]) for ln in out.splitlines()
                if ln.startswith("response")}
        errs = [ln for ln in out.splitlines() if ln.startswith("error")]
        assert len(errs) == 1 and "nothere" in errs[0], errs
        assert abs(resp[("0", "0")] - (-2 + 20 * np.log10(0.5))) < 1e-3, resp
        assert abs(resp[("1", "1")] - (-2)) < 1e-3, resp
    r2 = engine_ctl.import_and_mark(src / "main.txt", info)
    assert r2.name == "main (2)"
    engine_ctl.remove_imported("main", info)
    assert [i.name for i in engine_ctl.list_imported(info)] == ["main (2)"]
    assert "imported" not in (d / "config" / "presets.txt").read_text("utf-8").split("\n", 1)[1]



def test_import_vst():
    plug = CHECK.parent / "DdkTestGain.vst3"
    src = Path(tempfile.mkdtemp())
    # 묶음 폴더 형식: X.vst3\Contents\x86_64-win\X.vst3
    inner = src / "My Gain.vst3" / "Contents" / "x86_64-win"
    inner.mkdir(parents=True)
    (inner / "My Gain.vst3").write_bytes(plug.read_bytes() if plug.is_file() else b"x")
    (src / "My Gain.vst3" / "Contents" / "extra.dat").write_bytes(b"1")
    sysplug = Path(os.environ["SystemRoot"]) / "System32" / "kernel32.dll"   # 서비스가 읽을 수 있는 곳 (복사 안 함)
    (src / "p.txt").write_text(
        f'VSTPlugin: Library "{inner / "My Gain.vst3"}" ChunkData "AAAAPwAAAAA="\n'
        f'VSTPlugin: Library "{sysplug}" Input Stereo Output Stereo\n'
        'VSTPlugin: ChunkData "AAAA" Library missing.vst3\n', "utf-8")
    d = Path(tempfile.mkdtemp())
    info = engine_ctl.EngineInfo(installed=True, config_path=str(d / "config" / "config.txt"))
    r = engine_ctl.import_preset(src / "p.txt", info)
    lines = r.main.read_text("utf-8").splitlines()
    assert (r.folder / "My Gain.vst3" / "Contents" / "extra.dat").is_file(), r.copied
    assert lines[0] == 'VSTPlugin: Library "My Gain.vst3\\Contents\\x86_64-win\\My Gain.vst3" ChunkData "AAAAPwAAAAA="', lines[0]
    assert str(sysplug) in lines[1]
    assert len(r.missing) == 1 and r.missing[0].endswith("missing.vst3")
    if CHECK.is_file() and plug.is_file():
        (r.folder / "only.txt").write_text(lines[0] + "\n", "utf-8")
        out = subprocess.run([str(CHECK), str(r.folder / "only.txt"), "--response", "1000"],
                             capture_output=True).stdout.decode()
        resp = {tuple(ln.split("\t")[1:3]): float(ln.split("\t")[4]) for ln in out.splitlines()
                if ln.startswith("response")}
        assert "errors=0" in out and abs(resp[("0", "0")] - 20 * np.log10(0.5)) < 1e-3, out



def test_meter_reader():
    """엔진이 쓰는 미터 공유 메모리(engine/apo/Meter.h 와 같은 배치)를 앱이 읽음. 오래되면(소리 없음) None."""
    if sys.platform != "win32":
        return
    import ctypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileMappingW.restype = ctypes.c_void_p
    k.CreateFileMappingW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32,
                                     ctypes.c_wchar_p]
    k.MapViewOfFile.restype = ctypes.c_void_p
    k.MapViewOfFile.argtypes = [ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_size_t]
    k.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    k.CloseHandle.argtypes = [ctypes.c_void_p]
    k.GetTickCount64.restype = ctypes.c_uint64
    assert ctypes.sizeof(engine_ctl._MeterShm) == 24 + 64 + 32 and ctypes.sizeof(engine_ctl._MeterBands) == 8 + 48 * 4
    guid = "{AAAA-%d}" % os.getpid()
    name = f"Local\\DDALKKAK_EQ_meter_aaaa-{os.getpid()}_post-mix"
    h = k.CreateFileMappingW(ctypes.c_void_p(-1), None, 0x04, 0, sum(ctypes.sizeof(x) for x in (engine_ctl._MeterShm, engine_ctl._MeterBands, engine_ctl._MeterLevel)), name)
    assert h
    v = k.MapViewOfFile(h, 0x0002, 0, 0, 0)
    shm = engine_ctl._MeterShm.from_address(v)
    r = engine_ctl.MeterReader()
    try:
        assert r.read(guid) is None, "아직 안 씀"
        shm.magic, shm.version, shm.channels, shm.sampleRate = engine_ctl.METER_MAGIC, 1, 2, 48000
        shm.inPeak[0], shm.inPeak[1], shm.outPeak[0], shm.outPeak[1], shm.clips = 0.5, 0.25, 1.2, 0.1, 3
        shm.tick = k.GetTickCount64()
        lv = r.read(guid)
        assert lv is not None and lv.channels == 2 and lv.sample_rate == 48000 and lv.clips == 3
        assert abs(lv.inp[0] - 0.5) < 1e-6 and abs(lv.out[0] - 1.2) < 1e-6 and len(lv.out) == 2
        assert lv.bands is None, "예전 엔진(버전 1)은 스펙트럼이 없음"
        b = engine_ctl._MeterBands.from_address(v + ctypes.sizeof(engine_ctl._MeterShm))
        shm.version, b.count = 2, 48
        assert r.read(guid).bands is None, "아직 계산 전"
        b.seq, b.v[0], b.v[47], b.v[3] = 1, 0.5, 0.25, float("nan")
        lv = r.read(guid)
        assert len(lv.bands) == 48 and lv.bands[0] == 0.5 and lv.bands[47] == 0.25 and lv.bands[3] == 0.0
        # 버전 3: 자동 노멀라이즈이 잰 칸
        assert r.level(guid) is None and ctypes.sizeof(engine_ctl._MeterLevel) == 8 + 64 * 8
        x = engine_ctl._MeterLevel.from_address(v + ctypes.sizeof(engine_ctl._MeterShm) + ctypes.sizeof(engine_ctl._MeterBands))
        shm.version, x.seq, x.gain, x.v[63], x.peak[0] = 3, 70, -2.5, 0.125, 0.75
        seq, gain, ms, peak = r.level(guid)
        assert (seq, gain, len(ms), ms[63], peak[0]) == (70, -2.5, 64, 0.125, 0.75)
        shm.tick = k.GetTickCount64() - 5000
        assert r.read(guid) is None and r.level(guid) is None, "오래된 값 = 소리 없음"
        shm.tick = k.GetTickCount64()
        assert r.read(guid) is not None and r.read("{other}") is None
    finally:
        r.close()
        k.UnmapViewOfFile(v)
        k.CloseHandle(h)



def test_level_writer():
    """자동 노멀라이즈: 앱이 엔진의 제어 메모리(engine/apo/Level.h 의 CtlShm)에 크기를 씀. 엔진이 없으면 아무 일도 없음."""
    if sys.platform != "win32":
        return
    import ctypes
    import struct
    k = engine_ctl.MeterReader()._k32
    k.CreateFileMappingW.restype = ctypes.c_void_p
    k.CreateFileMappingW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_uint32, ctypes.c_wchar_p]
    guid = "{BBBB-%d}" % os.getpid()
    w = engine_ctl.LevelWriter()
    assert w.write(guid, -3, 100) is False
    h = k.CreateFileMappingW(ctypes.c_void_p(-1), None, 0x04, 0, 72, f"Local\\DDALKKAK_EQ_ctl_bbbb-{os.getpid()}_post-mix")
    v = k.MapViewOfFile(h, 0x0002, 0, 0, 0)
    try:
        assert ctypes.sizeof(engine_ctl._CtlShm) in (64, 72) and w.write(guid, -3, 100) is False, "엔진이 아직 준비 안 됨"
        ctypes.memmove(v, struct.pack("<II", engine_ctl.CTL_MAGIC, 1), 8)
        assert w.write(guid, -3.5, 150) and w.write(guid.upper(), -3.5, 150) and len(w._open) == 1
        gain, glide, tick = struct.unpack("<fIQ", ctypes.string_at(v + 8, 16))
        assert (gain, glide) == (-3.5, 150) and abs(tick - k.GetTickCount64()) < 1000
    finally:
        w.close()
        k.UnmapViewOfFile(v)
        k.CloseHandle(h)


def test_engine_update_detect():
    """설치된 엔진 DLL 과 앱의 엔진이 다르면 '업데이트' (설치 + 오디오 다시 시작 — 장치 연결은 그대로)."""
    d = Path(tempfile.mkdtemp())
    (d / engine_ctl.SETUP_EXE).write_bytes(b"MZ")
    (d / engine_ctl.ENGINE_DLL).write_bytes(b"new engine")
    old_dir, old_dll = engine_ctl.engine_dir, engine_ctl.installed_dll
    try:
        engine_ctl.engine_dir = lambda: d
        cur, asio = d / "installed.dll", [None]
        engine_ctl.installed_dll = lambda value="EngineDll": {"EngineDll": cur, "AsioDll": asio[0]}[value]
        cur.write_bytes(b"old engine")
        assert engine_ctl.engine_outdated()
        cur.write_bytes(b"new engine")
        assert not engine_ctl.engine_outdated()
        (d / engine_ctl.ASIO_DLL).write_bytes(b"new asio")
        assert not engine_ctl.engine_outdated(), "ASIO 를 안 쓰면 상관없음"
        asio[0] = d / "asio_installed.dll"
        asio[0].write_bytes(b"old asio")
        assert engine_ctl.engine_outdated(), "감싸 둔 ASIO DLL 이 예전 것"
        engine_ctl.installed_dll = lambda value="": None
        assert not engine_ctl.engine_outdated(), "설치 안 됨 = 업데이트 아님"
        assert engine_ctl.build_update_commands() == ["install", str(d / engine_ctl.ENGINE_DLL), ";", "restart-audio"]
    finally:
        engine_ctl.engine_dir, engine_ctl.installed_dll = old_dir, old_dll


def test_warnings():
    r = engine_ctl.SetupResult(True, ["ok\tattached", "warning\treplaces\t{x},5\tequalizerapo", "warning\taudio restart failed", "warning\tnew one\tx"])
    t = engine_ctl.warning_texts(r)
    assert len(t) == 2 and "다시 켜" in t[0] and t[1] == "new one x"


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    print(f"{n} passed")
