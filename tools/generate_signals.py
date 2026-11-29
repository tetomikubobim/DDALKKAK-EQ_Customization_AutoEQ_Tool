"""
EQ 청취 테스트용 합성 신호 생성기
- 48kHz / 24bit / 모노 WAV
- 모든 신호는 RMS -20 dBFS로 맞춤 (A/B 음량 일치), 피크 -1 dBFS 이하
- 시드 고정: 같은 코드 → 항상 같은 파일
"""
import sys
import numpy as np
import wave
from pathlib import Path
from scipy.signal import butter, sosfilt

SR = 48000
DUR = 8.0
TARGET_RMS_DB = -27.0  # 타격음 크레스트 팩터 고려
PEAK_LIMIT_DB = -1.0
OUT = Path(__file__).parent / "wav"
rng = np.random.default_rng(20261127)


# ---------- 유틸 ----------
def bp(x, lo, hi, order=4):
    sos = butter(order, [lo, hi], btype="band", fs=SR, output="sos")
    return sosfilt(sos, x)

def hp(x, f, order=4):
    return sosfilt(butter(order, f, btype="high", fs=SR, output="sos"), x)

def lp(x, f, order=4):
    return sosfilt(butter(order, f, btype="low", fs=SR, output="sos"), x)

def pink(n):
    """FFT 방식 핑크 노이즈 (-3dB/oct), 20Hz 아래 제거"""
    white = rng.standard_normal(n)
    X = np.fft.rfft(white)
    f = np.fft.rfftfreq(n, 1 / SR)
    g = np.zeros_like(f)
    g[f >= 20] = 1 / np.sqrt(f[f >= 20])
    return np.fft.irfft(X * g, n)

def env_exp(n, attack_s, decay_s):
    t = np.arange(n) / SR
    a = np.clip(t / max(attack_s, 1e-6), 0, 1)
    return a * np.exp(-np.maximum(t - attack_s, 0) / decay_s)

def place(buf, ev, pos):
    end = min(len(buf), pos + len(ev))
    buf[pos:end] += ev[: end - pos]

def fade(x, ms=20):
    n = int(SR * ms / 1000)
    r = np.linspace(0, 1, n)
    x[:n] *= r
    x[-n:] *= r[::-1]
    return x

def normalize(x):
    x = x - np.mean(x)
    rms = np.sqrt(np.mean(x ** 2))
    x = x * (10 ** (TARGET_RMS_DB / 20) / rms)
    peak = np.max(np.abs(x))
    lim = 10 ** (PEAK_LIMIT_DB / 20)
    if peak > lim:  # 피크 넘으면 소프트 클립 대신 전체 감쇠 (음색 보존)
        print(f"  ! 피크 초과 → {20*np.log10(lim/peak):.1f} dB 감쇠")
        x = x * lim / peak
    return x

def write24(path, x):
    x = np.clip(x, -1, 1 - 2 ** -23)
    i = (x * (2 ** 23)).astype(np.int32)
    b = np.zeros((len(i), 3), dtype=np.uint8)
    b[:, 0] = i & 0xFF
    b[:, 1] = (i >> 8) & 0xFF
    b[:, 2] = (i >> 16) & 0xFF
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(3)
        w.setframerate(SR)
        w.writeframes(b.tobytes())


# ---------- 신호 ----------
def rain():
    """빗소리: 핑크 노이즈 바닥 + 무작위 빗방울 (고역 위주 짧은 버스트)"""
    n = int(SR * DUR)
    bed = lp(hp(pink(n), 80), 18000) * 0.6
    drops = np.zeros(n)
    for _ in range(int(DUR * 900)):  # 초당 ~900 방울
        L = int(SR * rng.uniform(0.002, 0.012))
        fc = rng.uniform(2500, 14000)
        d = bp(rng.standard_normal(L), fc * 0.7, min(fc * 1.4, 22000), 2)
        d *= env_exp(L, 0.0003, L / SR / 4) * rng.lognormal(0, 0.7)
        place(drops, d, rng.integers(0, n - L))
    drops /= np.sqrt(np.mean(drops ** 2))
    bed /= np.sqrt(np.mean(bed ** 2))
    return bed * 1.0 + drops * 0.8

def shaker(bpm=110):
    """쉐이커: 8분음표, 셈여림(강-약) 교차, 3~14kHz 대역"""
    n = int(SR * DUR)
    out = np.zeros(n)
    step = 60 / bpm / 2
    k = 0
    t = 0.1
    while t < DUR - 0.2:
        L = int(SR * 0.12)
        grain = rng.standard_normal(L)
        grain = bp(grain, 3000, 14000, 3)
        e = env_exp(L, 0.012 if k % 2 == 0 else 0.006, 0.035)
        amp = 1.0 if k % 2 == 0 else 0.55
        jitter = int(SR * rng.uniform(-0.003, 0.003))
        place(out, grain * e * amp, max(0, int(t * SR) + jitter))
        t += step
        k += 1
    return out

def hihat(open_=False, bpm=100):
    """하이햇: 808식 6개 사각파(비조화) + 노이즈, 7kHz HPF"""
    n = int(SR * DUR)
    out = np.zeros(n)
    freqs = [205.3, 304.4, 369.6, 522.7, 540.0, 800.0]
    dec = 0.30 if open_ else 0.045
    L = int(SR * (dec * 6))
    tt = np.arange(L) / SR
    metal = sum(np.sign(np.sin(2 * np.pi * f * tt + rng.uniform(0, 6.28))) for f in freqs)
    step = 60 / bpm / (1 if open_ else 2)
    t = 0.1
    k = 0
    while t < DUR - dec * 2:
        ns = rng.standard_normal(L) * 0.6
        ev = hp(bp(metal + ns, 6000, 20000, 2), 7000, 4)
        ev *= env_exp(L, 0.0005, dec)
        place(out, ev * (1.0 if k % 2 == 0 else 0.7), int(t * SR))
        t += step
        k += 1
    return out

