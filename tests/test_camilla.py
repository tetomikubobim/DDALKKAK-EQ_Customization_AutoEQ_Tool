"""CamillaDSP yml → EqualizerAPO 문법 변환 (엔진으로 실제 응답 확인). 실제 CamillaDSP 와의 비교는 개발 중 따로 했음 (0.0001 dB)."""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import engine_ctl  # noqa: E402
from app.core.camilla import convert, _butter_qs  # noqa: E402

CHECK = ROOT / "engine" / "out" / "DdkCheck.exe"


def F(t, **p):
    return {"type": t, "parameters": p}


def _yml(cfg: dict) -> Path:
    import yaml
    d = Path(tempfile.mkdtemp())
    p = d / "c.yml"
    p.write_text(yaml.safe_dump(cfg, allow_unicode=True), "utf-8")
    return p


def _resp(yml: Path, freqs) -> tuple[dict, list]:
    c = convert(yml)
    d = yml.parent
    for n, b in c.generated.items():
        (d / n).write_bytes(b)
    (d / "conv.txt").write_text(c.text, "utf-8")
    out = subprocess.run([str(CHECK), str(d / "conv.txt"), "--response", ",".join(f"{f:.6f}" for f in freqs)],
                         capture_output=True).stdout.decode()
    r: dict = {}
    errs = []
    for ln in out.splitlines():
        p = ln.split("\t")
        if p[0] == "response":
            r.setdefault((int(p[1]), int(p[2])), []).append(float(p[4]))
        elif p[0] == "error":
            errs.append(ln)
    return {k: np.array(v) for k, v in r.items()}, errs + c.warnings


def _base(filters, mixers, pipeline):
    return {"devices": {"samplerate": 48000, "capture": {"channels": 2}, "playback": {"channels": 2}},
            "filters": filters, "mixers": mixers, "pipeline": pipeline}


def test_butterworth_qs():
    qs, first = _butter_qs(4)
    assert not first and np.allclose(sorted(qs), [0.5411961, 1.3065630], atol=1e-6)
    qs, first = _butter_qs(3)
    assert first and np.allclose(qs, [1.0])


def test_crossover_and_gains():
    if not CHECK.is_file():
        print("  (DdkCheck 없음 — 건너뜀)")
        return
    freqs = np.array([50.0, 80.0, 300.0, 1000.0, 2000.0, 5000.0, 15000.0])
    cfg = _base(
        {"lr4hp": F("BiquadCombo", type="LinkwitzRileyHighpass", freq=2000, order=4),
         "lr4lp": F("BiquadCombo", type="LinkwitzRileyLowpass", freq=2000, order=4),
         "bw3": F("BiquadCombo", type="ButterworthHighpass", freq=80, order=3),
         "lin": F("Gain", gain=0.5, scale="linear"),
         "lsfo": F("Biquad", type="LowshelfFO", freq=300, gain=4)},
        {"split": {"channels": {"in": 2, "out": 3}, "mapping": [
            {"dest": 0, "sources": [{"channel": 0, "gain": 0}]},
            {"dest": 1, "sources": [{"channel": 0, "gain": 0}]},
            {"dest": 2, "sources": [{"channel": 1, "gain": 0}]}]},
         "sum": {"channels": {"in": 3, "out": 2}, "mapping": [
             {"dest": 0, "sources": [{"channel": 0}, {"channel": 1}]},
             {"dest": 1, "sources": [{"channel": 2, "gain": -6, "inverted": True}]}]}},
        [{"type": "Mixer", "name": "split"},
         {"type": "Filter", "channels": [0], "names": ["lr4hp"]},
         {"type": "Filter", "channels": [1], "names": ["lr4lp"]},
         {"type": "Filter", "channels": [2], "names": ["bw3", "lin"]},
         {"type": "Mixer", "name": "sum"}])
    r, errs = _resp(_yml(cfg), freqs)
    assert not errs, errs
    assert np.max(np.abs(r[(0, 0)])) < 0.01, r[(0, 0)]                 # LR4 합 = 평탄 (전역통과)
    bw = r[(1, 1)] - (-6.0 + 20 * np.log10(0.5))
    assert abs(bw[1] + 3.0103) < 0.01 and abs(bw[-1]) < 0.01, bw        # 버터워스 3차: fc 에서 -3 dB
    assert np.all(r[(0, 1)] < -200) and np.all(r[(1, 0)] < -200)

    cfg2 = _base({"lsfo": F("Biquad", type="LowshelfFO", freq=300, gain=4),
                  "v": F("Conv", type="Values", values=[0.5, 0.25]),
                  "d": F("Delay", delay=0), "mute": F("Gain", gain=0, mute=True)}, {},
                 [{"type": "Filter", "channels": [0], "names": ["lsfo", "v", "d"]},
                  {"type": "Filter", "channels": [1], "names": ["mute"]}])
    r, errs = _resp(_yml(cfg2), np.array([5.0, 300.0, 20000.0]))
    assert not errs, errs
    want = 20 * np.log10(np.abs(0.5 + 0.25 * np.exp(-2j * np.pi * np.array([5.0, 300.0, 20000.0]) / 48000)))
    got = r[(0, 0)] - want
    assert abs(got[0] - 4) < 0.05 and abs(got[1] - 2) < 0.05 and abs(got[2]) < 0.05, got   # 1차 셸프: 중간점 = 반
    assert np.all(r[(1, 1)] < -200)


