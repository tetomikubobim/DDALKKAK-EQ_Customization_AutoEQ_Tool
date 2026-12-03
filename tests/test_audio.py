"""오디오 엔진 오프라인 검증 (사운드카드 없이 process() 직접 호출)."""
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.audio.engine import AudioEngine  # noqa: E402
from app.audio.loudness import match_gain, loudness_ms, apply_chain, safe_gains, auto_preamp_db, max_boost_db, common_gain  # noqa: E402
from app.audio.sources import load_signal, load_audio_file, TARGET_LUFS, PEAK_CEILING_DB  # noqa: E402
from app.audio.loudness import integrated_lufs  # noqa: E402
from tests.fixtures import drum_like, hats_like, write_wav  # noqa: E402
from app.core.filters import Biquad, chain_sos  # noqa: E402
from app.core.targets import Pref  # noqa: E402


def _run(eng, n_blocks, block=512):
    return np.concatenate([eng.process(block) for _ in range(n_blocks)])


def test_signals_load():
    """내장 신호는 합성 믹스 하나. 불러오면 -14 LUFS (피크 -1dBFS 상한)."""
    x = load_signal("mix")
    assert x.shape[1] == 2 and len(x) >= 7 * 48000
    lufs, peak = integrated_lufs(x), 20 * np.log10(np.abs(x).max())
    print(f"  합성 믹스 {lufs:.1f} LUFS, 피크 {peak:.1f} dBFS")
    assert peak <= PEAK_CEILING_DB + 1e-3 and (abs(lufs - TARGET_LUFS) < 0.1 or abs(peak - PEAK_CEILING_DB) < 0.01)
    from app.core import paths
    assert sorted(p.stem for p in (paths.assets_dir() / "signals").glob("*.wav")) == ["mix"], "안 쓰는 옛 신호는 지움"


def test_crossfade_no_click():
    sr = 48000
    t = np.arange(sr * 2) / sr
    src = (0.3 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)[:, None].repeat(2, 1)
    eng = AudioEngine()
    eng.set_master_db(0)
    eng.set_source(src)
    sos_a = chain_sos(Pref(5, -2, 0).filters())
    sos_b = chain_sos(Pref(8, 1, 1.5).filters())
    eng.set_ab(sos_a, 1.0, sos_b, 1.0)
    out = [_run(eng, 20)]
    for k in range(6):                       # A/B 여러 번 전환
        sa, sb = eng.free_slots()[0], eng.active
        eng.select([i for i in range(3) if i != eng.active and eng._slots[i].loaded][0])
        out.append(_run(eng, 10))
    y = np.concatenate(out)[:, 0]
    jump = np.max(np.abs(np.diff(y)))
    base = 2 * np.pi * 1000 / sr * 0.3 * 2.5    # 사인파 최대 기울기 × 여유
    print(f"  최대 샘플 간 변화 {jump:.4f} (허용 {base:.4f})")
    assert jump < base