def keys():
    """열쇠 꾸러미: 3~16kHz 비조화 금속 공진 다수 + 충돌 노이즈"""
    n = int(SR * DUR)
    out = np.zeros(n)
    t = 0.15
    while t < DUR - 0.6:
        # 흔들기 1회 = 짧은 시간에 여러 충돌
        for _ in range(rng.integers(4, 10)):
            pos = int((t + rng.uniform(0, 0.15)) * SR)
            L = int(SR * 0.5)
            tt = np.arange(L) / SR
            ev = np.zeros(L)
            for _ in range(rng.integers(3, 7)):
                f = rng.uniform(3000, 16000)
                ev += np.sin(2 * np.pi * f * tt + rng.uniform(0, 6.28)) * \
                      np.exp(-tt / rng.uniform(0.03, 0.18)) * rng.uniform(0.3, 1)
            click = hp(rng.standard_normal(L), 4000, 2) * np.exp(-tt / 0.002) * 2
            place(out, (ev + click) * rng.uniform(0.4, 1), pos)
        t += rng.uniform(0.45, 0.7)
    return out

def clap(bpm=90):
    """박수: 3~4개 짧은 버스트 + 꼬리, 1~8kHz (3~5k 이어게인 확인용)"""
    n = int(SR * DUR)
    out = np.zeros(n)
    t = 0.2
    while t < DUR - 0.5:
        L = int(SR * 0.25)
        ev = np.zeros(L)
        for j in range(rng.integers(3, 5)):
            o = int(SR * 0.009 * j)
            b = rng.standard_normal(L - o) * env_exp(L - o, 0.0005, 0.006)
            ev[o:] += b
        tail = rng.standard_normal(L) * env_exp(L, 0.03, 0.06) * 0.5
        ev = bp(ev + tail, 900, 9000, 2)
        place(out, ev, int(t * SR))
        t += 60 / bpm
    return out

def pink_ref():
    """크기 비교용 기준 핑크 노이즈 (20Hz~20kHz)"""
    return lp(pink(int(SR * DUR)), 20000)

def band_noise_set():
    """크기 비교용 1/3옥타브 협대역 핑크 노이즈 (3k~16k)"""
    centers = [3150, 4000, 5000, 6300, 8000, 10000, 12500, 16000]
    res = {}
    for fc in centers:
        lo, hi = fc / 2 ** (1 / 6), min(fc * 2 ** (1 / 6), 23000)
        res[f"band_{fc}Hz"] = bp(pink(int(SR * 4)), lo, hi, 6)
    return res


# ---------- 저역 / 극저역 ----------
def kick(bpm=100):
    """킥드럼: 사인파 피치 하강(150→48Hz) + 짧은 클릭. 60~120Hz 펀치 판단용"""
    n = int(SR * DUR)
    out = np.zeros(n)
    L = int(SR * 0.6)
    tt = np.arange(L) / SR
    f = 48 + (150 - 48) * np.exp(-tt / 0.03)
    body = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.28)
    click = lp(rng.standard_normal(L), 4000, 2) * np.exp(-tt / 0.0015) * 0.3
    ev = body + click
    t = 0.1
    while t < DUR - 0.6:
        place(out, ev, int(t * SR))
        t += 60 / bpm
    return out

def sub_808(bpm=70):
    """808 서브베이스: 긴 사인 음(E1/D1/G1 ≈ 41/37/49Hz) + 약한 2차 배음. 극저역 판단용"""
    n = int(SR * DUR)
    out = np.zeros(n)
    notes = [41.2, 36.7, 49.0, 41.2]
    t, k = 0.1, 0
    while t < DUR - 1.0:
        L = int(SR * 1.6)
        tt = np.arange(L) / SR
        f0 = notes[k % len(notes)]
        f = f0 * (1 + 0.15 * np.exp(-tt / 0.02))  # 어택 피치
        ph = 2 * np.pi * np.cumsum(f) / SR
        ev = (np.sin(ph) + 0.1 * np.sin(2 * ph)) * env_exp(L, 0.005, 0.7)
        place(out, ev, int(t * SR))
        t += 60 / bpm * 2
        k += 1
    return out

def bassline(bpm=110):
    """베이스 라인: 톱니파 + LPF(500Hz), E1~D2 8분음표. 40~250Hz 전체 균형 판단용"""
    n = int(SR * DUR)
    out = np.zeros(n)
    notes = [41.2, 41.2, 55.0, 41.2, 73.4, 65.4, 49.0, 55.0]
    step = 60 / bpm / 2
    t, k = 0.1, 0
    while t < DUR - 0.3:
        L = int(SR * step * 0.9)
        tt = np.arange(L) / SR
        f0 = notes[k % len(notes)]
        saw = 2 * ((f0 * tt) % 1) - 1
        ev = lp(saw, 500, 2) * env_exp(L, 0.004, 0.25)
        place(out, ev, int(t * SR))
        t += step
        k += 1
    return lp(out, 2000, 2)

def rumble():
    """천둥/지하철 같은 저역 럼블: 핑크 노이즈 LPF 120Hz + 느린 출렁임. 20~80Hz 판단용"""
    n = int(SR * DUR)
    x = lp(hp(pink(n), 18, 2), 120, 4)
    t = np.arange(n) / SR
    mod = 0.6 + 0.4 * np.sin(2 * np.pi * 0.25 * t) * np.sin(2 * np.pi * 0.07 * t + 1)
    return x * mod

