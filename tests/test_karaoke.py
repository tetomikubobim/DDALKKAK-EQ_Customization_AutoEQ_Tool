"""노래방: 음정 재기 · 점수 · 곡 가르기 · 보컬만 줄이는 설정 · 발음 줄 (화면 · 마이크 · 엔진 없이)."""
import ctypes
import mmap
import os
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(TMP / "cfg")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")

import numpy as np  # noqa: E402

from app.core import chains, karaoke as K, letters as LT, lyrics as L, lyrics_llm as llm, now_playing as np_, stems  # noqa: E402
from app.core.lyrics_sources import Line  # noqa: E402

R = 48000


def notes(seconds=40, seed=0):
    g, out, t = np.random.default_rng(seed), [], 1.0
    while t < seconds:
        for _ in range(int(g.integers(4, 9))):
            d = float(g.choice([.2, .3, .4, .6]))
            out.append((t, d, 60 + int(g.choice([0, 2, 4, 5, 7, 9, 11, 12, 14]))))
            t += d
        t += float(g.uniform(.6, 1.6))
    return out


def sing(ns, off=0.0, lag=0.0, key=0.0, amp=0.2, seconds=43, seed=1):
    """음표대로 부른 소리. off = 음마다 빗나가는 정도 (반음)."""
    g, m = np.random.default_rng(seed), np.full(seconds * R, np.nan)
    for t, d, p in ns:
        m[int((t + lag) * R):int((t + lag + d * 0.95) * R)] = p + key + g.normal(0, off)
    f = 440 * 2 ** ((np.nan_to_num(m, nan=69) + 0.3 * np.sin(np.arange(len(m)) * 2 * np.pi * 5.5 / R) - 69) / 12)
    ph = 2 * np.pi * np.cumsum(f) / R
    return (sum(np.sin(k * ph) / k for k in range(1, 6)) * np.isfinite(m) * amp + g.normal(0, 0.001, len(m))).astype(np.float32)