def test_source_switch_fade_and_lead():
    """소리를 바꾸면 이전 소리는 줄이며 끝나고(뚝 끊김 없음), lead 로 쉼 뒤 처음부터."""
    sr = 48000
    t = np.arange(sr) / sr
    a = (0.3 * np.sin(2 * np.pi * 500 * t)).astype(np.float32)[:, None].repeat(2, 1)
    b = np.zeros((sr, 2), np.float32); b[: sr // 2] = 0.3            # 앞 절반 소리, 뒤 절반 쉼
    eng = AudioEngine(); eng.set_master_db(0); eng.playing = True
    eng.set_source(a); eng.set_ab(np.zeros((0, 6)), 1.0, np.zeros((0, 6)), 1.0)
    pre = eng.process(4800)[:, 0]
    eng.set_source(b, start=sr - 4800)                             # 0.1초 쉼 뒤 처음부터
    y = eng.process(9600)[:, 0]
    assert abs(y[0] - pre[-1]) < 0.02, "바꾸는 순간 뚝 끊기지 않음"
    assert np.abs(y[eng.switch_fade + 10:4800]).max() < 1e-6, "이전 소리는 금방 끝나고 쉼"
    assert abs(y[4800 + 10] - 0.3) < 1e-6, "쉼 뒤 새 소리 처음부터"
    eng.playing = False


def test_chain_update_no_click():
    sr = 48000
    rng = np.random.default_rng(0)
    t = np.arange(sr) / sr
    src = (0.3 * np.sin(2 * np.pi * 220 * t)).astype(np.float32)[:, None].repeat(2, 1)
    eng = AudioEngine()
    eng.set_master_db(0)
    eng.set_source(src)
    eng.set_chain(chain_sos(Pref(5, -2, 0).filters()))
    out = [_run(eng, 10)]
    for _ in range(15):                      # 노브를 빠르게 계속 돌리는 상황
        eng.set_chain(chain_sos(Pref(rng.uniform(2, 9), rng.uniform(-5, 2), rng.uniform(-2, 2)).filters()))
        out.append(_run(eng, 2))
    y = np.concatenate(out)[:, 0]
    jump = np.max(np.abs(np.diff(y)))
    lim = 2 * np.pi * 220 / sr * 0.3 * 3.0 * 2   # 최대 +9dB 부스트 고려
    print(f"  노브 연속 변경 최대 변화 {jump:.4f} (허용 {lim:.4f})")
    assert jump < lim


def test_loudness_match():
    x = drum_like()
    sos = chain_sos([Biquad("LSC", 164, 9, 0.4), Biquad("HSC", 4304, -5, 0.41)])
    g = match_gain(x, sos)
    y = apply_chain(x, sos) * g
    ratio_db = 10 * np.log10(loudness_ms(y) / loudness_ms(x))
    print(f"  보정 게인 {20*np.log10(g):+.2f} dB, 보정 후 차이 {ratio_db:+.3f} dB")
    assert abs(ratio_db) < 0.01


def test_auto_preamp_and_ab_gains():
    x = drum_like()
    a = chain_sos([Biquad("LSC", 164, 6.0, 0.4)])
    b = chain_sos([Biquad("PK", 3000, -3, 1)])
    assert abs(max_boost_db(a) - 6.0) < 0.1 and max_boost_db(b) == 0.0 and auto_preamp_db(np.zeros((0, 6))) == 0
    ga, gb = safe_gains(x, [a, b], loudness=False)              # EqualizerAPO 방식
    assert abs(20 * np.log10(ga) + 6.5) < 0.1 and gb == 1.0
    ga, gb = safe_gains(x, [a, b], loudness=True)
    la = loudness_ms(apply_chain(x, a) * ga)
    lb = loudness_ms(apply_chain(x, b) * gb)
    print(f"  A/B 게인 {20*np.log10(ga):+.2f} / {20*np.log10(gb):+.2f} dB, 체감 음량 차 {10*np.log10(la/lb):+.3f} dB")
    assert abs(10 * np.log10(la / lb)) < 0.01                    # A/B 음량 같음
    assert 20 * np.log10(ga) + max_boost_db(a) <= -0.49           # 부스트 쪽도 여유 확보


def test_calibration_ab_equal_gain():
    """개인화 A/B: 음량 맞춤을 하면 808 에서 '올린 쪽'이 거의 안 커짐 → 같은 게인이면 그대로 커짐"""
    x = hats_like()
    up = chain_sos([Biquad("PK", 8000, 4.0, 2.5)])
    dn = chain_sos([Biquad("PK", 8000, -4.0, 2.5)])
    ga, gb = safe_gains(x, [up, dn], loudness=True)
    matched = 10 * np.log10(loudness_ms(apply_chain(x, up) * ga) / loudness_ms(apply_chain(x, dn) * gb))
    g = common_gain([up, dn])
    rms = lambda y: 10 * np.log10(np.mean(y.astype(float) ** 2))
    eq = rms(apply_chain(x, up) * g) - rms(apply_chain(x, dn) * g)
    print(f"  하이햇 8k ±4dB: 음량 맞춤 시 체감차 {matched:+.2f} dB → 같은 게인 시 실제차 {eq:+.2f} dB")
    assert abs(matched) < 0.05 and eq > 1.5


def test_no_clip_at_0db_with_boost():
    """0dBFS 근처 음원 + 큰 저음 부스트 + 볼륨 0dB 에서도 클리핑 안 남"""
    rng = np.random.default_rng(5)
    n = 48000 * 3
    t = np.arange(n) / 48000
    src = 0.6 * np.sin(2 * np.pi * 50 * t) + 0.3 * rng.standard_normal(n)
    src = (src / np.max(np.abs(src)) * 0.99).astype(np.float32)[:, None].repeat(2, 1)
    sos = chain_sos([Biquad("LSC", 164, 9.0, 0.4), Biquad("PK", 60, 3, 1)])
    eng = AudioEngine()
    eng.set_master_db(0)
    eng.set_source(src)
    (g,) = safe_gains(src, [sos], loudness=False)
    eng.set_chain(sos, g)
    _run(eng, 200)
    print(f"  부스트 {max_boost_db(sos):.1f} dB, 프리앰프 {20*np.log10(g):+.1f} dB, 클리핑 {eng.clip_count}회")
    assert eng.clip_count == 0
    eng.set_chain(sos, 1.0)                                       # 프리앰프 없이 → 클리핑 감지
    _run(eng, 200)
    assert eng.clip_count > 0


def test_file_loader_wav():
    """업로드 음원: 불러올 때 -14 LUFS 로 (크게 마스터링된 곡은 내려가고, 조용한 곡은 피크 -1dBFS 까지만 올라감)."""
    import tempfile
    tmp = Path(tempfile.mkdtemp())
    rng = np.random.default_rng(3)
    loud = np.clip(rng.standard_normal((8 * 48000, 2)) * 0.3, -0.99, 0.99)          # 요즘 마스터처럼 큼
    x, info = load_audio_file(write_wav(tmp / "loud.wav", loud))
    assert info.fmt.upper() == "WAV" and not info.is_lossy and x.shape == (8 * 48000, 2)
    assert abs(integrated_lufs(x) - TARGET_LUFS) < 0.1, integrated_lufs(x)
    quiet = drum_like() * 0.05                                                   # 아주 조용하고 피크가 튐
    y, _ = load_audio_file(write_wav(tmp / "quiet.wav", quiet))
    assert abs(20 * np.log10(np.abs(y).max()) - PEAK_CEILING_DB) < 0.05 and integrated_lufs(y) < TARGET_LUFS


def test_equal_loudness():
    """ISO 226: 왕복 변환, 그리고 저음 부스트 쪽은 작은 볼륨에서 덜 크게 느껴짐"""
    from app.audio.loudness import spl_to_phon, phon_to_spl, ISO_F, equal_loudness_gains, EqualLoudness
    idx = np.arange(len(ISO_F))
    for ph in (40, 60, 80):
        assert np.max(np.abs(spl_to_phon(phon_to_spl(ph, idx), idx) - ph)) < 0.1
    assert abs(phon_to_spl(40, idx)[7] - 64.4) < 0.3          # 100Hz, 40phon ≈ 64.4dB (ISO 226 표)
    x = drum_like()
    c2 = chain_sos(Pref(2.0, 0, 0).filters())
    c3 = chain_sos(Pref(8.6, 0, 0).filters())
    res = {}
    for spl in (65, 85):
        ga, gb = equal_loudness_gains(x, [c2, c3], spl)
        el = EqualLoudness(x, spl)
        sa = el.sones(c2, 20 * np.log10(ga)); sb = el.sones(c3, 20 * np.log10(gb))
        res[spl] = 20 * np.log10(gb / ga)
        assert abs(sa / sb - 1) < 0.01, (sa, sb)
    print(f"  C3 대비 C2 게인 차: 작게 {res[65]:+.2f} dB / 크게 {res[85]:+.2f} dB")
    # 볼륨이 크면 저음이 더 크게 들리므로, 저음 많은 C3 를 더 많이 낮춰야 함
    assert res[85] < res[65]


def test_per_channel_chain():
    """좌우 밸런스: 공통 체인 뒤에 채널별 체인, 전환 시 끊김 없음."""
    from app.core.balance import balance_channels
    sr = 48000
    t = np.arange(sr) / sr
    src = (0.2 * np.sin(2 * np.pi * 1000 * t)).astype(np.float32)[:, None].repeat(2, 1)
    eng = AudioEngine()
    eng.set_master_db(0)
    eng.set_source(src)
    L, R = balance_channels({"1k": 2.0})
    eng.set_chain(chain_sos(Pref(5, -2, 0).filters()), 1.0, (L.sos(), R.sos()))
    y = _run(eng, 60)[sr // 2:]
    d = 20 * np.log10(np.sqrt(np.mean(y[:, 1] ** 2)) / np.sqrt(np.mean(y[:, 0] ** 2)))
    assert abs(d - 2.0) < 0.05, d
    eng.set_chain(chain_sos(Pref(5, -2, 0).filters()), 1.0, None)       # 밸런스 끄기 → 같아짐
    y2 = _run(eng, 40)
    assert np.max(np.abs(np.diff(y2[:, 0]))) < 0.1, "전환 끊김"
    tail = y2[-sr // 4:]
    assert np.allclose(tail[:, 0], tail[:, 1], atol=1e-6)


if __name__ == "__main__":
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"OK   {name}")
            except Exception as e:  # noqa: BLE001
                fails += 1
                import traceback; traceback.print_exc()
                print(f"FAIL {name}: {type(e).__name__}: {e}")
    print("모두 통과" if not fails else f"{fails}개 실패")
    sys.exit(1 if fails else 0)