def drum_groove(bpm=100):
    """드럼 그루브: 킥(1, 3, 2와 반) + 스네어(2, 4) + 닫힌 하이햇 8분. 저역(60~150Hz) 판단용"""
    n = int(SR * DUR)
    out = np.zeros(n)
    beat = 60 / bpm
    # 킥: 사인 피치 하강 + 클릭
    L = int(SR * 0.5)
    tt = np.arange(L) / SR
    f = 52 + (160 - 52) * np.exp(-tt / 0.025)
    k_ev = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.22)
    k_ev += lp(rng.standard_normal(L), 5000, 2) * np.exp(-tt / 0.0015) * 0.25
    # 스네어: 몸통 톤 2개 + 대역 노이즈
    Ls = int(SR * 0.35)
    ts = np.arange(Ls) / SR
    body = (np.sin(2 * np.pi * 185 * ts) + 0.5 * np.sin(2 * np.pi * 330 * ts)) * np.exp(-ts / 0.07)
    s_ev = 0.6 * body + bp(rng.standard_normal(Ls), 1500, 9000, 2) * np.exp(-ts / 0.12) * 0.9
    # 하이햇 (닫힘)
    Lh = int(SR * 0.12)
    th = np.arange(Lh) / SR
    metal = sum(np.sign(np.sin(2 * np.pi * fr * th)) for fr in (205.3, 304.4, 369.6, 522.7, 540.0, 800.0))
    h_ev = hp(bp(metal + rng.standard_normal(Lh) * 0.6, 6000, 20000, 2), 7000, 4) * np.exp(-th / 0.04)
    bar = 4 * beat
    t0 = 0.05
    while t0 < DUR - bar:
        for b in (0, 1.5, 2):
            place(out, k_ev * (1.0 if b != 1.5 else 0.7), int((t0 + b * beat) * SR))
        for b in (1, 3):
            place(out, s_ev * 0.7, int((t0 + b * beat) * SR))
        for i in range(8):
            place(out, h_ev * (0.22 if i % 2 == 0 else 0.14), int((t0 + i * beat / 2) * SR))
        t0 += bar
    return out


def _resonator(x, fc, bw):
    """2차 공진 필터 (포먼트용)."""
    from scipy.signal import lfilter
    r = np.exp(-np.pi * bw / SR)
    th = 2 * np.pi * fc / SR
    a = [1, -2 * r * np.cos(th), r * r]
    b = [1 - r]
    return lfilter(b, a, x)


def vocal(bpm=80):
    """합성 보컬(여성 음역 모음 멜로디) + 잔잔한 반주. 보컬이 앞/뒤로 들리는 정도(1~3kHz) 판단용"""
    n = int(SR * DUR)
    t = np.arange(n) / SR
    # 멜로디: (음, 박) — A4 C5 E5 D5 C5 A4 G4 A4
    notes = [(440.0, 1), (523.3, 1), (659.3, 2), (587.3, 1), (523.3, 1), (440.0, 1), (392.0, 1), (440.0, 2)]
    vowels = [(800, 1150, 2900, 3900), (400, 1600, 2700, 3300), (450, 800, 2830, 3500)]   # 아 / 에 / 오
    beat = 60 / bpm
    f0 = np.zeros(n)
    env = np.zeros(n)
    vow = np.zeros(n, int)
    pos, k = 0.2, 0
    while pos < DUR - 0.3:
        fr, beats = notes[k % len(notes)]
        a, b = int(pos * SR), min(n, int((pos + beats * beat) * SR))
        f0[a:b] = fr
        L = b - a
        e = np.ones(L)
        ra, rr = int(0.06 * SR), int(0.12 * SR)
        e[:ra] = np.linspace(0, 1, ra)
        e[-rr:] *= np.linspace(1, 0.2, rr)
        env[a:b] = e
        vow[a:b] = k % len(vowels)
        pos += beats * beat
        k += 1
    f0 = np.where(f0 > 0, f0, 440.0)
    f0 = f0 * 2 ** (0.025 * np.sin(2 * np.pi * 5.5 * t) / 12 * 12)     # 비브라토 약 ±25cent
    ph = np.cumsum(f0) / SR
    src = 2 * (ph % 1) - 1                                               # 톱니파 성대음
    src = src + 0.06 * bp(rng.standard_normal(n), 2000, 9000, 2)        # 숨소리
    voice = np.zeros(n)
    for vi, forms in enumerate(vowels):
        m = (vow == vi).astype(float)
        m = np.convolve(m, np.ones(960) / 960, mode="same")            # 모음 전환 부드럽게
        # 이 공진기의 피크 이득은 대략 1/fc 로 줄어들어서 fc/800 을 곱해 보정 (고역 포먼트 = 보컬 존재감)
        y = sum(_resonator(src, fc, bw) * g * fc / 800
                for fc, bw, g in zip(forms, (90, 110, 160, 200), (1.0, 0.8, 0.6, 0.35)))
        voice += y * m
    voice = hp(voice, 150, 2) * env
    # 반주: 저음 + 화음 패드 (Am - F - C - G)
    chords = [(110.0, 220.0, 261.6, 329.6), (87.3, 174.6, 220.0, 261.6), (130.8, 196.0, 261.6, 329.6),
              (98.0, 196.0, 246.9, 293.7)]
    pad = np.zeros(n)
    bar = 4 * beat
    for i in range(int(DUR / bar) + 1):
        a, b = int(i * bar * SR), min(n, int((i + 1) * bar * SR))
        if a >= n:
            break
        tt = np.arange(b - a) / SR
        ch = chords[i % len(chords)]
        sig = sum(2 * ((fr * tt) % 1) - 1 for fr in ch[1:]) * 0.25 + np.sin(2 * np.pi * ch[0] * tt) * 0.8
        e = np.minimum(1, tt / 0.3) * np.exp(-tt / 3.0)
        pad[a:b] += sig * e
    pad = lp(pad, 1800, 2)
    v = voice / np.sqrt(np.mean(voice ** 2) + 1e-12)
    p = pad / np.sqrt(np.mean(pad ** 2) + 1e-12)
    return v * 1.0 + p * 0.45