def frames(x, measure=None):
    s = K.PitchStream(measure)
    for i in range(0, len(x), R // 10):
        s.push(x[i:i + R // 10], (i + R // 10) / R, R)
    return list(s.frames)


def test_pitch():
    for rate in (44100, 48000, 96000):
        n = int(rate * K.WIN_S)
        for f in (82, 220, 440, 988):
            m, db = K.pitch(np.sin(2 * np.pi * f * np.arange(n) / rate) * 0.1, rate)
            assert abs(m - (69 + 12 * np.log2(f / 440))) < 0.05 and -24 < db < -22, (rate, f, m, db)
    assert np.isnan(K.pitch(np.zeros(3072), R)[0]) and np.isnan(K.pitch(np.random.default_rng(0).normal(0, .1, 3072), R)[0]), "조용함 · 잡음엔 음정이 없음"
    fs = frames(np.sin(2 * np.pi * 220 * np.arange(R) / R) * 0.1)
    assert abs(len(fs) - 19) <= 1 and abs(fs[0][0] - K.WIN_S / 2) < 1e-6 and abs(fs[5][0] - fs[4][0] - K.STEP_S) < 1e-6


def test_score():
    ns = notes()
    ref = frames(sing(ns))
    good = K.score(ref, frames(sing(ns, off=0.25, lag=0.15)))
    assert good.total >= 95 and good.tier == "100" and abs(good.lag - 0.15) < 0.06, good
    assert K.score(ref, frames(sing(ns, off=0.25, lag=0.1, key=-12))).total >= 95, "한 옥타브 낮게 불러도 됨"
    assert K.score(ref, frames(sing(ns, off=1.3, lag=0.15))).total >= 80, "실제 노래방처럼 후하게"
    mid = K.score(ref, frames(sing(ns, off=2.5, lag=0.15)))
    bad = K.score(ref, frames(sing([(t, d, 60) for t, d, _p in ns])))
    assert good.total > mid.total > bad.total and 40 <= mid.total < 90 and bad.total < 50, (mid, bad)
    half = K.score(ref, frames(sing(ns[:len(ns) // 2], lag=0.1)))
    assert half.sung < 65 and half.total < good.total - 20, half
    none = K.score(ref, frames(sing([])))
    assert none.tier == K.NONE and K.score(ref, []).tier == K.NONE
    hum = sing([(t / 2, 0.5, 55 + t % 7) for t in range(2, 80)], amp=0.02)
    assert K.score(ref, frames(hum)).tier == K.NONE, "마이크로 새어 들어온 반주는 부른 것이 아님"
    assert K.score(ref, frames(sing(ns, off=0.25, lag=0.15) + hum)).total >= 85
    assert K.score(ref[:40], ref[:40]) is None and K.score(frames(sing([])), ref) is None, "원곡 보컬이 거의 없으면 점수를 안 냄"
    assert [K.Score(t, 0, 0, 90).tier for t in (100, 90, 89, 75, 74, 60, 59, 40, 39, 20, 19, 0)] == ["100", "100", "90", "90", "70", "70", "50", "50", "30", "30", "0", "0"]
    for _at, name in K.TIERS + ((0, K.NONE),):
        assert (ROOT / "assets" / "ui" / "karaoke" / f"{name}.png").is_file(), name


def test_score_ends():
    """'바로 결과': 늦게 부르기 시작했거나 그만 부르고 나서 누른 몫은 안 깎음 (사용자: 중간에 누르면 점수가 박살남)."""
    ns = notes(60)
    ref = frames(sing(ns, seconds=63))
    talk = [(t, 0.3, 50 + int(t * 7) % 13 + 0.5) for t in np.arange(0.5, 60, 0.9)]

    def mic(a, b):
        x = sing([q for q in ns if a <= q[0] < b], off=0.8, lag=0.2, seconds=63)
        return frames(x + sing([q for q in talk if not a - 1 <= q[0] < b], amp=0.12, seconds=63, seed=3))
    part = mic(22, 42)
    plain, got = K.score(ref, part), K.score(ref, part, ends=True)
    assert plain.pitch < 75 and got.pitch >= 90 and got.timing >= 90 and got.sung >= 90, (plain, got)
    assert K.score(ref, mic(0, 0), ends=True).total < 30, "떠들기만 하면 그대로 낮음"
    whole = mic(0, 99)
    assert K.score(ref, whole, ends=True) == K.score(ref, whole), "다 불렀으면 같음"
    gap = [f for f in whole if not 20 < f[0] < 35]
    assert K.score(ref, gap, ends=True).sung < 85, "가운데를 안 부른 것은 봐주지 않음"


def test_score_harmony():
    """원곡에 화음 · 코러스가 겹쳐도 주 멜로디를 맞게 부르면 점수가 나옴 (사용자: 음정이 짜다). 딴 가락까지 봐주지는 않음."""
    ns = notes()
    lead, mine = sing(ns), frames(sing(ns, off=0.25, lag=0.15))
    other = frames(sing([(t, d, 60 + (i * 5 + 1) % 12) for i, (t, d, _p) in enumerate(ns)]))
    for ups in ((3,), (4,), (-3,), (-4,), (-3, 4)):
        both = lead + 0.6 * sum(sing([(t, d, p + up) for t, d, p in ns], seed=2) for up in ups)
        ref = frames(both, K.voices)
        good, bad = K.score(ref, mine), K.score(ref, other)
        assert good.pitch >= 90 and good.total >= 95, (ups, good, K.score(frames(both), mine))
        assert 0 <= bad.pitch < 30 and bad.total < 60, (ups, bad)
        x = K.Session()                                   # 반주의 키를 옮기면 같이 나는 음도 옮김
        x.ref.frames.extend(ref)
        x.mine.frames.extend(frames(sing(ns, off=0.25, lag=0.15, key=5)))
        x.key, x._keys = 5, type(x._keys)([(0.0, 5)])
        assert x.result(0, 45).pitch >= 90
    alone, old = np.array(frames(lead, K.voices)), np.array(frames(lead))
    sure = np.isfinite(alone[:, 1]) & np.isfinite(old[:, 1])
    assert np.mean(alone[sure, 1] == old[sure, 1]) > 0.97 and np.isfinite(alone[:, 3]).mean() < 0.05, "혼자 부르는 곳은 예전 그대로"

    def tone(*ps, rate=R):
        t = np.arange(int(rate * K.WIN_S)) / rate
        return sum(np.sin(2 * np.pi * 440 * 2 ** ((p - 69) / 12) * k * t) / k for p in ps for k in range(1, 8)) * 0.05
    for rate in (16000, 44100, 48000, 96000):
        m, _db, *more = K.voices(tone(64, 60, rate=rate), rate)
        got = [q % 12 for q in (m, *more) if q == q]
        assert all(any(K._apart(q, p) < 0.5 for q in got) for p in (64, 60)), (rate, got)
    for x in (np.zeros(3072), np.random.default_rng(0).normal(0, .1, 3072)):
        m, _db, *more = K.voices(x, R)
        assert np.isnan([m, *more]).all(), "조용함 · 잡음"


def test_score_rap():
    """랩: 음 높이가 없거나 빠르게 흔들림 → 음정은 안 보고 박자로. 안 부르면 (반주만 새어 들어오면) 0점."""
    g = np.random.default_rng(3)

    def rap(seed, lag=0.0, amp=0.1, skip=0, same=True):
        h, beat = np.random.default_rng(seed), np.random.default_rng(5 if same else 77)
        x, t = np.random.default_rng(seed).normal(0, 1e-4, R * 44), 1.0
        for bar in range(14):
            for _k in range(12):
                d, rest = beat.uniform(0.08, 0.2), beat.choice([0.03, 0.06, 0.14])
                n = int(d * R)
                f = np.linspace(h.uniform(100, 200), h.uniform(100, 200), n)                    # 음절마다 미끄러지는 높이
                y = (np.sin(2 * np.pi * np.cumsum(f) / R) + h.normal(0, 0.9, n)) * np.hanning(n) * beat.uniform(0.5, 1.4)
                at = int((t + lag + h.normal(0, 0.02)) * R)
                if not (skip and bar % skip) and at + n < len(x):
                    x[at:at + n] += y * amp
                t += d + rest
            t += 0.4
        return x.astype(np.float32)
    ref = frames(rap(1))
    drums = (np.repeat(g.uniform(0.2, 1.0, 44 * 4), R // 4) * g.normal(0, 0.05, R * 44)).astype(np.float32)
    back = K.PitchStream(K.level)
    for i in range(0, len(drums), R // 10):
        back.push(drums[i:i + R // 10], (i + R // 10) / R, R)
    back = list(back.frames)
    good = K.score(ref, frames(rap(2, 0.15)), back=back)
    assert good.pitch == -1 and good.total >= 90 and abs(good.lag - 0.15) < 0.11, good
    assert K.score(frames(rap(1) + 0.6 * rap(8), K.voices), frames(rap(2, 0.15)), back=back).pitch == -1, "여럿이 하는 랩도 랩"
    assert K.score(ref, frames(rap(2, 0.15, 0.015)), back=back).total >= 90, "마이크 소리가 작아도"
    assert K.score(ref, frames(rap(2, 0.15) + drums * 0.3), back=back).total >= 80, "반주가 새어 들어와도"
    assert K.score(ref, frames(drums * 0.5 + rap(1, amp=0)), back=back).tier == K.NONE, "반주만"
    half, other = K.score(ref, frames(rap(2, 0.15, skip=2)), back=back), K.score(ref, frames(rap(2, same=False)), back=back)
    assert 20 < half.total < 75 and other.total < 65, (half, other)


def test_score_lines():
    """가사가 있는 자리만 점수에. 쉬는 데서 혼자 부르거나 끝 음을 끌어도 안 깎임."""
    ns, ad = notes(), []
    ends = [t + d for (t, d, _p), (u, _d, _q) in zip(ns, ns[1:]) if u - t - d > 0.5]
    for t in ends:                                        # 원곡의 애드리브: 소절 사이마다
        ad += [(t + 0.05, 0.2, 76), (t + 0.25, 0.2, 79)]
    ref = frames(sing(ns) + sing(ad))
    mine = frames(sing(ns, off=0.25, lag=0.15))
    on = [(k / 10, not any(t <= k / 10 < t + 0.5 for t in ends)) for k in range(430)]
    with_on, no_on = K.score(ref, mine, on), K.score(ref, mine)
    assert with_on.sung >= 97 and with_on.total >= 95 and with_on.sung > no_on.sung + 3, (with_on, no_on)
    own = frames(sing(ns, off=0.25, lag=0.15) + sing([(t + 0.2, 0.4, 70) for t in ends], amp=0.3))
    assert K.score(frames(sing(ns)), own).total >= 90, "혼자 넣은 애드리브"
    assert K.score(ref, mine, [(k / 10, False) for k in range(430)]) is None, "가사가 하나도 없는 구간뿐"
    assert K.score(ref, mine, [(k / 10, None) for k in range(430)]).total == no_on.total, "가사를 모르면 다 셈"

    ls = [Line(10, "가나다라마바"), Line(13, "사아자차카타"), Line(16, "(yeah yeah)"), Line(18, "가나다라마바"), Line(21, ""), Line(40, "가나다라마바"), Line(60, "가나다")]
    sp = K.line_spans(ls)
    assert [round(a + 0.3) for a, _b in sp] == [10, 13, 18, 40, 60], "통째로 괄호인 줄 · 빈 줄은 뺌"
    assert sp[2][1] <= 21 and 43 < sp[3][1] < 48 and sp[4][1] < 66, ("줄 뒤의 긴 틈은 안 셈", sp)


def test_fill():
    """글자 색: 보컬이 쉬면 멈추고, 줄 끝에는 다 참. 되감기 · 새 줄 · 소리를 모를 때."""
    x = np.random.default_rng(0).normal(0, 0.0008, 20 * R).astype(np.float32)      # 찌꺼기 소리
    for a, b in ((0.5, 1.5), (3.0, 4.0), (6.0, 8.5)):
        i = np.arange(int(a * R), int(b * R))
        x[i] += (0.2 * np.sin(i / 30)).astype(np.float32)
    v = K.Voice()
    assert v.on(1.0) is None
    for i in range(0, len(x), R // 10):
        v.push(x[i:i + R // 10], (i + R // 10) / R, R)
    assert v.on(1.0) and v.on(2.2) is False and v.on(2.2, 3.2) and v.on(30.0) is None

    def run(f, t, plan, a, b):
        got = []
        for c in np.arange(a, b, 0.03):
            got.append(f.at(t, plan, c, c))
        return got
    one, two = (8.0, 5.0, 0.3), (10.0, 20.0, 0.3)            # (음절 수, 다음 줄, 음절 길이 어림)
    f = K.Fill(v)
    u = run(f, 0.0, one, 0.0, 5.0)
    at = lambda s: u[int(s / 0.03)]
    assert at(0.3) == 0 and 0.2 < at(1.4) < 0.6 and abs(at(1.8) - at(2.8)) < 1e-9 and at(3.9) > 0.8 and u[-1] == 1.0, [round(at(s), 2) for s in (0.3, 1.4, 1.8, 2.8, 3.9)]
    assert all(b >= a for a, b in zip(u, u[1:])), "뒤로 안 감"
    assert not f._learned and f.at(5.0, two, 5.01, 5.01) == 0.0, "새 줄은 처음부터"
    assert len(f._learned) == 1 and 0.2 < f._learned[0] < 0.35, ("앞 줄에서 소리 난 2초쯤 / 8음절을 배움", f._learned)
    assert 0.3 < f.at(5.0, two, 6.2, 6.2) < 0.7 and f.at(5.0, two, 5.1, 5.1) == 0.0, "건너뛰기 · 되감기"
    f.forget()
    assert not f._learned
    n = run(K.Fill(K.Voice()), 0.0, (10.0, 9.0, 0.4), 0.0, 3.0)
    assert abs(n[50] - 1.5 / 3.4) < 0.03, "보컬 소리를 모르면 고르게"
    plan = K.fill_plan([Line(10, "가나다라마바"), Line(13, "사아자차카타"), Line(16, ""), Line(30, "가 (oh)")])
    assert set(plan) == {10, 13, 30} and plan[10] == (6.0, 13, 0.5) and plan[13][1] == 16 and abs(plan[30][0] - 1.8) < 1e-9, plan


def test_rounds():
    r = K.Rounds()

    def play(title, a, b, at, dur=100.0, delay=1.0, playing=True):
        for i in range(int((b - a) * 10)):
            r.push(np_.State("a", title, "", "", playing, a + i / 10, at + i / 10, dur), delay, at + i / 10)
        return at + b - a
    t = play("가", 0, 99, 1000.0)
    assert r.due(t) is None
    t = play("나", 0, 1, t)
    assert r.due(t) is None, "앞 곡의 소리가 아직 나오는 중"
    a, b, title, whole = r.due(t + 2)
    assert title == "가" and whole and abs(a - 1001) < 0.2 and abs(b - 1100) < 0.3, "소리가 늦는 만큼 뒤에서 자름"
    t = play("나", 1, 20, t)
    t = play("다", 0, 30, t)
    assert r.due(t)[2:] == ("나", False), "중간에 넘긴 곡"
    t = play("다", 0, 2, t)
    assert r.due(t + 0.5)[2:] == ("다", False) and r.title == "다", "처음으로 돌아가면 다시 부르는 것"
    t = play("다", 2, 99.5, t)
    t = play("다", 99.5, 100, t, playing=False)
    assert r.due(t + 2)[2:] == ("다", True) and r.due(t + 9) is None, "끝에서 멈춤: 한 번만"
    assert not r.whole()
    t = play("라", 0, 20, t)
    r.jumped(45.0)
    t = play("라", 65, 99, t)
    assert r.whole(), "간주를 건너뛴 만큼은 들은 셈"
    r.finish(t, 1.0)
    assert r.due(t + 3)[2:] == ("라", True)
    r.push(None, 1.0, t + 1)
    r.push(None, 1.0, t + 1.5 + r.GONE_S)
    assert r.due(t + 9) is None and r.id == ""
    # 재생 정보가 잠깐 비었다 돌아옴 (브라우저 · 앱이 막 바뀐 때): 부르던 곡을 이어서 셈
    r = K.Rounds()
    t = play("마", 0, 70, 3000.0)
    r.push(None, 1.0, t)
    r.push(None, 1.0, t + 0.5)
    t = play("마", 71, 99, t + 1)
    assert r.whole() and r.due(t + 9) is None and abs(r.start - 3001) < 0.2
    r.push(None, 1.0, t)
    assert r.id and r.due(t + 9) is None
    r.push(None, 1.0, t + r.GONE_S + 0.1)
    a, b, title, whole = r.due(t + 9)
    assert title == "마" and whole and abs(b - (t + 1)) < 0.2 and r.id == "", "정말 꺼졌으면 비기 시작한 때에서 자름"


def test_session():
    """마이크와 원곡을 스레드에서 모음. 마이크가 안 열리면 까닭만."""
    class Mic:
        closed = 0

        def __init__(self, name):
            if name == "없음":
                raise OSError("없어요")

        def take(self):
            return np.sin(2 * np.pi * 220 * np.arange(R // 10) / R).astype(np.float32) * 0.1, time.monotonic(), R

        def close(self):
            Mic.closed += 1

    class Tap(Mic):
        def __init__(self):
            pass

        def read(self, _device):
            return self.take()
    s = K.Session(Tap, Mic)
    assert not s.start("없음") and s.error == "없어요" and not s.running
    assert s.start("마이크") and s.running and s.mic_name == "마이크"
    end = time.time() + 5
    while (len(s.mine.frames) < 20 or len(s.ref.frames) < 20) and time.time() < end:
        time.sleep(0.02)
    assert len(s.mine.frames) >= 20 and len(s.ref.frames) >= 20 and s.level > -30 and not s.error
    s.stop()
    assert not s.running and Mic.closed == 1
    time.sleep(0.2)
    n = len(s.mine.frames)
    time.sleep(0.15)
    assert len(s.mine.frames) == n and Mic.closed == 2, "스레드가 끝나고 공유 메모리도 닫음"


def test_mic_back():
    """마이크가 빠졌다 돌아오면 이어서 (그때까지의 점수는 그대로). 음소거된 마이크 · 막힌 마이크는 알기 쉽게."""
    log, state = [], {"plugged": True, "x": np.full(R // 10, 0.1, np.float32)}

    class Mic:
        def __init__(self, name):
            if not state["plugged"]:
                raise OSError("마이크를 찾지 못했어요")
            log.append(name)

        def take(self):
            return (state["x"], time.monotonic(), R) if state["plugged"] else None

        def close(self):
            log.append("닫음")

    class Tap:
        read = close = lambda *a: None

    def wait(ok):
        end = time.time() + 5
        while not ok() and time.time() < end:
            time.sleep(0.02)
        assert ok()
    refresh, K.audio_devices.refresh = K.audio_devices.refresh, lambda force=False: True
    s = K.Session(Tap, Mic)
    s.QUIET_S = s.MUTE_S = 0.2
    try:
        assert not s.reopen(), "안 켰으면 안 엶"
        s.start("유믹")
        wait(lambda: len(s.mine.frames) > 5)
        frames, since = s.mine.frames, s.since
        state["plugged"] = False
        wait(lambda: s.lost and s.error)
        assert not s.reopen() and s.running and s.lost, "아직 안 꽂음"
        state["plugged"] = True
        n = len(frames)
        assert s.reopen()
        wait(lambda: not s.error and not s.lost and len(s.mine.frames) > n)
        assert s.mine.frames is frames and s.since == since and log == ["유믹", "닫음", "유믹"]
        assert not s.muted
        s.stop()
        assert log[-1] == "닫음" and not s.reopen()
        state["x"] = np.zeros(R // 10, np.float32)
        s.start("유믹")
        wait(lambda: s.muted)
        assert not s.error and not s.lost
        state["x"] = np.full(R // 10, 0.1, np.float32)
        wait(lambda: not s.muted)
        state["x"] = np.zeros(R // 10, np.float32)
        time.sleep(0.5)
        assert not s.muted, "한 번이라도 소리가 났으면 음소거가 아님 (안 부를 때 0 을 보내는 마이크)"
    finally:
        s.stop()
        K.audio_devices.refresh = refresh
    assert "개인 정보" in K.why_no_mic(RuntimeError("Error", -9999, (2, -2147024891, "")))
    assert "다른 앱" in K.why_no_mic(RuntimeError("Error", -9999, (2, -2004287478, "")))
    assert K.why_no_mic(OSError("없어요")) == "없어요" and K.why_no_mic(ValueError()) == "ValueError"


def test_new_mic():
    """앱을 켠 뒤에 꽂은 마이크도 보임. 소리를 쓰는 중에는 다시 읽지 않음."""
    from app.core import audio_devices as ad
    plugged, calls = [["책상"]], []

    class Sd:
        names = ["책상"]

        def _terminate():
            calls.append("끔")

        def _initialize():
            Sd.names = list(plugged[0])

        def query_hostapis():
            return [{"name": "Windows WASAPI"}]

        def query_devices():
            return [{"name": n, "max_input_channels": 2, "hostapi": 0, "default_samplerate": 48000.0} for n in Sd.names]

        class InputStream:
            def __init__(self, **k):
                if k["device"] == 1 and Sd.names[1] == "고장":
                    raise OSError("못 엶")

            def start(self):
                pass
            stop = close = start
    keep = sys.modules.get("sounddevice"), ad.stamp, ad._seen, set(ad._users)
    try:
        sys.modules["sounddevice"], ad.stamp = Sd, lambda: tuple(plugged[0])
        ad._seen = ("책상",)
        ad._users.clear()
        assert K.mics() == ["책상"] and not calls, "바뀐 것이 없으면 안 건드림"
        plugged[0] = ["책상", "유믹"]
        assert ad.changed() and K.mics() == ["책상", "유믹"] and len(calls) == 1 and not ad.changed()
        m = K.Mic("유믹")
        plugged[0] = ["책상", "고장"]
        assert not ad.refresh() and len(calls) == 1, "마이크를 연 동안에는 그대로"
        m.close()
        assert K.mics() == ["책상", "고장"] and len(calls) == 2
        try:
            K.Mic("고장")
            raise AssertionError
        except OSError:
            assert not ad._users, "못 연 마이크는 안 붙들고 있음"
    finally:
        sys.modules.pop("sounddevice", None)
        if keep[0] is not None:
            sys.modules["sounddevice"] = keep[0]
        ad.stamp, ad._seen = keep[1], keep[2]
        ad._users.clear()
        ad._users.update(keep[3])


def test_tap():
    """엔진 공유 메모리(시험용 Local\\ 이름)에서 보컬 갈래만, 들릴 때와 함께."""
    if sys.platform != "win32":
        return
    dev = "{TEST-KARA-%d}" % os.getpid()
    m = mmap.mmap(-1, K.SHM_SIZE, tagname="Local\\DDALKKAK_EQ_stem_" + stems.gid_of(dev))
    h = K._StemShm.from_buffer(m)
    h.magic, h.version, h.rate, h.active, h.delay, h.gen, h.stem_gen = 0x534B4444, 2, R, 1, R, 1, 1
    voc = [np.frombuffer(m, np.float32, K.RING, K.HEADER + (2 + c) * K.RING * 4) for c in (6, 7)]
    base = K.RING - 1000                                  # 링의 끝을 넘어가는 자리
    h.stem_pos, h.write = base, base + R // 2
    t = K.VocalTap()
    assert t.read(dev) is None, "처음에는 자리만 봄"
    i = np.arange(base, base + 4800) & (K.RING - 1)
    want = np.sin(np.arange(4800) / 20).astype(np.float32)
    voc[0][i], voc[1][i] = want, want
    for c in (0, 1):
        np.frombuffer(m, np.float32, K.RING, K.HEADER + c * K.RING * 4)[i] = 0.5
    h.stem_pos = base + 4800
    x, end, rate = t.read(dev)
    assert rate == R and np.allclose(x, want, atol=1e-6)
    assert abs(end - time.monotonic() - (4800 + R - R // 2) / R) < 0.05, "늦춤만큼 뒤에 들림"
    assert np.allclose(t.back, 0.5 - want, atol=1e-6), "반주 = 들어온 소리 - 보컬"
    assert t.read(dev) is None and t.read("{없는-장치}") is None
    t.close()
    assert ctypes.sizeof(K._StemShm) <= K.HEADER
    text = (ROOT / "engine" / "apo" / "StemShm.h").read_text("utf-8")
    assert "kStemVersion = 2;" in text and "kStemRing = 1u << 19" in text and "kStemCount = 6" in text, "엔진 쪽 모양이 바뀌면 여기도"
    names = [x.split(">")[-1].strip().split(";")[0].split()[-1] for x in text[text.index("struct StemShm"):text.index("float in[2]")].splitlines() if ";" in x and "//" != x.strip()[:2]]
    assert len(names) == len(K._StemShm._fields_) + 1 and names[-3:] == ["hushGen", "hushTo", "28]"] and ctypes.sizeof(K._StemShm) == 28 * 4, names
    # 옛 소리 끄기: 지금 스트림일 때만 적음
    assert not t.hush(dev, 9, 777.0) and h.hush_gen == 0 and t.hush(dev, 1, 777.4) and (h.hush_gen, h.hush_to) == (1, 777) and not t.hush("{없는-장치}", 1, 5)
    del h, voc
    m.close()


def test_heard():
    """되감기 · 멈춤 · 다시 재생 뒤에도 들리는 자리와 가사가 같음. 옮긴 자리는 그 소리가 나올 때까지 기다림."""
    from app.core.heard import Heard
    from app.ui.lyrics_page import SongClock

    def play(plan, frozen, delay=2.0, seconds=60.0, length=200.0, watch=None):
        """plan = [(때, 할 것, 값)], frozen = 멈추면 엔진도 멈춤. 늘 (때, 들리는 곡과 위치, 계산한 위치, 기다리는 중). watch(때, Heard, 들리는 것)."""
        h, sc, out, dt = Heard(), SongClock(), [], 0.02
        song, pos, playing, write, sent, moved = "a", 30.0, True, 500 * 48000, [], 1000.0
        fed = [(None, 0.0)] * int(delay / dt)                  # 엔진 안에 늦춰 둔 소리 (앞의 것부터)
        fed = [("a", 30.0 - delay + k * dt) for k in range(len(fed))]
        state, plan = None, list(plan)
        for n in range(int(seconds / dt)):
            now = 1000 + n * dt
            if plan and now - 1000 >= plan[0][0]:
                _t, what, v = plan.pop(0)
                if what == "seek":
                    pos = v
                elif what == "song":
                    song, pos = v, 0.0
                else:
                    playing = what == "play"
                moved = now
            if playing:
                pos += dt
            if playing or not frozen:
                write += round(dt * 48000)
                fed.append((song if playing else None, pos))
                ear = fed.pop(0)
            else:
                ear = (None, 0.0)
            if n % 25 == 0:                                    # 재생 정보는 0.5초마다
                state = np_.State("app", song, "", "", playing, pos, now, length, 1.0, True, moved=moved)
            got = h.position(state, sc.position(state, now), (1, write, round(delay * 48000), 48000), now)
            sent.append((now - 1000, ear, got, h.waiting, state.title))
            if watch is not None:
                watch(now - 1000, h, ear)
        return sent

    def check(rows, skip=()):
        for t, (song, at), got, waiting, title in rows:
            if song is None or any(a <= t < b for a, b in skip):
                continue
            if waiting:                                        # 옛 소리: 화면은 새 자리에 가만히
                continue
            assert song == title and abs(at - got) < 0.12, (t, song, at, got)
    rows = play([(10, "seek", 0.0)], False)
    check(rows, [(10, 10.6)])                                  # 알려 올 때까지
    wait = [r for r in rows if r[3]]
    assert 1.4 <= len(wait) * 0.02 <= 2.05 and all(r[2] < 0.6 for r in wait) and abs(wait[-1][0] - 12) < 0.1, "처음에서 기다렸다가 소리와 같이"
    after = [r[2] for r in rows if r[0] >= 10.6]
    assert all(b >= a - 1e-6 for a, b in zip(after, after[1:])), "가사가 뒤로 안 튐"
    for frozen in (False, True):
        check(play([(10, "pause", 0), (18, "play", 0), (30, "seek", 90.0), (40, "pause", 0), (41, "play", 0)], frozen), [(18, 18.6), (30, 30.6), (10, 10.6), (40, 41.6)])
    check(play([(10, "pause", 0), (12, "seek", 0.0), (16, "play", 0)], True), [(10, 10.6), (16, 16.6), (17.9, 18.1)])
    check(play([(10, "song", "b")], False), [(10, 10.6)])
    # 노래방 (6초): 사람이 옮기면 옛 소리를 끌 자리를, 곡이 저절로 끝나면 앞 곡의 자리를 알려 줌
    cuts, tails, lefts = [], [], []

    def watch(t, h, ear):
        if h.cut is not None:
            cuts.append((t, *h.cut))
            h.cut = None
        if h.tail is not None:
            tails.append((t, h.tail, ear))
        if h.waiting:
            lefts.append((t, h.left))
            assert h.begin[0] > 0
    rows = play([(10, "seek", 90.0)], False, 6.0, watch=watch)
    assert len(cuts) == 1 and cuts[0][1] == 1 and abs(cuts[0][2] - (500 + 10) * 48000) < 0.1 * 48000 and cuts[0][0] < 10.6 and not tails
    assert abs(lefts[0][1] - 5.5) < 0.6 and lefts[-1][1] < 0.05 and abs(lefts[-1][0] - 16) < 0.1
    check(rows, [(10, 10.6)])
    cuts.clear()
    play([(10, "song", "b")], False, 6.0, watch=watch)
    assert len(cuts) == 1 and not tails, "부르다 말고 다음 곡으로"
    cuts.clear()
    play([(10, "song", "b")], False, 6.0, length=40.2, watch=watch)
    assert not cuts and abs(tails[0][0] - 10) < 0.6 and abs(tails[-1][0] - 16) < 0.1, "곡이 끝나서 넘어감"
    assert all(e[0] == "a" and abs(e[1] - x) < 0.12 for _t, x, e in tails)
    tails.clear()
    play([(10, "seek", 0.0)], False, 6.0, length=41.0, watch=watch)
    assert not cuts and not tails, "한 곡 반복으로 처음부터"
    rows = play([(10, "seek", 39.0)], False, 6.0, watch=watch)      # 1초 끊김: 기다리지도 끄지도 않고, 그 자리까지는 이어서
    assert not cuts and not any(r[3] for r in rows)
    check(rows, [(16, 16.1)])
    h, s = Heard(), np_.State("app", "a", "", "", True, 5.0, 100.0, 200.0)
    assert h.position(s, 5.0, None, 100.0) is None and h.position(s, 5.0, (1, 9, 96000, 48000), 101.0) == 3.0
    assert h.position(s, 7.0, (1, 9, 96000, 48000), 103.0) is None, "이 장치로 안 듣는 중"
    # 듣다가 켬 · 더 길게 늦춤: 엔진이 그만큼 쉬었다가 그 자리부터 이어 줌 → 가사도 거기서 기다림
    h, w = Heard(), 480000
    assert h.position(s, 5.0, (1, w, 0, 48000), 100.0) is None and not h.waiting, "안 늦추면 재생 앱의 위치 그대로"
    assert h.position(s, 6.0, (1, w + 48000, 96000, 48000), 101.0) == 6.0 and h.waiting and h.left == 2.0
    assert h.position(s, 7.0, (1, w + 96000, 96000, 48000), 102.0) == 6.0 and h.left == 1.0 and h.position(s, 8.5, (1, w + 168000, 96000, 48000), 103.5) == 6.5 and not h.waiting
    assert h.position(s, 9.0, (1, w + 192000, 288000, 48000), 104.0) == 9.0 and h.left == 6.0 and h.cut is None


def test_key():
    """키: 드럼만 빼고 옮긴 뒤 같은 만큼 늦춘 드럼을 더함. 점수도 옮긴 음으로."""
    s = chains.Setup()
    s.key = 2
    assert "KeyShift" not in chains.build_text(s, TMP)[0] and '"key"' not in s.to_json() and s.key_now() == 0, "노래방일 때만"
    s.mr = K.OFF_DB
    text = chains.build_text(s, TMP)[0]
    assert ("Copy: L=L+-1*VOCL+-1*DRUML R=R+-1*VOCR+-1*DRUMR\nChannel: L R\nKeyShift: Semitones 2\nChannel: DRUML DRUMR\nKeyShift: Semitones 0\n"
            "Channel: all\nCopy: L=L+DRUML R=R+DRUMR\nChannel: all") in text.replace("\nChannel: all\nChannel: L R", "\nChannel: L R"), text
    s.mr = -12.0
    text = chains.build_text(s, TMP)[0]
    assert text.index("+VOCL") < text.index("KeyShift: Semitones 2") < text.index("L=L+DRUML"), "남긴 보컬도 같이 옮김"
    s.raw_ab = True
    assert s.key_now() == 0 and "KeyShift" not in chains.raw_text(s, TMP)[0]
    d = stems.default()
    d["on"], d["drums"]["mute"] = True, True
    assert "+DRUML" not in "\n".join(stems.lines(d, key=-3)), "끈 드럼은 다시 안 넣음"

    head = (ROOT / "engine" / "core" / "KeyShift.h").read_text("utf-8")
    assert "NextPow2(static_cast<int>(std::ceil(fs * 0.06)))" in head and "Size(fs) + Size(fs) / 4 + 64" in head, "늦어지는 길이가 바뀌면 key_delay 도"
    assert round(K.key_delay(48000) * 48000) == 4096 + 1024 + 64 and round(K.key_delay(96000) * 96000) == 8192 + 2048 + 64

    ns = notes()
    x = K.Session()
    x.ref.frames.extend(frames(sing(ns)))
    x.mine.frames.extend(frames(sing(ns, off=0.25, lag=0.15, key=3)))
    assert x.result(0, 45).total < 60
    x.key, x._keys = 3, type(x._keys)([(0.0, 3)])
    assert x.result(0, 45).total >= 95, "반주를 올렸으면 올려 부른 것이 맞음"


def test_setup():
    s = chains.Setup()
    m = s.main_chain()
    assert "StemSplit" not in chains.build_text(s, TMP)[0]
    s.mr = K.OFF_DB
    text = chains.build_text(s, TMP)[0]
    assert "Device: all\nChannel: all\nStemSplit: Delay 600 Auto\nCopy: L=L+-1*VOCL R=R+-1*VOCR\nChannel: all" in text, text
    assert s.stems_for(m) == {} and m.stems == {} and not s.stems_on(), "스템EQ 설정은 그대로"
    assert chains.Setup.from_json(s.to_json()).mr == K.OFF_DB
    s.mr = -12.0
    text = chains.build_text(s, TMP)[0]
    assert "Preamp: -12.00 dB" in text and "+VOCL" in text
    # 꺼 둔 스템 설정은 안 걸고 지연만, 켜 둔 것은 보컬만 바꿈. 켜 둔 장치는 장치 것에
    m.stems = {**stems.default(), "delay": 1000, "auto": False}
    m.stems["bass"]["gain"] = 5.0
    text = chains.build_text(s, TMP)[0]
    assert "StemSplit: Delay 1000\n" in text and "BASS" not in text
    d = stems.default()
    d["on"], d["drums"]["mute"], d["vocals"]["gain"] = True, True, 6.0
    s.chains.append(chains.Chain("{AB-1}", "헤드폰", True, [], d))
    s.mr = K.OFF_DB
    text = chains.build_text(s, TMP)[0]
    mine = text[text.index("Device: {AB-1}"):]
    assert text.count("StemSplit") == 2 and "Copy: L=L+-1*VOCL+-1*DRUML" in mine and "Preamp: 6.00" not in text
    assert d["vocals"]["gain"] == 6.0 and not d["vocals"]["mute"]
    m.enabled = False                                     # '모든 장치'를 꺼 둬도 노래방은 됨
    assert chains.build_text(s, TMP)[0].count("StemSplit") == 2
    s.raw_ab = True
    assert "VOC" not in chains.raw_text(s, TMP)[0], "원음과 비교 중에는 보컬도 그대로"
    # 다른 갈래만 듣는 중에도 남기라고 한 보컬은 들림
    d = stems.default()
    d["on"], d["bass"]["solo"] = True, True
    assert not stems.silent(stems.without_vocals(d, -12.0), "vocals") and stems.silent(stems.without_vocals(d, K.OFF_DB), "vocals")


def test_pron():
    ja = [Line(1, "夜に駆ける"), Line(2, ""), Line(3, "沈むように"), Line(4, "溶けてゆくように")]
    en = [Line(i, "hello my friend") for i in range(4)]
    assert llm.needs_pron(ja) and not llm.needs_pron(en) and llm.needs_pron(en, True)
    assert not llm.needs_pron([Line(1, "안녕하세요")], True) and not llm.needs_pron([Line(1, "夜に駆ける", ["요루니 카케루", "밤을 달리다"])])
    assert llm.needs_pron([Line(1, "夜に駆ける", ["밤을 달리다"])]) and not llm.needs_pron([Line(1, "")], True)
    asked = []

    def ask(system, prompt, *_a):
        asked.append(system)
        return "[0] 요루니 카케루\n[2] 시즈무요오니\n[3] 토케테유쿠요오니" if system == llm.PRON_SYSTEM else "[0] 밤을 달리다\n[2] 가라앉듯이\n[3] 녹아가듯이"
    try:
        llm.connect(ask)
        f = L.Finder(L.Store(Path(tempfile.mkdtemp())), [])
        t, r = L.Track("夜に駆ける", "YOASOBI"), L.Result(True, ja, "alsong")
        f.store.put(t, r)
        f.pronounce(t, r)
        f.translate(t, r)                                 # 같이 돌아도 서로 안 지움
        got, end = [], time.time() + 5
        while len(got) < 2 and time.time() < end:
            x = f.poll_translation()
            got += [x] if x else []
            time.sleep(0.01)
        assert [x[2] for x in got] == ["", ""] and not f.pronouncing(t)
        x = f.store.get(t).lines
        assert (x[0].pr, x[0].tr) == ("요루니 카케루", "밤을 달리다") and x[1].pr == "" and got[1][1].lines[0].pr and got[1][1].lines[0].tr
        assert not llm.needs_pron(x)

        def broken(*_a):
            raise ValueError("한도 초과")
        llm.connect(broken)
        t2 = L.Track("다른 곡")
        for _ in range(2):                                # 안 됐던 곡은 알아서 또 묻지 않음
            f.pronounce(t2, r, auto=True)
            time.sleep(0.2)
        assert f.poll_translation()[2] == "발음을 적지 못했어요: 한도 초과" and f.poll_translation() is None
    finally:
        llm.connect(None)
    from app.ui.lyrics_view import sub_lines
    a = Line(1, "原", ["번역"], "", "발음")
    assert sub_lines(a, True, True) == ["발음", "번역"] and sub_lines(a, False, True) == ["번역"]
    assert sub_lines(Line(1, "原", ["옛 발음", "번역"], "새 번역", ""), True, True) == ["옛 발음", "새 번역"]
    same = Line(1, "(Hehe... cheers♡)", [], "(히히... 건배♡)", "(hehe… Cheers♡)")
    assert sub_lines(same, True, True) == ["(히히... 건배♡)"] and sub_lines(same, True, False) == [], "발음이 원문과 똑같으면 한 번만"
    assert sub_lines(Line(1, "Cheers", ["cheers", "건배"]), True, True) == ["건배"] and sub_lines(Line(1, "Cheers", [], "", "치어스"), True, True) == ["치어스"]
    assert sub_lines(Line(1, "原", ["옛 발음"], "새 번역", ""), True, True) == ["옛 발음", "새 번역"] and sub_lines(Line(1, "原", [], "", "발음"), True, False) == ["발음"]


def test_letter_plans():
    """가사 → 음소, 발음 줄 ↔ 원문."""
    def names(text):
        return " ".join(p for x in LT.phones(text) for p in x.ps)
    assert names("값 싸") == "k a p s a" and names("Hello") == "h ə l oʊ" and names("walkin'") == "w ɔː k ɪ n"
    assert names("きっと しゃ") == "k i t o ɕ a" and names("カー") == "k a" and LT.english("zzyxgrum"), "사전에 없는 낱말도 읽음"
    assert LT.phones("君の") is None and LT.plan("永遠") is None and LT.plan("Привет") is None and LT.plan("...") is None
    p = LT.plan("君の名は", "키미노 나와")
    assert p.main == [(0, 0), (1, 4), (2, 6), (3, 8)] and p.pron[0] == (0, 0) and p.pron[-1] == (5, 8) and p.ends == (4, 6)
    assert [c for c, _k in LT.plan("我爱你", "워 아이 니").main] == [0, 1, 2]
    p = LT.plan("I love you", "아이 러브 유")                # 영어는 사전으로, 발음 줄은 낱말끼리
    assert p.main[0] == (0, 0) and {c for c, k in p.pron if k == 1} == {3} and p.pron[-1][0] >= 6
    assert max(LT.ID[x] for ps in (LT._FIRST, LT._LAST, *LT._MID, *(b for _a, b in LT._SPELL)) for x in ps if x != "_") < 392
    assert all(len(s) == 1 or {s[:-1], s[-1]} <= set(LT.ID) for s in LT._KANA.values()) and set(LT._ARPA.values()) <= set(LT.ID)


class FakeModel:
    """정해진 때에 정해진 음소가 들리는 모델. 소리의 첫 샘플 대신 창의 끝(곡 위치)을 넣어 줌."""
    ms, calls = 30.0, 0

    def __init__(self, when):
        self.when, self.end = when, 0.0                    # [(때, 음소 번호)]

    def emit(self, _x, ids):
        FakeModel.calls += 1
        n = int(LT.WIN_S / LT.HOP)
        e = np.full((n, len(ids) + 2), -9.0)
        e[:, 0] = e[:, -1] = 0.0
        for t, i in self.when:
            k = round((t - self.end + LT.WIN_S) / LT.HOP)
            if 0 <= k < n and t < self.end:
                e[k:k + 3, 0], e[k:k + 3, 1 + ids.index(i) if i in ids else 0] = -6.0, 0.0
        return e

    def close(self):
        pass


def test_letters():
    """듣는 동안 맞추기: 들리기 전에 맞고, 이미 채운 글자는 안 바뀌고, 저장해서 다음에 씀."""
    text = ["나비야 나비야", "이리 날아 오너라", "노랑나비 흰나비"]
    times = [10.0, 14.0, 18.0]
    plans = [LT.plan(x) for x in text]
    when = [(t + 0.2 + k * 0.12, i) for t, p in zip(times, plans) for k, i in enumerate(p.ids)]
    store = LT.Store(Path(tempfile.mkdtemp()))
    song = "k", 24.0, [(t + d, x, "") for t, x, d in zip(times, text, (0.3, -0.3, 0.2))]      # 가사 시각은 조금씩 틀림

    def play(k, m, a, b, seg=0.0, lead=2.0):
        """곡 위치 a ~ b 를 0.8초씩 들음. seg = (프레임 − 곡 위치)."""
        for end in np.arange(a + lead, b + lead, 0.8):
            k.mark((1, int((end + seg) * R), int(lead * R), R), end - lead, 0.0, True)
            m.end = end
            k._listen(m, np.zeros(1000, np.float32), int((end + seg) * R), R)
    k, m = LT.Letters(store=store), FakeModel(when)
    k.set_song(*song)
    k._load()
    play(k, m, 0, 9.0)
    t0 = song[2][0][0]
    a, b = k.upto(t0, 10.1), k.upto(t0, 10.2 + 0.12 * 2.5)
    assert a == (0.0, 0.0) and 0.9 < b[0] < 2.1, (a, b)
    seen = k.upto(t0, 10.6)
    play(k, m, 9.0, 24.0)
    assert abs(k.upto(t0, 10.6)[0] - seen[0]) < 0.3 and k.upto(t0, 13.9)[0] == len(text[0])
    for t, (lt, x, _p), p in zip(times, song[2], plans):
        for c, i in p.main:
            assert k.upto(lt, t + 0.2 + i * 0.12 - 0.05)[0] <= c + 0.05 <= k.upto(lt, t + 0.2 + i * 0.12 + 0.06)[0] + 0.05, (x, c)
    k.stop()
    # 다음에 틀면 처음부터 (모델 없이)
    n, k = FakeModel.calls, LT.Letters(store=store)
    k.set_song(*song)
    k._load()
    assert k.upto(t0, 13.9)[0] == len(text[0])
    play(k, m, 0, 24.0)
    assert FakeModel.calls == n, "저장된 줄은 다시 안 맞춤"
    k.set_song("k", 34.0, song[2])
    k._load()
    assert k.upto(t0, 13.9) is None, "길이가 다른 버전에는 안 씀"
    # 가사가 다른 노래: 안 채움
    k = LT.Letters(store=LT.Store(Path(tempfile.mkdtemp())))
    k.set_song("x", 60.0, [(t, "컴퓨터 프로그램", "") for t in times])
    k._load()
    play(k, m, 0, 24.0)
    assert all(k.upto(t, 99) is None for t in times) and not k._song.final
    # 가사 시각이 통째로 1.4초 늦고, 못 알아들은 소리가 섞여도: 차례로 자리를 잡고 늦은 만큼을 배움
    text2 = ["나비야 나비야", "이리 날아 오너라", "노랑나비 흰나비", "춤을 추며 오너라", "봄바람에 꽃잎도"]
    t2 = [6.0 + 3.0 * i for i in range(5)]
    p2 = [LT.plan(x) for x in text2]
    w2 = [(t + 0.1 + n * 0.1, 200 if n == 7 else i) for t, p in zip(t2, p2) for n, i in enumerate(p.ids)]
    k = LT.Letters(store=LT.Store(Path(tempfile.mkdtemp())))
    k.set_song("late", 24.0, [(t + 1.4, x, "") for t, x in zip(t2, text2)])
    k._load()
    play(k, FakeModel(w2), 0, 22.0)
    lag, n = k.lag("late", 0.0)
    assert n == 5 and abs(lag + 1.3) < 0.1 and k.lag("다른 곡", 0.0) is None and abs(k.lag("late", 1.4)[0] - 0.1) < 0.1
    for t, p in zip(t2, p2):
        for c, i in p.main[4:]:
            assert k.upto(t + 1.4, t + 0.1 + i * 0.1 - 0.06)[0] <= c + 0.05 and k.upto(t + 1.4, t + 0.1 + i * 0.1 + 0.08)[0] >= c
    # 되감기: 옮긴 자리의 소리가 나올 때까지 쉬고, 반쯤 들은 줄은 저장하지 않음
    k = LT.Letters(store=LT.Store(Path(tempfile.mkdtemp())))
    k.set_song(*song)
    k._load()
    play(k, m, 0, 11.0)
    k.mark((1, int(13 * R), 2 * R, R), 5.0, 0.0, False)
    assert not k._ok
    play(k, m, 15.0, 24.0, seg=40.0)
    assert k._from >= 54 * R and list(k._song.final) and all(not x.startswith("0|") for x in k._song.final)
    # 옮긴 자리의 소리를 기다리는 동안 미리 맞춤: 들리기 전에 첫 줄이 다 되어 있음
    k = LT.Letters(store=LT.Store(Path(tempfile.mkdtemp())))
    k.set_song(*song)
    k._load()
    at = 13.7                                              # 이 자리로 옮김 = 100초째에 들어온 소리
    for end in np.arange(0.8, 5.0, 0.8):
        frame = int((100 + end) * R)
        k.mark((1, frame, 6 * R, R), at, 0.0, True, (100 * R, at))
        m.end = at + end
        k._listen(m, np.zeros(1000, np.float32), frame, R)
    x = k._song.sung[song[2][1][0]]
    assert abs(x.at[0] - 14.2) < 0.06 and k.upto(song[2][1][0], at) == (0.0, 0.0) and k._from == 100 * R and song[2][0][0] not in k._song.sung
    k.mark((1, int(106.1 * R), 6 * R, R), at + 0.1, 0.0, True)
    assert k._from == 100 * R, "소리가 나오기 시작해도 이어짐"
    assert k.share(song[2][1][0], 99.0) == 1.0 and 0 < k.share(song[2][1][0], 14.8) < 1 and k.share(1.0, 5.0) is None


def test_letters_rough():
    """옆 줄의 비슷한 소리에 첫 낱말만 붙지 않고, 못 알아들은 줄은 배운 늦음과 빠르기로 어림하고, 나중에 알아들으면 고침."""
    text = ["나비야 나비야", "노랑나비 흰나비", "춤을 추며 오너라", "이리 날아 오너라", "봄바람에 꽃잎도", "나비야 이리 오너라 나비야 이리 오너라"]
    times = [6.0 + 4.0 * i for i in range(6)]
    plans = [LT.plan(x) for x in text]

    def heard(bad=()):
        return [(t + 0.5 + n * 0.1, 200 if j in bad else i) for j, (t, p) in enumerate(zip(times, plans)) for n, i in enumerate(p.ids)]

    def play(k, m, a, b, lead=4.0):
        for end in np.arange(a + lead, b + lead, 0.8):
            k.mark((1, int(end * R), int(lead * R), R), end - lead, 0.0, True)
            m.end = end
            k._listen(m, np.zeros(1000, np.float32), int(end * R), R)

    def new():
        k = LT.Letters(store=LT.Store(Path(tempfile.mkdtemp())))
        k.set_song("r", 40.0, [(t, x, "") for t, x in zip(times, text)])
        k._load()
        return k
    # 앞 줄과의 사이에 첫 낱말('이리')만 먼저 들림: 줄은 제자리에
    stray = [(16.3 + n * 0.1, i) for n, i in enumerate(plans[3].ids[:4])]
    k = new()
    play(k, FakeModel(sorted(heard() + stray)), 0, 28.0)
    assert len(k._song.final) == 6 and abs(k._song.sung[times[3]].at[0] - 18.5) < 0.06, k._song.sung[times[3]].at
    # 다섯째 줄을 못 알아들음: 시작할 때가 되면 어림해서 고르게, 저장은 안 함
    k = new()
    play(k, FakeModel(heard({4})), 0, 22.0)
    assert k.upto(times[4], 99) is None and len(k._song.final) >= 4
    play(k, FakeModel(heard({4})), 22.0, 25.0)
    x = k._song.sung[times[4]]
    n = len(plans[4].ids)
    assert x.rough and abs(x.at[0] - 22.5) < 0.1 and abs(x.end - (22.5 + 0.1 * n)) < 0.3 and k.share(times[4], 99.0) == 1.0, (x.at[0], x.end)
    assert not any(y.startswith("4|") for y in k._song.final) and not k._song.sung[times[3]].rough
    # 되감으면 어림은 지우고 다시 들음. 이번에는 알아들음
    k.mark((1, int(26 * R), 4 * R, R), 21.0, 0.0, True)
    assert times[4] not in k._song.sung and times[3] in k._song.sung
    k = new()
    play(k, FakeModel(heard({4})), 0, 25.0)
    assert k._song.sung[times[4]].rough and any(y.startswith("4|") for y in k._song.tried)
    m = FakeModel(heard())
    play(k, m, 25.0, 25.5)
    x = k._song.sung[times[4]]
    assert not x.rough and any(y.startswith("4|") for y in k._song.final), "다 들었던 줄도 다음 줄이 끝나기 전에 더 잘 맞으면 고침"


def test_letters_thread():
    """스레드: 소리를 읽어 맞추고, 프로그램이 죽으면 조용히 멈춤."""
    from types import SimpleNamespace as NS
    ends = iter(range(1, 1000))

    class Tap:
        seen = (0, 0)

        def read(self, _d):
            n = next(ends)
            self.seen = 7, n * 4800
            return np.zeros(4800, np.float32), 0.0, R

        def close(self):
            pass

    def broken():
        raise OSError("usage: DdkStem")
    k = LT.Letters(Tap, broken, LT.Store(Path(tempfile.mkdtemp())))
    k.start()
    end = time.time() + 3
    while k.state != "error" and time.time() < end:
        time.sleep(0.01)
    assert k.state == "error" and "usage" in k.error
    k.stop()
    asked = []
    k = LT.Letters(Tap, lambda: NS(ms=20.0, emit=lambda x, ids: asked.append(len(x)), close=lambda: asked.append("closed")), LT.Store(Path(tempfile.mkdtemp())))
    k.set_song("k", 60.0, [(0.5, "나비야 나비야", ""), (5.0, "이리 날아 오너라", "")])
    k.start()
    end = time.time() + 5
    while not asked and time.time() < end:
        k.mark((7, 48000, 1000, R), 0.98, 0.0, True)
        time.sleep(0.02)
    assert asked and asked[0] == int(LT.WIN_S * LT.RATE)
    k.stop()
    end = time.time() + 3
    while asked[-1] != "closed" and time.time() < end:
        time.sleep(0.01)
    assert asked[-1] == "closed" and k.state == "off"


def test_letters_delay():
    """노래방에서만 6초, 저장 안 함."""
    s = chains.Setup()
    s.mr, s.ahead = -100.0, LT.DELAY_MS
    t = "\n".join(chains._front_lines(s))
    assert "StemSplit: Delay 6000 Auto" in t and "ahead" not in s.to_json()
    s.mr = 0.0
    assert not any("StemSplit" in x for x in chains._front_lines(s))
    s.main_chain().stems = {**stems.default(), "on": True}
    assert any(x.startswith("StemSplit: Delay 600") for x in chains._front_lines(s))
    x = np.sin(2 * np.pi * 440 * np.arange(R) / R)
    y = LT.to_16k(x, R, 16000)
    assert abs(np.abs(y[1000:-1000]).max() - 1) < 0.01 and np.argmax(np.abs(np.fft.rfft(y))) == 440


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print("ok", name)
    print("passed")
