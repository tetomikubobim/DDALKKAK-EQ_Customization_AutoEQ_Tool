"""
A/B 음량 맞춤. ITU-R BS.1770 K-weighting(48kHz 계수)으로 체감 음량을 잰다.
단순 RMS 는 저음에 끌려가서, 저음을 올린 쪽이 오히려 작게 들리는 문제가 있다.
"""
from __future__ import annotations

import numpy as np
from scipy.signal import sosfilt

K_SOS_48K = np.array([
    [1.53512485958697, -2.69169618940638, 1.19839281085285, 1.0, -1.69065929318241, 0.73248077421585],
    [1.0, -2.0, 1.0, 1.0, -1.99004745483398, 0.99007225036621],
])


def loudness_ms(x: np.ndarray) -> float:
    """K-가중 평균 제곱 (채널 합)."""
    y = sosfilt(K_SOS_48K, x, axis=0)
    return float(np.mean(np.sum(y.astype(np.float64) ** 2, axis=1))) + 1e-20


def integrated_lufs(x: np.ndarray, fs: int = 48000) -> float:
    """
    ITU-R BS.1770-4 통합 라우드니스(LUFS): K-가중 → 400ms 블록(75% 겹침) → 절대 게이트 -70 LUFS
    → 상대 게이트(평균 -10 LU). x: (n,) 또는 (n, 채널).
    """
    x = np.asarray(x, dtype=np.float64)
    if x.ndim == 1:
        x = x[:, None]
    y = sosfilt(K_SOS_48K, x, axis=0)
    blk, hop = int(0.4 * fs), int(0.1 * fs)
    if len(y) < blk:
        ms = np.array([np.sum(np.mean(y ** 2, axis=0))])
    else:
        sq = np.cumsum(np.concatenate([np.zeros((1, y.shape[1])), y ** 2]), axis=0)
        starts = np.arange(0, len(y) - blk + 1, hop)
        ms = np.sum((sq[starts + blk] - sq[starts]) / blk, axis=1)
    lk = -0.691 + 10 * np.log10(ms + 1e-20)
    ms = ms[lk > -70.0]
    if not len(ms):
        return -70.0
    rel = -0.691 + 10 * np.log10(np.mean(ms)) - 10.0
    ms2 = ms[-0.691 + 10 * np.log10(ms) > rel]
    return float(-0.691 + 10 * np.log10(np.mean(ms2 if len(ms2) else ms)))


def apply_chain(x: np.ndarray, sos: np.ndarray) -> np.ndarray:
    if len(sos) == 0:
        return x
    return sosfilt(sos, x, axis=0)


def match_gain(reference: np.ndarray, sos: np.ndarray) -> float:
    """sos 를 거친 소리가 reference(원음)와 같은 체감 음량이 되게 하는 선형 게인."""
    return float(np.sqrt(loudness_ms(reference) / loudness_ms(apply_chain(reference, sos))))


def db(x: float) -> float:
    return 20 * np.log10(max(x, 1e-12))


HEADROOM_MARGIN_DB = 0.5     # 필터 오버슈트 대비 여유


def max_boost_db(sos: np.ndarray, fs: int = 48000) -> float:
    """EQ 체인의 최대 부스트(dB, 0 이상). 10Hz~20kHz, 1/48 옥타브 (셸프가 다 올라가는 초저역까지 포함)."""
    if len(sos) == 0:
        return 0.0
    from scipy.signal import sosfreqz
    f = 10.0 * 2 ** (np.arange(0, 528) / 48)
    _, h = sosfreqz(sos, worN=f, fs=fs)
    return max(0.0, float(20 * np.log10(np.max(np.abs(h)) + 1e-30)))


def auto_preamp_db(sos: np.ndarray) -> float:
    """EqualizerAPO Preamp 와 같은 개념: 최대 부스트만큼(+여유) 낮춤."""
    b = max_boost_db(sos)
    return -(b + HEADROOM_MARGIN_DB) if b > 0 else 0.0


def common_gain(sos_list: list[np.ndarray]) -> float:
    """여러 체인에 똑같이 줄 게인: 가장 큰 부스트 기준 자동 프리앰프 (클리핑만 막음)."""
    return min(10 ** (auto_preamp_db(s) / 20) for s in sos_list) if sos_list else 1.0