def kick_low(bpm=100):
    """저역 판단용: 킥 단독(4분) + 아주 약한 베이스 음(A1 55Hz). 다른 악기 없음"""
    n = int(SR * DUR)
    out = np.zeros(n)
    beat = 60 / bpm
    L = int(SR * 0.5)
    tt = np.arange(L) / SR
    f = 52 + (160 - 52) * np.exp(-tt / 0.025)
    k_ev = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.22)
    k_ev += lp(rng.standard_normal(L), 3000, 2) * np.exp(-tt / 0.0015) * 0.15
    t0 = 0.05
    while t0 < DUR - 0.5:
        place(out, k_ev, int(t0 * SR))
        t0 += beat
    t = np.arange(n) / SR
    bass = np.sin(2 * np.pi * 55 * t) + 0.3 * np.sin(2 * np.pi * 110 * t)
    bass *= 0.18 * (0.6 + 0.4 * np.cos(2 * np.pi * t / (2 * beat)) ** 2)
    return out + bass


# ---------- 개인화 A/B 용: '완전히 같은 한 번'의 반복 ----------
# 루프 어디서 A/B 를 바꿔도 같은 소리끼리 비교되도록, 이벤트 하나를 만들어 똑같이 반복한다.
def repeat_event(ev: np.ndarray, period_s: float, start_s: float = 0.05) -> np.ndarray:
    """
    길이를 반복 주기의 정수배로 맞추고 0 에서 시작 → 파일이 루프돼도 이음매 없이 똑같은 반복이 이어짐.
    (start_s 는 예전 호환용, 무시)
    """
    step = round(period_s * SR)
    reps = max(1, int(SR * DUR) // step)
    n = reps * step
    out = np.zeros(n)
    for k in range(reps):
        seg = ev[:step]                      # 주기보다 긴 꼬리는 잘라서 다음 반복과 안 겹치게
        out[k * step:k * step + len(seg)] += seg
    return out


def _repeat_event_old(ev: np.ndarray, period_s: float, start_s: float = 0.05) -> np.ndarray:
    n = int(SR * DUR)
    out = np.zeros(n)
    start, step = round(start_s * SR), round(period_s * SR)   # 샘플 단위로 정확히 같은 간격
    pos = start
    while pos + len(ev) < n:
        place(out, ev, pos)
        pos += step
    return out


def cal_sub_808():
    """808 한 음(E1 41.2Hz)만 2초마다 똑같이"""
    L = int(SR * 1.6)
    tt = np.arange(L) / SR
    f = 41.2 * (1 + 0.15 * np.exp(-tt / 0.02))
    ph = 2 * np.pi * np.cumsum(f) / SR
    ev = (np.sin(ph) + 0.1 * np.sin(2 * ph)) * env_exp(L, 0.005, 0.7)
    ev[-int(0.05 * SR):] *= np.linspace(1, 0, int(0.05 * SR))
    return repeat_event(ev, 2.0)


def cal_kick_low():
    """킥 한 번을 0.6초마다 똑같이 (다른 소리 없음)"""
    L = int(SR * 0.5)
    tt = np.arange(L) / SR
    f = 52 + (160 - 52) * np.exp(-tt / 0.025)
    ev = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.22)
    ev += lp(np.random.default_rng(11).standard_normal(L), 3000, 2) * np.exp(-tt / 0.0015) * 0.15
    ev[-int(0.03 * SR):] *= np.linspace(1, 0, int(0.03 * SR))
    return repeat_event(ev, 0.6)


def cal_clap():
    """박수 한 번을 0.67초마다 똑같이"""
    r = np.random.default_rng(12)
    L = int(SR * 0.25)
    ev = np.zeros(L)
    for j in range(4):
        o = int(SR * 0.009 * j)
        ev[o:] += r.standard_normal(L - o) * env_exp(L - o, 0.0005, 0.006)
    ev += r.standard_normal(L) * env_exp(L, 0.03, 0.06) * 0.5
    ev = bp(ev, 900, 9000, 2)
    return repeat_event(ev, 0.67)


def cal_hihat_open():
    """열린 하이햇 한 번을 0.6초마다 똑같이 (강약 없음)"""
    r = np.random.default_rng(13)
    L = int(SR * 0.55)
    tt = np.arange(L) / SR
    metal = sum(np.sign(np.sin(2 * np.pi * fr * tt + r.uniform(0, 6.28)))
                for fr in (205.3, 304.4, 369.6, 522.7, 540.0, 800.0))
    ev = hp(bp(metal + r.standard_normal(L) * 0.6, 6000, 20000, 2), 7000, 4) * env_exp(L, 0.0005, 0.12)
    ev[-int(0.03 * SR):] *= np.linspace(1, 0, int(0.03 * SR))
    return repeat_event(ev, 0.6)


def cal_vocal():
    """'아~' 한 음(A4) + Am 화음을 2초마다 똑같이"""
    L = int(SR * 1.7)
    t = np.arange(L) / SR
    f0 = 440.0 * 2 ** (0.25 * np.sin(2 * np.pi * 5.5 * t) / 12)
    src = 2 * ((np.cumsum(f0) / SR) % 1) - 1
    src = src + 0.06 * bp(np.random.default_rng(14).standard_normal(L), 2000, 9000, 2)
    voice = sum(_resonator(src, fc, bw) * g * fc / 800
                for fc, bw, g in zip((800, 1150, 2900, 3900), (90, 110, 160, 200), (1.0, 0.8, 0.6, 0.35)))
    e = np.minimum(1, t / 0.08) * np.minimum(1, (t[-1] - t) / 0.25)
    voice = hp(voice, 150, 2) * e
    pad = sum(2 * ((fr * t) % 1) - 1 for fr in (220.0, 261.6, 329.6)) * 0.25 + np.sin(2 * np.pi * 110 * t) * 0.8
    pad = lp(pad, 1800, 2) * e
    ev = voice / np.sqrt(np.mean(voice ** 2)) + 0.45 * pad / np.sqrt(np.mean(pad ** 2))
    return repeat_event(ev, 2.0)