def test_unsupported_and_missing():
    cfg = _base({"c": F("Conv", type="Wav", filename="C:\\nowhere\\x.wav"),
                 "lim": {"type": "Limiter", "parameters": {"clip_limit": -1}},
                 "free": F("Biquad", type="Free", a1=-1.5, a2=0.6, b0=0.1, b1=0.0, b2=0.0)}, {},
                [{"type": "Filter", "channels": [0], "names": ["c", "lim", "free"]},
                 {"type": "Processor", "name": "comp"}])
    c = convert(_yml(cfg))
    assert c.missing == ["C:\\nowhere\\x.wav"]
    assert any("Limiter" in w for w in c.warnings) and any("Free" in w for w in c.warnings)
    assert any("Processor" in w for w in c.warnings)
    assert "Filter: ON IIR Order 2 Coefficients 0.1 0 0 1 -1.5 0.6" in c.text


def test_import_yml():
    d = Path(tempfile.mkdtemp())
    ir = d / "ir.wav"
    import struct
    data = struct.pack("<2f", 0.5, 0.0)
    ir.write_bytes(b"RIFF" + struct.pack("<I", 36 + len(data)) + b"WAVEfmt " +
                   struct.pack("<IHHIIHH", 16, 3, 1, 48000, 192000, 4, 32) + b"data" + struct.pack("<I", len(data)) + data)
    cfg = _base({"fir": F("Conv", type="Wav", filename="D:\\gone\\ir.wav")}, {},   # 옛 절대 경로 → yml 옆에서 찾음
                [{"type": "Filter", "channels": [0, 1], "names": ["fir"]}])
    yml = d / "speaker.yml"
    import yaml
    yml.write_text(yaml.safe_dump(cfg), "utf-8")
    cfgdir = Path(tempfile.mkdtemp())
    info = engine_ctl.EngineInfo(installed=True, config_path=str(cfgdir / "config" / "config.txt"))
    r = engine_ctl.import_and_mark(yml, info)
    assert r.name == "speaker" and not r.missing and not r.warnings, (r.missing, r.warnings)
    assert (r.folder / "ir.wav").is_file() and "MultiConvolution: 1=0 ir.wav" in r.main.read_text("utf-8")
    if CHECK.is_file():
        out = subprocess.run([str(CHECK), str(r.main), "--response", "1000"], capture_output=True).stdout.decode()
        v = [float(ln.split("\t")[4]) for ln in out.splitlines() if ln.startswith("response\t1\t1")]
        assert abs(v[0] - 20 * np.log10(0.5)) < 1e-3, out


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    print(f"{n} passed")