def safe_gains(reference: np.ndarray | None, sos_list: list[np.ndarray], loudness: bool = True) -> list[float]:
    """
    여러 체인(A/B 등)에 줄 선형 게인.
    - 음량 맞춤 끔: 각자 자동 프리앰프만 (EqualizerAPO 와 같은 결과)
    - 음량 맞춤 켬: 체감 음량을 원음에 맞추되, 어느 체인도 자동 프리앰프보다 크지 않게
      모든 체인을 '같은 비율'로 함께 낮춤 → A/B 음량 차이 없음
    """
    heads = [10 ** (auto_preamp_db(s) / 20) for s in sos_list]
    if not loudness or reference is None:
        return heads
    louds = [match_gain(reference, s) if len(s) else 1.0 for s in sos_list]
    c = min([1.0] + [h / g for h, g in zip(heads, louds)])
    return [g * c for g in louds]


# ======================================================================
# 등청감 곡선(ISO 226:2003) 기반 라우드니스
#   - 1/3 옥타브 밴드별 SPL → phon(ISO 226 역변환) → sone → 합산
#   - 청취 레벨(dB SPL)에 따라 저역·고역 민감도가 달라지는 것까지 반영
#   - 맞추는 건 전체 볼륨 하나 (주파수별로 맞추면 비교할 차이가 사라짐)
# ======================================================================
ISO_F = np.array([20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000,
                  1250, 1600, 2000, 2500, 3150, 4000, 5000, 6300, 8000, 10000, 12500], float)
ISO_AF = np.array([0.532, 0.506, 0.480, 0.455, 0.432, 0.409, 0.387, 0.367, 0.349, 0.330, 0.315, 0.301, 0.288,
                   0.276, 0.267, 0.259, 0.253, 0.250, 0.246, 0.244, 0.243, 0.243, 0.243, 0.242, 0.242, 0.245,
                   0.254, 0.271, 0.301])
ISO_LU = np.array([-31.6, -27.2, -23.0, -19.1, -15.9, -13.0, -10.3, -8.1, -6.2, -4.5, -3.1, -2.0, -1.1, -0.4,
                   0.0, 0.3, 0.5, 0.0, -2.7, -4.1, -1.0, 1.7, 2.5, 1.2, -2.1, -7.1, -11.2, -10.7, -3.1])
ISO_TF = np.array([78.5, 68.7, 59.5, 51.1, 44.0, 37.5, 31.5, 26.5, 22.1, 17.9, 14.4, 11.4, 8.6, 6.2, 4.4, 3.0,
                   2.2, 2.4, 3.5, 1.7, -1.3, -4.2, -6.0, -5.4, -1.5, 6.0, 12.6, 13.9, 12.3])
# 12.5k 위 밴드는 12.5k 값을 씀
BAND_F = np.concatenate([ISO_F, [16000.0]])
_BAND_IDX = np.concatenate([np.arange(len(ISO_F)), [len(ISO_F) - 1]])

LISTEN_LEVELS = {"작게": 65.0, "보통": 75.0, "크게": 85.0}   # 원음 전체 레벨(dB SPL) 가정


def spl_to_phon(spl: np.ndarray, idx: np.ndarray = _BAND_IDX) -> np.ndarray:
    """ISO 226:2003 역변환: 밴드 SPL(dB) → 라우드니스 레벨(phon)."""
    af, lu, tf = ISO_AF[idx], ISO_LU[idx], ISO_TF[idx]
    a = (0.4 * 10 ** ((spl + lu) / 10 - 9)) ** af
    b = (0.4 * 10 ** ((tf + lu) / 10 - 9)) ** af
    bf = np.maximum(a - b + 0.005135, 1e-12)
    return 40 * np.log10(bf) + 94