def cal_sibilant():
    """'스-츠' 합성 목소리를 1.5초마다 똑같이. 치찰음(4~10kHz)이 자연스러운지 판단용 (5k·6.3k 단계)"""
    r = np.random.default_rng(15)

    def vowel_eu(dur, f0=220.0):          # '으' : F1 350 / F2 1400 / F3 2500
        L = int(SR * dur)
        t = np.arange(L) / SR
        f = f0 * (1 + 0.04 * np.exp(-t / 0.05)) * 2 ** (0.15 * np.sin(2 * np.pi * 5 * t) / 12)
        src = 2 * ((np.cumsum(f) / SR) % 1) - 1
        v = sum(_resonator(src, fc, bw) * g * fc / 800
                for fc, bw, g in zip((350, 1400, 2500, 3500), (70, 100, 150, 200), (1.0, 0.7, 0.45, 0.25)))
        e = np.minimum(1, t / 0.03) * np.minimum(1, (t[-1] - t) / 0.06)
        return hp(v, 120, 2) * e

    def fric(dur, attack=0.04):           # 's' 마찰음: 4~11kHz, 6.5kHz 근처가 가장 셈
        L = int(SR * dur)
        t = np.arange(L) / SR
        n = r.standard_normal(L)
        x = bp(n, 4000, 11000, 3) + 1.2 * _resonator(n, 6500, 2500) * 6500 / 800 * 0.05
        e = np.minimum(1, t / attack) * np.minimum(1, (t[-1] - t) / 0.03)
        return x * e

    def burst():                          # 'ㅊ' 파열: 아주 짧은 넓은 대역 소리
        L = int(SR * 0.008)
        return hp(r.standard_normal(L), 1500, 2) * np.exp(-np.arange(L) / SR / 0.002)

    def rms(x):
        return np.sqrt(np.mean(x ** 2)) + 1e-12

    v1, v2 = vowel_eu(0.24), vowel_eu(0.26, 233.1)
    s1, s2 = fric(0.15), fric(0.10, 0.01)
    v1, v2 = v1 / rms(v1), v2 / rms(v2)
    s1, s2 = 0.55 * s1 / rms(s1), 0.55 * s2 / rms(s2)
    b = burst()
    b = 0.8 * b / np.max(np.abs(b))
    gap = np.zeros(int(SR * 0.10))
    closure = np.zeros(int(SR * 0.04))
    ev = np.concatenate([s1, v1, gap, closure, b, s2, v2])
    return repeat_event(ev, 1.5)


def cal_drum(bpm=100):
    """그룹 비교용 드럼 한 마디(킥·스네어·닫힌 하이햇)를 똑같이 반복. 저음·고음 균형을 같이 들을 수 있음"""
    r = np.random.default_rng(21)
    beat = 60 / bpm
    bar = int(round(4 * beat * SR))
    ev = np.zeros(bar + int(0.5 * SR))
    L = int(SR * 0.5)
    tt = np.arange(L) / SR
    f = 52 + (160 - 52) * np.exp(-tt / 0.025)
    kick = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.22)
    kick += lp(r.standard_normal(L), 5000, 2) * np.exp(-tt / 0.0015) * 0.25
    Ls = int(SR * 0.35)
    ts = np.arange(Ls) / SR
    snare = 0.6 * (np.sin(2 * np.pi * 185 * ts) + 0.5 * np.sin(2 * np.pi * 330 * ts)) * np.exp(-ts / 0.07)
    snare += bp(r.standard_normal(Ls), 1500, 9000, 2) * np.exp(-ts / 0.12) * 0.9
    Lh = int(SR * 0.12)
    th = np.arange(Lh) / SR
    metal = sum(np.sign(np.sin(2 * np.pi * fr * th)) for fr in (205.3, 304.4, 369.6, 522.7, 540.0, 800.0))
    hat = hp(bp(metal + r.standard_normal(Lh) * 0.6, 6000, 20000, 2), 7000, 4) * np.exp(-th / 0.04)
    at = lambda b: int(round(b * beat * SR))
    for b in (0, 1.5, 2):
        place(ev, kick * (0.7 if b == 1.5 else 1.0), at(b))
    for b in (1, 3):
        place(ev, snare * 0.7, at(b))
    for i in range(8):
        place(ev, hat * (0.22 if i % 2 == 0 else 0.14), at(i / 2))
    # 마디 끝 꼬리를 다음 마디 앞에 겹치지 않게 자름 → 모든 반복이 완전히 같음
    ev = ev[:bar]
    ev[-int(0.01 * SR):] *= np.linspace(1, 0, int(0.01 * SR))
    return repeat_event(ev, bar / SR, start_s=0.0)


def cal_bass_groove(bpm=96):
    """(지금은 안 씀 — 중저역은 크기 비교) 중저역 판단용: 베이스 리프 + 킥 + 스네어 몸통 한 마디를 똑같이 반복.
    베이스는 E2~A2(82~110Hz) 근처라 2·3배음이 160~330Hz 에 몰림 → 붕붕거림·먹먹함이 잘 드러남"""
    r = np.random.default_rng(31)
    beat = 60 / bpm
    bar = int(round(4 * beat * SR))
    ev = np.zeros(bar + int(0.5 * SR))
    at = lambda b: int(round(b * beat * SR))
    # 베이스: 톱니파 + 부드러운 LPF, 8분음표
    notes = [82.4, 82.4, 98.0, 110.0, 82.4, 123.5, 110.0, 98.0]
    for i, f0 in enumerate(notes):
        L = int(beat / 2 * 0.92 * SR)
        tt = np.arange(L) / SR
        saw = 2 * ((f0 * tt) % 1) - 1
        note = lp(saw, 700, 2) * env_exp(L, 0.006, 0.3)
        place(ev, note * 0.55, at(i / 2))
    # 킥 (몸통 위주)
    L = int(SR * 0.4)
    tt = np.arange(L) / SR
    f = 55 + (140 - 55) * np.exp(-tt / 0.03)
    kick = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.18)
    for b in (0, 2.5):
        place(ev, kick * 0.8, at(b))
    # 스네어: 180~250Hz 몸통 + 짧은 노이즈
    Ls = int(SR * 0.3)
    ts = np.arange(Ls) / SR
    snare = (np.sin(2 * np.pi * 190 * ts) + 0.6 * np.sin(2 * np.pi * 245 * ts)) * np.exp(-ts / 0.09)
    snare += bp(r.standard_normal(Ls), 1200, 6000, 2) * np.exp(-ts / 0.08) * 0.5
    for b in (1, 3):
        place(ev, snare * 0.5, at(b))
    ev = ev[:bar]
    ev[-int(0.01 * SR):] *= np.linspace(1, 0, int(0.01 * SR))
    return repeat_event(ev, bar / SR, start_s=0.0)


