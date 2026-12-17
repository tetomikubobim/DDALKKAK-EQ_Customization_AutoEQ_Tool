"""스피커 방 측정·보정 (시뮬레이션한 방으로). 엔진에 넣었을 때 응답도 확인."""
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
from scipy.signal import butter, fftconvolve, sosfiltfilt

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.core import roomcorr, roommeas  # noqa: E402
from app.core.fr import GRID, smooth  # noqa: E402
from tests import roomsim  # noqa: E402

CHECK = ROOT / "engine" / "out" / "DdkCheck.exe"
FS = 48000
_M = None


def meas():
    global _M
    if _M is None:
        _M = roomsim.measurement(FS)
    return _M


def test_sweep_deconvolve():
    sw = roommeas.Sweep(FS, seconds=2.0)
    x = sw.signal()
    ir = roomsim.room_ir(roomsim.SPEAKERS[0], roomsim.LISTEN, FS, length_s=0.5)
    rng = np.random.default_rng(3)
    rec = fftconvolve(x, ir)
    rec = rec + rng.standard_normal(len(rec)) * 1e-5
    got = roommeas.deconvolve(rec, x, FS, sw.f1, sw.f2, len(ir))
    a = roommeas.fdw_response(ir, FS)
    b = roommeas.fdw_response(got, FS)
    sel = (GRID >= 25) & (GRID <= 18000)
    assert np.max(np.abs(a[sel] - b[sel])) < 0.3, np.max(np.abs(a[sel] - b[sel]))
    assert roommeas.snr_db(got, FS) > 30


def test_sequence_keeps_relative_delay():
    sw = roommeas.Sweep(FS, seconds=1.0)
    x = sw.signal()
    play, starts = roommeas.plan_playback(x, 2, [0, 1], FS, gap_s=0.6)
    # 두 스피커: 지연 100 / 340 샘플
    h = [np.zeros(2000), np.zeros(2000)]
    h[0][100], h[1][340] = 1.0, 0.5
    rec = fftconvolve(play[:, 0], h[0])[: len(play)] + fftconvolve(play[:, 1], h[1])[: len(play)]
    irs = roommeas.split_irs(rec, sw, starts, 4000)
    assert abs(roommeas.first_arrival(irs[1]) - roommeas.first_arrival(irs[0]) - 240) <= 1
    assert abs(np.max(np.abs(irs[1])) / np.max(np.abs(irs[0])) - 0.5) < 0.05


def test_mic_cal_and_save():
    d = Path(tempfile.mkdtemp())
    (d / "cal.txt").write_text('"Sens Factor =-1.2dB, SERNO: 700"\n20 -2.0\n1000 0\n20000 3.0\n', "utf-8")
    cal = roommeas.read_mic_cal(d / "cal.txt")
    assert len(cal[0]) == 3 and cal[1][2] == 3.0
    m = roommeas.RoomMeasurement(FS, ["L", "R"], [[np.ones(10), np.zeros(10)]], cal, "t")
    m.save(d / "m.npz")
    m2 = roommeas.RoomMeasurement.load(d / "m.npz")
    assert m2.speakers == ["L", "R"] and m2.positions == 1 and np.allclose(m2.irs[0][0], 1) and m2.mic_cal[1][2] == 3.0
    db = roommeas.apply_mic_cal(np.zeros(len(GRID)), cal)
    assert abs(db[np.argmin(abs(GRID - 1000))]) < 0.01 and db[-1] < -2.9


def _avg_db(irs):
    return 10 * np.log10(np.mean([10 ** (roommeas.fdw_response(x, FS) / 10) for x in irs], axis=0))


def _dev(db, tgt, lo=40, hi=12000):
    sel = (GRID >= lo) & (GRID <= hi)
    d = smooth(db, 3)[sel] - tgt[sel]
    return float(np.std(d - d.mean()))


def test_single_correction_flattens_average():
    m = meas()
    tgt = roomcorr.RoomTarget().db(GRID)
    rc = roomcorr.design_single(m, roomcorr.CorrectionOptions(phase=False))
    assert rc.latency == 0 and rc.preamp_db <= 0
    for k in range(2):
        before = _dev(_avg_db([m.irs[p][k] for p in range(m.positions)]), tgt)
        after = _dev(_avg_db([fftconvolve(m.irs[p][k], rc.single[k].fir) for p in range(m.positions)]), tgt)
        assert after < before * 0.65, (k, before, after)
    # 지연 맞추기: 오른쪽이 더 멀면 왼쪽에 지연
    arr = [np.median([roommeas.first_arrival(p[k]) for p in m.irs]) for k in range(2)]
    late = int(np.argmax(arr))
    assert rc.single[late].delay == 0 and abs(rc.single[1 - late].delay - round(abs(arr[1] - arr[0]))) <= 1