def phon_to_spl(phon: float, idx: np.ndarray = _BAND_IDX) -> np.ndarray:
    """ISO 226:2003 정방향: phon → 각 밴드 SPL (검증용)."""
    af, lu, tf = ISO_AF[idx], ISO_LU[idx], ISO_TF[idx]
    A = 4.47e-3 * (10 ** (0.025 * phon) - 1.15) + (0.4 * 10 ** ((tf + lu) / 10 - 9)) ** af
    return 10 / af * np.log10(A) - lu + 94


def phon_to_sone(p: np.ndarray) -> np.ndarray:
    return np.where(p >= 40, 2 ** ((p - 40) / 10), (np.maximum(p, 0) / 40) ** 2.642)


def band_levels_db(x: np.ndarray, fs: int = 48000) -> np.ndarray:
    """1/3 옥타브 밴드 파워(dB, 상대값). x: (n,) 또는 (n, 2)."""
    from scipy.signal import welch
    m = x.mean(axis=1) if x.ndim == 2 else x
    f, p = welch(m.astype(np.float64), fs, nperseg=8192)
    out = []
    for fc in BAND_F:
        sel = (f >= fc / 2 ** (1 / 6)) & (f < fc * 2 ** (1 / 6))
        out.append(10 * np.log10(np.sum(p[sel]) + 1e-20))
    return np.array(out)


def chain_band_gain_db(sos: np.ndarray, fs: int = 48000) -> np.ndarray:
    """EQ 체인이 각 1/3 옥타브 밴드에 주는 평균 파워 이득(dB)."""
    if len(sos) == 0:
        return np.zeros(len(BAND_F))
    from scipy.signal import sosfreqz
    out = []
    for fc in BAND_F:
        ff = fc * 2 ** (np.linspace(-1 / 6, 1 / 6, 9))
        _, h = sosfreqz(sos, worN=ff, fs=fs)
        out.append(10 * np.log10(np.mean(np.abs(h) ** 2) + 1e-30))
    return np.array(out)


class EqualLoudness:
    """원음의 밴드 레벨을 한 번 재 두고, EQ 체인별 체감 음량(sone)을 계산."""

    def __init__(self, reference: np.ndarray, listen_spl: float = 75.0):
        self.bands = band_levels_db(reference)
        total = 10 * np.log10(np.sum(10 ** (self.bands / 10)))
        self.offset = listen_spl - total          # 원음 전체 = listen_spl dB SPL 로 가정

    def sones(self, sos: np.ndarray, gain_db: float = 0.0) -> float:
        spl = self.bands + self.offset + chain_band_gain_db(sos) + gain_db
        return float(np.sum(phon_to_sone(spl_to_phon(spl))))

    def match_gain_db(self, sos: np.ndarray, target_sones: float) -> float:
        """sos 소리가 target_sones 와 같아지는 전체 게인(dB). 이분 탐색."""
        lo, hi = -30.0, 30.0
        for _ in range(40):
            mid = (lo + hi) / 2
            if self.sones(sos, mid) < target_sones:
                lo = mid
            else:
                hi = mid
        return (lo + hi) / 2


def equal_loudness_gains(reference: np.ndarray, sos_list: list[np.ndarray], listen_spl: float = 75.0) -> list[float]:
    """
    A/B 용 선형 게인: 등청감 곡선 기준으로 체감 음량을 같게 맞추고, 어느 쪽도 자동 프리앰프 한도를 넘지 않게.
    라우드니스는 레벨에 따라 비선형이라, '실제로 재생될 레벨'에서 다시 맞춰야 정확함 → 몇 번 반복.
    """
    el = EqualLoudness(reference, listen_spl)
    heads_db = [auto_preamp_db(s) for s in sos_list]
    target = el.sones(np.zeros((0, 6)))
    for _ in range(6):
        g_db = [el.match_gain_db(s, target) for s in sos_list]
        over = max(g - h for g, h in zip(g_db, heads_db))     # 한도를 넘는 만큼
        if over <= 1e-3:
            break
        # 한도를 가장 많이 넘는 쪽을 한도에 딱 맞춘 음량을 새 목표로 (모두 같은 체감 음량 유지)
        worst = int(np.argmax([g - h for g, h in zip(g_db, heads_db)]))
        target = el.sones(sos_list[worst], heads_db[worst])
    return [10 ** (g / 20) for g in g_db]