def cal_shi_chwi():
    """'쉬-취' 합성 목소리를 1.6초마다 똑같이. 치찰음(3~8kHz, 중심 4.5kHz 근처) 판단용 — '스'보다 낮고 덜 날카로움"""
    r = np.random.default_rng(22)

    def vowel_wi(dur, f0=220.0):          # '위→이' : F1 300 / F2 2200 / F3 3000
        L = int(SR * dur)
        t = np.arange(L) / SR
        f = f0 * 2 ** (0.15 * np.sin(2 * np.pi * 5 * t) / 12)
        src = 2 * ((np.cumsum(f) / SR) % 1) - 1
        f2 = 1700 + 500 * np.minimum(1, t / 0.08)      # '위' 의 입술 모양 → '이'
        v = _resonator(src, 300, 70) * 300 / 800 + _resonator(src, 3000, 160) * 3000 / 800 * 0.4
        # F2 이동은 짧은 구간별로 처리
        seg = int(0.01 * SR)
        y2 = np.zeros(L)
        for i in range(0, L, seg):
            fc = float(f2[min(i, L - 1)])
            y2[i:i + seg] = _resonator(src[max(0, i - 2000):i + seg], fc, 110)[-len(y2[i:i + seg]):] * fc / 800 * 0.6
        v = v + y2
        e = np.minimum(1, t / 0.03) * np.minimum(1, (t[-1] - t) / 0.06)
        return hp(v, 120, 2) * e

    def fric(dur, attack):                # 'ㅅ(쉬)' 마찰음: 2.5~8kHz, 4.5kHz 근처
        L = int(SR * dur)
        t = np.arange(L) / SR
        n = r.standard_normal(L)
        x = bp(n, 2500, 8000, 3) + _resonator(n, 4500, 2000) * 4500 / 800 * 0.08
        e = np.minimum(1, t / attack) * np.minimum(1, (t[-1] - t) / 0.03)
        return x * e

    def rms(x):
        return np.sqrt(np.mean(x ** 2)) + 1e-12

    v1, v2 = vowel_wi(0.26), vowel_wi(0.28, 233.1)
    s1, s2 = fric(0.17, 0.05), fric(0.11, 0.008)
    v1, v2 = v1 / rms(v1), v2 / rms(v2)
    s1, s2 = 0.5 * s1 / rms(s1), 0.5 * s2 / rms(s2)
    burst = hp(r.standard_normal(int(SR * 0.008)), 1500, 2) * np.exp(-np.arange(int(SR * 0.008)) / SR / 0.002)
    burst = 0.7 * burst / np.max(np.abs(burst))
    ev = np.concatenate([s1, v1, np.zeros(int(SR * 0.10)), np.zeros(int(SR * 0.04)), burst, s2, v2])
    return repeat_event(ev, 1.6)


def cal_sparkle():
    """셰이커 한 번 흔들기(앞-뒤 두 알갱이)를 0.5초마다 똑같이. 8~13kHz 반짝임(10kHz 피크) 판단용"""
    r = np.random.default_rng(23)
    L = int(SR * 0.09)
    tt = np.arange(L) / SR

    def grain(att, amp):
        g = bp(r.standard_normal(L), 6500, 15000, 3)
        g = g + _resonator(r.standard_normal(L), 10000, 3000) * 0.04     # 10k 근처 쇳소리 성분
        return g * np.minimum(1, tt / att) * np.exp(-tt / 0.03) * amp

    ev = np.zeros(int(SR * 0.5))
    place(ev, grain(0.010, 1.0), 0)
    place(ev, grain(0.005, 0.6), int(SR * 0.25))
    return repeat_event(ev, 0.5)


def cal_chime():
    """트라이앵글 한 번을 2초마다 똑같이 + 윈드차임 잔향. 12kHz 위 공기감 판단용"""
    r = np.random.default_rng(24)
    L = int(SR * 2.0)
    tt = np.arange(L) / SR
    # 트라이앵글: 비조화 배음, 높은 배음일수록 빨리 사라짐
    parts = [(1210, 0.2, 1.4), (3480, 0.25, 1.2), (6150, 0.3, 1.0), (9020, 0.3, 0.9),
             (11640, 0.35, 0.8), (13870, 0.7, 0.7), (15930, 0.6, 0.6), (17820, 0.45, 0.5)]
    tri = sum(a * np.sin(2 * np.pi * f * tt + r.uniform(0, 6.28)) * np.exp(-tt / d) for f, a, d in parts)
    tri += hp(r.standard_normal(L), 9000, 4) * np.exp(-tt / 0.004) * 0.5        # 때리는 순간
    # 윈드차임: 작은 금속 막대 몇 개가 0.3초 간격으로 살짝
    ch = np.zeros(L)
    for k, f in enumerate((12400, 14100, 15800)):
        o = int(SR * (0.35 + 0.3 * k))
        n = L - o
        t2 = np.arange(n) / SR
        ch[o:] += 0.25 * np.sin(2 * np.pi * f * t2) * np.exp(-t2 / 0.4) * np.minimum(1, t2 / 0.001)
    ev = tri + ch
    ev[-int(0.05 * SR):] *= np.linspace(1, 0, int(0.05 * SR))
    return repeat_event(ev, 2.0)