def test_phase_correction_keeps_magnitude_and_latency():
    m = meas()
    a = roomcorr.design_single(m, roomcorr.CorrectionOptions(phase=False))
    b = roomcorr.design_single(m, roomcorr.CorrectionOptions(phase=True))
    assert b.latency == 2048
    n = 65536
    f = np.fft.rfftfreq(n, 1 / FS)
    sel = (f > 40) & (f < 10000)
    for k in range(2):
        ma = 20 * np.log10(np.abs(np.fft.rfft(a.single[k].fir, n)[sel]) + 1e-12)
        mb = 20 * np.log10(np.abs(np.fft.rfft(b.single[k].fir, n)[sel]) + 1e-12)
        d = smooth(np.interp(GRID, f[sel], ma - mb), 6)
        g = (GRID > 40) & (GRID < 10000)
        assert np.max(np.abs(d[g])) < 1.5, np.max(np.abs(d[g]))
        # 앞울림은 지연 예산 안에
        h = b.single[k].fir
        assert np.max(np.abs(h[:1024])) < 0.05 * np.max(np.abs(h))


def _lf_decay(y):
    sos = butter(4, [30, 150], "bandpass", fs=FS, output="sos")
    e = sosfiltfilt(sos, y) ** 2
    pk = int(np.argmax(e))
    early = e[max(0, pk - int(0.02 * FS)):pk + int(0.05 * FS)].sum()
    late = e[pk + int(0.15 * FS):pk + int(0.5 * FS)].sum()
    return 10 * np.log10(late / early)


def test_art_reduces_bass_decay():
    m = meas()
    single = roomcorr.design_single(m, roomcorr.CorrectionOptions(phase=False))
    art = roomcorr.design_art(m, roomcorr.CorrectionOptions(art=True))
    assert art.matrix is not None and len(art.matrix) == 2 and art.latency == 4096

    def decay(rc):
        v = []
        for p in range(m.positions):
            for s in range(2):
                if rc is None:
                    y = m.irs[p][s]
                elif rc.matrix is None:
                    y = fftconvolve(m.irs[p][s], rc.single[s].fir)
                else:
                    y = sum(fftconvolve(m.irs[p][k], rc.matrix[s][k]) for k in range(2))
                v.append(_lf_decay(y))
        return float(np.mean(v))
    d0, d1, d2 = decay(None), decay(single), decay(art)
    assert d2 < d0 - 1.0 and d2 < d1 - 2.0, (d0, d1, d2)


def _engine_response(cfg: Path, freqs):
    out = subprocess.run([str(CHECK), str(cfg), "--response", ",".join(str(f) for f in freqs)],
                         capture_output=True).stdout.decode()
    assert "errors=0" in out, out
    return {(int(a), int(b), float(c)): float(d) for _, a, b, c, d in
            (ln.split("\t") for ln in out.splitlines() if ln.startswith("response"))}


def test_engine_config_matches_filters():
    if not CHECK.is_file():
        print("  (DdkCheck 없음 — 건너뜀)")
        return
    m = meas()
    freqs = [50, 120, 1000, 6000]
    n = 1 << 17
    f = np.fft.rfftfreq(n, 1 / FS)

    def at(h, fr):                                     # 그 주파수에서 정확히 (DFT 한 점)
        H = np.sum(h * np.exp(-2j * np.pi * fr * np.arange(len(h)) / FS))
        return 20 * np.log10(abs(H) + 1e-12)
    for name, rc in (("single", roomcorr.design_single(m, roomcorr.CorrectionOptions(phase=False))),
                     ("art", roomcorr.design_art(m, roomcorr.CorrectionOptions(art=True)))):
        d = Path(tempfile.mkdtemp())
        text = roomcorr.apo_text(rc, d)
        (d / "room.txt").write_text(text, "utf-8")
        resp = _engine_response(d / "room.txt", freqs)
        for s in range(2):
            for k in range(2):
                for fr in freqs:
                    if rc.matrix is None:
                        want = at(rc.single[k].fir, fr) if s == k else None
                    else:
                        want = at(rc.matrix[s][k], fr)
                    got = resp.get((s, k, float(fr)))
                    if want is None:
                        assert got is None or got < -100, (name, s, k, fr, got)
                        continue
                    want += rc.preamp_db
                    if want < -90:                     # 사실상 0 (교차 경로의 고역 등)
                        assert got is None or got < -90, (name, s, k, fr, got, want)
                        continue
                    assert got is not None and abs(got - want) < 0.05, (name, s, k, fr, got, want)


if __name__ == "__main__":
    n = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            n += 1
            print("  ok", name)
    print(f"{n} passed")
