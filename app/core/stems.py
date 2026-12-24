"""
스템별 EQ: 지금 나오는 소리를 보컬 · 베이스 · 나머지 · 드럼 (여섯 갈래면 기타 · 피아노도)으로 실시간 분리해서 따로 만짐.

- 분리 모델 = HTDemucs (Meta, MIT). 가중치(84 MB, 여섯 갈래는 55 MB)는 처음 켤 때 공식 배포처에서 받고,
  계산 구조(assets/stem/*.onnx)는 앱에 들어 있음 (tools/stem/export_split.py · export_six.py 로 만듦).
- 나누는 일은 DdkStem.exe (GPU), 소리에 적용하는 것은 엔진의 StemSplit 줄.
- 원음 + (바꾼 스템 − 원래 스템) 으로 만들어서, 아무것도 안 바꾸면 원음 그대로.
Qt 를 쓰지 않음.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
import shutil
import ssl
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from . import engine_ctl, paths

# 화면 차례. 뒤의 드럼 · 피아노는 만지면 소리가 나빠지기 쉬운 것 (WEAK)
STEMS = (("vocals", "보컬", "VOC"), ("bass", "베이스", "BASS"), ("guitar", "기타", "GTR"), ("other", "나머지", "OTHER"),
         ("drums", "드럼", "DRUM"), ("piano", "피아노", "PNO"))
KEYS = tuple(k for k, _n, _c in STEMS)
NAMES = {k: n for k, n, _c in STEMS}
CHANNEL = {k: c for k, _n, c in STEMS}
SIX_ONLY = ("guitar", "piano")
WEAK = ("drums", "piano")
DELAYS = ((600, "0.6초"), (1000, "1초"), (1500, "1.5초"), (2000, "2초 (가장 깨끗하게)"))
GAIN_RANGE = (-30.0, 12.0)



@dataclass
class Model:
    url: str
    size: int
    sha256: str
    weights: str                     # 계산 구조가 같은 폴더의 가중치를 이 이름으로 부름
    graph: str


MODELS = {
    False: Model("https://huggingface.co/adefossez/HTDemucs/resolve/cbc8a9b1a87023b7fd74e7b3412e6321c0eab003/955717e8.safetensors",
                 84_025_440, "d9fa14133cfcc034a6758923bb3a8ca9f8dfd0b582134643bbf83f72c17576dd", "htdemucs.safetensors", "htdemucs_core.onnx"),
    True: Model("https://dl.fbaipublicfiles.com/demucs/hybrid_transformer/5c90dfd2-34c22ccb.th",
                54_996_327, "34c22ccb381c6f9fdbf324f04e1e2fe21aaaf293f5ded163a162697ff9a02ddd", "htdemucs_6s.th", "htdemucs_6s_core.onnx"),
    # 노래방 글자 맞추기 (core/letters.py): 음소 인식, Apache-2.0
    "letters": Model("https://huggingface.co/onnx-community/wav2vec2-lv-60-espeak-cv-ft-ONNX/resolve/c69750f5043e5e1f8a71ab95dd3b98338c280c92/onnx/model_q4f16.onnx",
                     196_911_845, "9978e7cba1bf721699b2cb673be461ccf09f6ef5dfc257f2f6ed2c4113d4e54c", "letters_q4f16.onnx", ""),
}
STEM_EXE = "DdkStem.exe"
LOAD_TIMEOUT = 90.0                  # 이만큼 지나도 준비가 안 되면 이 그래픽 카드로는 안 되는 것


# ---------------- 설정 ----------------
def default() -> dict:
    return {"on": False, "six": False, "auto": True, "delay": DELAYS[0][0],
            **{k: {"use": True, "gain": 0.0, "mute": False, "solo": False, "filters": []} for k in KEYS}}


def keys(d: dict) -> tuple[str, ...]:
    """이 설정에서 나누는 갈래."""
    return KEYS if d.get("six") else tuple(k for k in KEYS if k not in SIX_ONLY)


def clean(d) -> dict:
    """저장된 값 → 빠진 것을 채우고 범위 안으로. 필터 목록은 같은 객체를 그대로 씀 (표가 고치는 목록)."""
    out = default()
    if not isinstance(d, dict):
        return out
    out["on"], out["six"] = bool(d.get("on")), bool(d.get("six"))
    try:
        want = int(d.get("delay") or 0)
    except (TypeError, ValueError):
        want = 0
    out["delay"] = want if want in [v for v, _n in DELAYS] else DELAYS[0][0]
    out["auto"] = bool(d.get("auto", out["delay"] == DELAYS[0][0]))      # 예전 파일: 직접 고른 길이는 그대로
    for k in KEYS:
        s = d.get(k)
        if not isinstance(s, dict):
            continue
        try:
            g = float(s.get("gain") or 0.0)
        except (TypeError, ValueError):
            g = 0.0
        out[k]["gain"] = min(GAIN_RANGE[1], max(GAIN_RANGE[0], g)) if g == g else 0.0
        out[k]["use"] = bool(s.get("use", True))
        out[k]["mute"], out[k]["solo"] = bool(s.get("mute")), bool(s.get("solo"))
        if isinstance(s.get("filters"), list):
            s["filters"][:] = [f for f in s["filters"] if isinstance(f, dict)]
            out[k]["filters"] = s["filters"]
    return out


def six(setup) -> bool:
    """여섯 갈래를 쓰는지 (모델을 하나만 돌리므로 모든 장치가 같음)."""
    return any(c.stems.get("six") for c in setup.chains if c.stems)


def is_default(d) -> bool:
    return clean(d) == default()


def silent(d: dict, key: str) -> bool:
    """안 들리는 스템: 음소거했거나, 다른 것만 듣는 중. 꺼 둔(use 아님) 스템은 자기 설정이 모두 빠짐."""
    def on(k, what):
        return bool(d[k]["use"] and d[k][what])
    return on(key, "mute") or (any(on(k, "solo") for k in keys(d)) and not on(key, "solo"))


def active_filters(s: dict) -> list[dict]:
    from .chains import GAIN_TYPES
    return [f for f in s["filters"] if f.get("on", True) and not (f.get("type", "PK") in GAIN_TYPES and abs(float(f.get("gain", 0))) < 0.005)]


def changed(d: dict, key: str) -> bool:
    s = d[key]
    return silent(d, key) or s["use"] and (abs(s["gain"]) >= 0.005 or bool(active_filters(s)))


def lines(d: dict, key: int = 0, delay: int = 0) -> list[str]:
    """chains.txt 에 넣을 줄 (장치를 고른 다음, 다른 처리보다 앞). delay = 설정 대신 이만큼 늦춤 (ms, 노래방 글자 맞추기).
    key = 음정을 이만큼(반음) 옮김: 드럼은 빼 두었다가 같은 만큼 늦춰서 다시 더함 (드럼까지 옮기면 소리가 뭉개짐)."""
    from .chains import peq_lines
    d = clean(d)
    if not d["on"]:
        return []
    out = [f"StemSplit: Delay {delay or d['delay']}" + (" Auto" if d["auto"] else "")]
    ks = [k for k in keys(d) if changed(d, k)]
    if not ks and not key:
        return out
    away = ks + ["drums"] if key and "drums" not in ks else ks
    out.append("Copy: " + " ".join(f"{s}={s}" + "".join(f"+-1*{CHANNEL[k]}{s}" for k in away) for s in "LR"))
    back = [k for k in ks if not silent(d, k)]
    for k in back:
        out.append(f"Channel: {CHANNEL[k]}L {CHANNEL[k]}R")
        if d[k]["use"]:
            if abs(d[k]["gain"]) >= 0.005:
                out.append(f"Preamp: {d[k]['gain']:.2f} dB")
            for f in active_filters(d[k]):
                out += peq_lines(f)
    out.append("Channel: all")

    def add(ks):
        return ["Copy: " + " ".join(f"{s}={s}" + "".join(f"+{CHANNEL[k]}{s}" for k in ks) for s in "LR")] if ks else []
    if not key:
        return out + add(back)
    drum = CHANNEL["drums"]
    out += add([k for k in back if k != "drums"]) + ["Channel: L R", f"KeyShift: Semitones {int(key)}"]
    if "drums" not in ks or "drums" in back:
        out += [f"Channel: {drum}L {drum}R", "KeyShift: Semitones 0", "Channel: all"] + add(["drums"])
    return out + ["Channel: all"]


def without_vocals(d, db: float) -> dict:
    """노래방: 이 스템 설정에서 보컬만 db 로 (사본). 스템 분리가 꺼져 있던 장치는 다른 갈래를 안 건드리고 보컬만."""
    d = clean(copy.deepcopy(d) if d else None)
    if not d["on"]:
        d = {**default(), **{k: d[k] for k in ("six", "auto", "delay")}, "on": True}
    d["vocals"] = {"use": True, "gain": max(GAIN_RANGE[0], db), "mute": db < GAIN_RANGE[0], "solo": False,
                   "filters": d["vocals"]["filters"] if d["vocals"]["use"] else []}
    if db >= GAIN_RANGE[0]:                                   # 다른 갈래만 듣는 중이어도 남기라고 한 만큼은 들리게
        d["vocals"]["solo"] = any(d[k]["use"] and d[k]["solo"] for k in keys(d))
    return d


def response_db(s: dict, f):
    """스템 하나의 음량 + EQ (dB)."""
    import numpy as np
    from . import apo_response as ar
    from .chains import peq_lines
    ev = ar.Evaluator(f)
    ev.run("\n".join([f"Preamp: {s['gain']:.2f} dB"] + [ln for x in active_filters(s) for ln in peq_lines(x)]), Path("."))
    return np.asarray(ev.r.db["L"])


def boost_db(d) -> float:
    """스템을 키워서 전체가 커질 수 있는 최대 (자동 프리앰프용, 0 이상)."""
    import numpy as np
    from .fr import GRID
    d = clean(d)
    if not d["on"]:
        return 0.0
    return max([0.0] + [float(np.max(response_db(d[k], GRID))) for k in keys(d) if changed(d, k) and not silent(d, k)])


# ---------------- 곡별 기억 ----------------
def values(d) -> dict:
    """갈래마다의 값만 (켜짐 · 갈래 수 · 지연은 곡과 상관없음). 사본."""
    d = clean(copy.deepcopy(d) if d else None)
    return {k: d[k] for k in KEYS}


def enter_song(chain, key: str, song: dict):
    """이 곡의 값으로. 원래 값은 chain.song_base 에 남겨 둠."""
    if not chain.song:
        chain.song_base = values(chain.stems)
    chain.song = key
    chain.stems = {**clean(chain.stems), **values(song.get("stems"))}


def leave_song(chain):
    """원래 값으로."""
    if chain.song and chain.stems:
        chain.stems = {**clean(chain.stems), **values(chain.song_base)}
    chain.song, chain.song_base = "", {}


def own(chain) -> dict:
    """이 장치의 원래 스템 설정 (곡의 값이 걸려 있어도)."""
    return {**copy.deepcopy(chain.stems), **values(chain.song_base)} if chain.song and chain.stems else copy.deepcopy(chain.stems)


class SongStore:
    """기억한 곡: 설정 폴더의 stem_songs.json {곡 열쇠(lyrics.Track.key): {title, artist, stems}}."""

    def __init__(self, path: Path | None = None):
        self.path = path or Path(paths.user_dir()) / "stem_songs.json"
        self.songs: dict[str, dict] = {}
        try:
            d = json.loads(self.path.read_text("utf-8"))
            self.songs = {str(k): {"title": str(v.get("title") or ""), "artist": str(v.get("artist") or ""), "stems": values(v.get("stems"))}
                          for k, v in d.items() if isinstance(v, dict)}
        except (OSError, ValueError, AttributeError):
            pass

    def put(self, key: str, title: str, artist: str, stem: dict) -> bool:
        """달라졌으면 저장하고 True."""
        old, v = self.songs.get(key), values(stem)
        if old is not None and old["stems"] == v:
            return False
        self.songs[key] = {"title": title or (old or {}).get("title", ""), "artist": artist or (old or {}).get("artist", ""), "stems": v}
        self._write()
        return True

    def remove(self, key: str):
        if self.songs.pop(key, None) is not None:
            self._write()

    def _write(self):
        try:
            engine_ctl.atomic_write(self.path, json.dumps(self.songs, ensure_ascii=False, indent=1))
        except OSError:
            pass


class AutoDelay:
    """지연 '자동': 계산이 자꾸 늦으면 한 단계 길게. 엔진은 소리가 조용할 때만 바꾸고, 알아서 짧아지지는 않음."""

    SETTLE, SPACING, WINDOW, TIMES = 8.0, 3.0, 120.0, 2

    def __init__(self):
        self._seen: dict[str, dict] = {}

    def push(self, device: str, stat: dict, delay: int, now: float) -> int:
        """상태(Helper.stats 의 하나)를 보고 쓸 지연 (ms). delay = 지금 설정."""
        live = round(stat.get("delay") or delay)
        key = (live, bool(stat["flag"]))
        s = self._seen.get(device)
        if s is None or s["key"] != key or stat["missed"] < s["missed"]:      # 막 켜짐 · 길이가 바뀜: 처음 몇 초는 늦는 게 보통
            self._seen[device] = {"key": key, "missed": stat["missed"], "since": now, "at": []}
            return delay
        late = stat["missed"] > s["missed"] or stat["flag"] == 2
        s["missed"] = stat["missed"]
        if not late or not stat["flag"] or live != delay or now - s["since"] < self.SETTLE or (s["at"] and now - s["at"][-1] < self.SPACING):
            return delay
        s["at"] = [t for t in s["at"] if now - t < self.WINDOW] + [now]
        if len(s["at"]) < self.TIMES:
            return delay
        s["at"] = []
        return next((v for v, _n in DELAYS if v > delay), delay)


# ---------------- 모델 파일 ----------------
def model_dir() -> Path:
    return Path(paths.user_dir()) / "stem"


def model_ready(six: bool = False) -> bool:
    m = MODELS[six]
    try:
        return (model_dir() / m.weights).stat().st_size == m.size
    except OSError:
        return False


def place_graph(six: bool = False) -> Path:
    """앱에 든 계산 구조를 가중치 옆에 (앱이 바뀌면 다시)."""
    name = MODELS[six].graph
    src, dst = paths.assets_dir() / "stem" / name, model_dir() / name
    data = src.read_bytes()
    try:
        same = dst.stat().st_size == len(data) and dst.read_bytes() == data
    except OSError:
        same = False
    if not same:
        dst.parent.mkdir(parents=True, exist_ok=True)
        tmp = dst.with_name(dst.name + ".tmp")
        tmp.write_bytes(data)
        os.replace(tmp, dst)
    return dst.parent


def _open(url: str):
    from .squig import USER_AGENT, _certifi_context
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        return urllib.request.urlopen(req, timeout=30)      # noqa: S310 (https 주소)
    except urllib.error.URLError as e:
        ctx = _certifi_context() if isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError) else None
        if ctx is None:
            raise
        return urllib.request.urlopen(req, timeout=30, context=ctx)      # noqa: S310


class Download:
    """모델 가중치 받기 (따로 스레드에서 run). got 를 화면이 가끔 읽음."""

    def __init__(self, six: bool = False, opener=_open):
        self.six, self.model, self.opener = six, MODELS[six], opener
        self.size = self.model.size
        self.got = 0
        self.cancelled = False

    def run(self) -> bool:
        """True = 받음, False = 취소."""
        folder = model_dir()
        folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(folder).free < self.size * 1.2:
            raise OSError("디스크 공간이 모자라요")
        part, h = folder / (self.model.weights + ".part"), hashlib.sha256()
        try:
            with self.opener(self.model.url) as r, open(part, "wb") as f:
                while True:
                    if self.cancelled:
                        return False
                    b = r.read(1 << 18)
                    if not b:
                        break
                    f.write(b)
                    h.update(b)
                    self.got += len(b)
                    if self.got > self.size:
                        break
            if self.got != self.size or h.hexdigest() != self.model.sha256:
                raise OSError("받은 파일이 원본과 달라요. 다시 시도해 주세요")
            os.replace(part, folder / self.model.weights)
            return True
        finally:
            part.unlink(missing_ok=True)


def delete_model():
    shutil.rmtree(model_dir(), ignore_errors=True)


# ---------------- 분리 프로그램 ----------------
def stem_exe() -> Path | None:
    d = engine_ctl.engine_dir()
    return d / STEM_EXE if d and (d / STEM_EXE).is_file() else None


def gid_of(device: str) -> str:
    """장치 id → 엔진과 분리 프로그램이 쓰는 이름."""
    return "".join(c for c in device.lower() if c.isalnum() or c == "-")


class Helper:
    """DdkStem.exe 를 켜 두고 상태를 읽음. 화면 스레드에서 update() 를 가끔 부름 (기다리지 않음)."""

    RETRY = (2.0, 10.0, 30.0)              # 말없이 죽으면 다시 켜는 간격 (그 뒤엔 그만)

    def __init__(self, command=None):
        self._command = command or (lambda folder: [str(stem_exe()), "run", str(folder)])
        self._proc: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self._devices, self._six = "", False
        self._crashes, self._retry_at, self._since = 0, 0.0, 0.0
        self._reset()

    def _reset(self):
        self.state = "off"                 # off · loading · ready · slow · unsupported · error
        self.gpu = self.error = ""
        self.ms = 0.0
        self.stats: dict[str, dict] = {}   # 장치 id → {"ms", "worst", "ahead", "missed", "flag", "delay", "t"}
        self.vocal: deque = deque(maxlen=4000)   # (들리는 때 monotonic, 보컬 dB) 50 ms 마다 — 가사 자동 싱크용 (최근 200초)

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def update(self, want: bool, devices=(), six: bool = False):
        """켜 둘지와 장치들. 화면 타이머가 부름."""
        now = time.monotonic()
        if not want:
            if self._proc is not None or self.state != "off":
                self.stop()
            return
        if six != self._six:               # 다른 모델
            self.stop()
            self._six = six
        ids = ",".join(sorted(gid_of(d) for d in devices))
        if self.running():
            if ids != self._devices:
                self._devices = ids
                self._send(f"devices {ids}")
            if self.state == "loading" and now - self._since > LOAD_TIMEOUT:
                self._kill()
                self.state = "unsupported"
            return
        if self._proc is not None:         # 끝남
            self._proc = None
            if self.state in ("loading", "ready"):
                if self._crashes >= len(self.RETRY):
                    self.state, self.error = "error", self.error or "분리 프로그램이 자꾸 꺼져요"
                else:
                    self._retry_at = now + self.RETRY[self._crashes]
                    self._crashes += 1
                    self.state = "off"
        if self.state in ("slow", "unsupported", "error") or now < self._retry_at:
            return
        self._start(ids)

    def retry(self):
        """다시 시도 (오류로 멈춘 뒤)."""
        self.stop()

    def _start(self, ids: str):
        self._reset()
        self._devices = ids
        try:
            folder = place_graph(self._six)
            p = subprocess.Popen(self._command(folder) + ["--devices", ids] + (["--six"] if self._six else []), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, **engine_ctl._no_window())
        except (OSError, TypeError) as e:
            self.state, self.error = "error", str(e)
            return
        self._proc, self.state, self._since = p, "loading", time.monotonic()
        threading.Thread(target=self._read, args=(p,), daemon=True).start()

    def _read(self, p):
        for raw in p.stdout:
            w = raw.decode("utf-8", "replace").rstrip("\r\n").split("\t")
            with self._lock:
                if self._proc is p:
                    self._line(w)

    def _line(self, w: list[str]):
        try:
            if w[0] == "gpu":
                self.gpu = w[1]
            elif w[0] == "ready":
                self.state, self.ms = "ready", float(w[1])
            elif w[0] in ("slow", "unsupported"):
                self.state = w[0]
            elif w[0] == "error":
                self.error = w[1] if len(w) > 1 else ""
                if self.state == "loading":
                    self.state = "error"
            elif w[0] == "voc":                        # 장치 · 앞ms · 간격ms · dB×10 ...
                at, step = time.monotonic() + float(w[2]) / 1000, float(w[3]) / 1000
                for i, v in enumerate(w[4].split()):
                    self.vocal.append((at + i * step, int(v) / 10))
            elif w[0] == "stat":
                self.ms = float(w[2])
                self.stats[w[1]] = {"ms": float(w[2]), "worst": float(w[3]), "ahead": float(w[5]), "missed": int(w[6]),
                                    "flag": int(w[7]), "delay": float(w[8]) if len(w) > 8 else 0.0, "t": time.monotonic()}
                self._crashes = 0
        except (IndexError, ValueError):
            pass

    def live(self, device: str = "") -> list[dict]:
        """지금 분리해서 내보내는 장치들의 상태 (최근 3초). device 를 주면 그것만."""
        gid, now = gid_of(device), time.monotonic()
        return [s for k, s in list(self.stats.items()) if now - s["t"] < 3 and s["flag"] and gid in ("", k)]

    def playing(self, device: str = "") -> bool:
        return bool(self.live(device))

    def _send(self, text: str):
        try:
            self._proc.stdin.write((text + "\n").encode("utf-8"))
            self._proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def _kill(self):
        p, self._proc = self._proc, None
        if p is not None and p.poll() is None:
            p.kill()

    def stop(self):
        """표준 입력을 닫으면 스스로 끝남 (엔진에는 '그만'을 남기고). 안 끝나면 잠시 뒤 강제로."""
        with self._lock:
            p, self._proc = self._proc, None
            self._reset()
            self._devices, self._crashes, self._retry_at = "", 0, 0.0
        if p is None:
            return
        try:
            p.stdin.close()
        except OSError:
            pass

        def wait():
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()
        threading.Thread(target=wait, daemon=True).start()