# ---------- 취향(저음·고음) 비교용 합성 믹스 ----------
# 드럼만 들으면 저음을 과하게 고르기 쉬움: 저음이 가릴 대상(보컬·중역)이 없고, 킥은 짧아서 많아도 안 답답함.
# 그래서 보컬 + 베이스 라인(계속 이어지는 저음) + 드럼 + 화음 패드를 섞고,
# 전체 스펙트럼을 대중음악 평균에 가깝게 맞춤 (저음 양이 실제 음악만큼 들어 있어야 과한 게 들림).
# 1/3옥타브 '대역 에너지' 평균 레벨 (1kHz 기준 dB). 요즘 대중음악은 40~80Hz 가 가장 큼 (극저역 30Hz대도 꽤 있음)
MIX_LTAS = ((25, -4.0), (31.5, 1.5), (40, 4.5), (50, 5.5), (63, 6.0), (80, 6.0), (125, 5.0), (250, 3.0),
            (500, 1.5), (1000, 0.0), (2000, -3.0), (4000, -6.5), (8000, -11.0), (12000, -15.0), (16000, -20.0))


def _wrap_place(buf, ev, pos):
    """루프 끝을 넘는 부분은 앞으로 감아서 더함 → 이음매 없음."""
    idx = (int(pos) + np.arange(len(ev))) % len(buf)
    np.add.at(buf, idx, ev)


def _loop_filter(f, x):
    """IIR 필터를 루프 신호에: 두 번 이어 붙여 거르고 뒤쪽 한 바퀴를 씀 (정상 상태 = 이음매 없음)."""
    return f(np.concatenate([x, x]))[len(x):]


def _note_env(L, attack=0.005, release=0.02, decay=None):
    e = np.ones(L)
    a, r = max(1, int(attack * SR)), max(1, int(release * SR))
    e[:a] = np.linspace(0, 1, a)
    e[-r:] *= np.linspace(1, 0, r)
    if decay:
        e *= np.exp(-np.arange(L) / SR / decay)
    return e


def cal_mix(bpm=120):
    """취향 비교용 합성 믹스: 보컬 + 베이스 + 드럼 + 화음, 4마디(8초) 끊김 없는 루프, 대중음악 평균 스펙트럼."""
    beat = 60 / bpm
    bar = 4 * beat
    N = int(round(SR * 4 * bar))
    roots = (55.0, 43.65, 65.41, 49.0)                     # Am  F  C  G (베이스 음역)
    chords = ((220.0, 261.6, 329.6), (174.6, 220.0, 261.6), (196.0, 261.6, 329.6), (196.0, 246.9, 293.7))

    # --- 드럼: 킥(1, 2.5, 3) · 스네어(2, 4) · 닫힌 하이햇 8분 ---
    drums = np.zeros(N)
    L = int(SR * 0.45)
    tt = np.arange(L) / SR
    f = 44 + (150 - 44) * np.exp(-tt / 0.03)                # 꼬리가 44Hz 까지 내려감 (극저역 울림)
    k_ev = np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-tt / 0.2)
    k_ev += lp(rng.standard_normal(L), 5000, 2) * np.exp(-tt / 0.0015) * 0.25
    Ls = int(SR * 0.3)
    ts = np.arange(Ls) / SR
    body = (np.sin(2 * np.pi * 190 * ts) + 0.5 * np.sin(2 * np.pi * 340 * ts)) * np.exp(-ts / 0.06)
    s_ev = 0.6 * body + bp(rng.standard_normal(Ls), 1500, 10000, 2) * np.exp(-ts / 0.1) * 0.9
    Lh = int(SR * 0.1)
    th = np.arange(Lh) / SR
    metal = sum(np.sign(np.sin(2 * np.pi * fr * th)) for fr in (205.3, 304.4, 369.6, 522.7, 540.0, 800.0))
    h_ev = hp(bp(metal + rng.standard_normal(Lh) * 0.6, 6000, 20000, 2), 7000, 4) * np.exp(-th / 0.035)
    for b in range(4):
        t0 = b * bar
        for k, g in ((0, 1.0), (1.5, 0.7), (2, 1.0)):
            _wrap_place(drums, k_ev * g, (t0 + k * beat) * SR)
        for k in (1, 3):
            _wrap_place(drums, s_ev * 0.7, (t0 + k * beat) * SR)
        for i in range(8):
            _wrap_place(drums, h_ev * (0.25 if i % 2 == 0 else 0.15), (t0 + i * beat / 2) * SR)

    # --- 베이스: 계속 이어지는 8분음표 (근음·옥타브·5도), 톱니파 + 저역 통과 ---
    bass = np.zeros(N)
    pattern = (1, 1, 2, 1, 1.5, 1, 2, 1.5)                 # 근음 배수
    step = beat / 2
    for b in range(4):
        for i, m in enumerate(pattern):
            Ln = int(step * SR * 0.95)
            tn = np.arange(Ln) / SR
            f0 = roots[b] * m
            saw = 2 * ((f0 * tn) % 1) - 1
            _wrap_place(bass, saw * _note_env(Ln, 0.004, 0.015, decay=0.6), (b * bar + i * step) * SR)
    bass = _loop_filter(lambda x: lp(x, 350, 2), bass)

    # --- 서브: 근음 사인을 마디 내내 (55 / 43.7 / 32.7 / 49Hz) → 극저역에 실제 음이 있게 ---
    sub = np.zeros(N)
    for b in range(4):
        Ln = int(bar * SR)
        tn = np.arange(Ln) / SR
        r0 = roots[b] if roots[b] < 60 else roots[b] / 2   # C(65Hz)는 한 옥타브 내려 32.7Hz
        _wrap_place(sub, np.sin(2 * np.pi * r0 * tn) * _note_env(Ln, 0.02, 0.03), b * bar * SR)
    bass = bass / (np.sqrt(np.mean(bass ** 2)) + 1e-12) + 0.7 * sub / (np.sqrt(np.mean(sub ** 2)) + 1e-12)

    # --- 화음 패드: 마디마다 부드럽게 겹침 ---
    pad = np.zeros(N)
    for b in range(4):
        Lp = int((bar + 0.4) * SR)
        tp = np.arange(Lp) / SR
        sig = sum(2 * ((fr * tp) % 1) - 1 for fr in chords[b]) / 3
        e = np.minimum(1, tp / 0.25) * np.minimum(1, np.maximum(0, (bar + 0.4 - tp) / 0.4))
        _wrap_place(pad, sig * e, b * bar * SR)
    pad = _loop_filter(lambda x: lp(hp(x, 150, 2), 2500, 2), pad)

    # --- 보컬: 모음 멜로디 (2마디 x 2), 톱니 성대음 + 포먼트 ---
    melody = ((440.0, 1), (523.3, 1), (659.3, 2), (587.3, 1), (523.3, 1), (440.0, 1), (392.0, 1))
    vowels = ((800, 1150, 2900, 3900), (400, 1600, 2700, 3300), (450, 800, 2830, 3500))
    voc = np.zeros(N)
    pos, k = 0.0, 0
    for _rep in range(2):
        for fr, beats in melody:
            Ln = int((beats * beat + 0.25) * SR)
            tn = np.arange(Ln) / SR
            f0 = fr * 2 ** (0.3 * np.sin(2 * np.pi * 5.5 * tn) * np.minimum(1, tn / 0.3) / 12)   # 비브라토
            src = 2 * ((np.cumsum(f0) / SR) % 1) - 1 + 0.05 * rng.standard_normal(Ln)
            y = sum(_resonator(src, fc, bw) * g * fc / 800
                    for fc, bw, g in zip(vowels[k % 3], (90, 110, 160, 200), (1.0, 0.8, 0.6, 0.35)))
            hold = beats * beat
            e = np.minimum(1, tn / 0.05) * np.clip((hold + 0.2 - tn) / 0.25, 0, 1)
            _wrap_place(voc, y * e, pos * SR)
            pos += beats
            k += 1
        pos = 8 * beat                                     # 두 번째 2마디
    voc = _loop_filter(lambda x: hp(x, 150, 2), voc)

    def norm(x):
        return x / (np.sqrt(np.mean(x ** 2)) + 1e-12)

    mix = norm(voc) * 1.0 + norm(bass) * 0.8 + norm(drums) * 0.8 + norm(pad) * 0.45

    # --- 전체 스펙트럼을 대중음악 평균에 맞춤 (루프 전체 FFT → 원형 필터라 이음매 없음) ---
    # 소리가 거의 없는 대역(초저역 등)을 크게 올리지 않게: 먼저 자르고(-15~+6) 부드럽게, 3번 반복
    X = np.fft.rfft(mix)
    fr = np.fft.rfftfreq(N, 1 / SR)
    centers = np.geomspace(25, 16000, 80)
    px, py = np.log([p[0] for p in MIX_LTAS]), np.array([p[1] for p in MIX_LTAS])
    tgt = np.interp(np.log(centers), px, py)
    for _ in range(5):
        # 대역 '에너지' = 칸당 평균 파워 x 대역폭(∝ c). 평균만 쓰면 저역이 10dB/decade 덜 나오고 고역이 밝아짐
        cur = np.array([10 * np.log10(np.mean(np.abs(X[(fr >= c / 2 ** (1 / 6)) & (fr <= c * 2 ** (1 / 6))]) ** 2)
                                      * c + 1e-20) for c in centers])
        corr = (tgt - cur)
        corr -= np.median(corr)                            # 전체 레벨은 상관없음 (한 대역에 고정하면 그 대역 골이 남음)
        corr = np.clip(corr, -15, 6)
        corr = np.convolve(np.pad(corr, 2, mode="edge"), np.ones(5) / 5, mode="valid")
        g = np.interp(np.log(np.maximum(fr, 1)), np.log(centers), corr)
        X = X * 10 ** (g / 20)
    X = X * np.where(fr < 18, 0, 1 / np.sqrt(1 + (20 / np.maximum(fr, 1)) ** 8))   # 20Hz 아래 완만히 컷
    return np.fft.irfft(X, N)


# ---------- 실행 ----------
if __name__ == "__main__" and len(sys.argv) > 2 and sys.argv[1] == "--only":
    # 예: python generate_signals.py --only drum_groove <출력폴더>
    name = sys.argv[2]
    out_dir = Path(sys.argv[3]) if len(sys.argv) > 3 else OUT
    out_dir.mkdir(parents=True, exist_ok=True)
    fn = globals()[name]
    fname = name[4:] if name.startswith("cal_") else name   # cal_clap → clap.wav (앱이 쓰는 이름)
    x = normalize(fn())
    if not name.startswith("cal_"):
        x = fade(x)                          # 개인화 신호는 루프 이음매가 없어야 해서 페이드 안 함
    write24(out_dir / f"{fname}.wav", x)
    print("written", out_dir / f"{fname}.wav")
elif __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    sigs = {
        "rain": rain(),
        "shaker": shaker(),
        "hihat_closed": hihat(False),
        "hihat_open": hihat(True),
        "keys": keys(),
        "clap": clap(),
        "pink_ref": pink_ref(),
    }
    for name, x in sigs.items():
        print(name)
        write24(OUT / f"{name}.wav", fade(normalize(x)))
    bdir = OUT / "bands"
    bdir.mkdir(exist_ok=True)
    for name, x in band_noise_set().items():
        print(name)
        write24(bdir / f"{name}.wav", fade(normalize(x), 30))

    # 저역 / 극저역
    ldir = OUT / "bass"
    ldir.mkdir(exist_ok=True)
    for name, x in {"kick": kick(), "sub_808": sub_808(),
                    "bassline": bassline(), "rumble": rumble()}.items():
        print(name)
        write24(ldir / f"{name}.wav", fade(normalize(x)))
    print("done")
