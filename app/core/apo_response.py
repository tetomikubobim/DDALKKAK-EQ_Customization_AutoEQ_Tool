"""
EqualizerAPO 문법 설정 → 좌·우 주파수 응답 (dB). 메인 창 EQ 그래프용 (엔진 없이 바로 계산).

크기 응답만: Preamp · Filter(PK·셸프·LP·HP·BP·노치·올패스) · GraphicEQ · Channel · Include · If(sampleRate).
채널을 섞거나(Copy) 파형을 바꾸는 것(Convolution · VST …)은 그리지 않고 이름만 돌려줌.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

FS = 48000
_CMD = re.compile(r"^\s*([^:]+?)\s*:\s*(.*)$")


def _command(raw: str) -> str:
    """엔진의 CommandName 과 같음: 'Filter 12' → 'Filter', 'Filter12' · 'Foo bar' 는 그대로."""
    head, _, tail = raw.strip().partition(" ")
    tail = tail.strip()
    return head if tail and tail.isdigit() else raw.strip()
_NUM = r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?"
SIDES = ("L", "R")
LAYOUTS = {1: ("C",), 2: SIDES, 4: ("L", "R", "RL", "RR"), 6: ("L", "R", "C", "LFE", "RL", "RR"),       # 장치 채널 수 → 채널 이름
           8: ("L", "R", "C", "LFE", "RL", "RR", "SL", "SR")}
MASKS = {2: "0x3", 4: "0x33", 6: "0x3F", 8: "0x63F"}                                                       # 그 이름들의 Windows 채널 마스크
_ALIAS = {"SL": "RL", "SR": "RR", "RL": "SL", "RR": "SR", "SUB": "LFE"}         # 장치에 없으면 대신 (엔진의 FindChannel 과 같음)
SKIP_NAMES = {
    "Copy": "채널 섞기", "Convolution": "컨볼루션", "MultiConvolution": "컨볼루션", "VSTPlugin": "VST",
    "LoudnessCorrection": "라우드니스 보정", "VitalDSP": "딸깍 인핸서", "Expression": "식", "NewChannel": "새 채널",
    "SubwooferRouting": "서브우퍼", "FilterCurve": "필터 곡선", "Hilbert": "힐베르트", "Velvet": "벨벳",
}
IGNORE = {"Device", "Stage", "Eval", "Caption", "Delay", "Dither", "Limiter", "Send", "ReadReg"}


_TYPES = {"PK": "PK", "PEQ": "PK", "Modal": "PK", "LP": "LP", "LPQ": "LP", "HP": "HP", "HPQ": "HP", "BP": "BP",
          "LS": "LS", "LSC": "LS", "HS": "HS", "HSC": "HS", "NO": "NO", "AP": "AP"}


def biquad_db(kind: str, fc: float, gain: float, width: float, f: np.ndarray, fs: int = FS,
              width_kind: str = "q", corner: bool = False) -> np.ndarray | None:
    """엔진(Biquad.cpp)과 같은 식. kind = PK·LP·HP·BP·LS·HS·NO·AP, width_kind = q·slope·bw."""
    shelf = kind in ("LS", "HS")
    A = 10 ** (gain / 40) if (shelf or kind == "PK") else 10 ** (gain / 20)
    if kind == "AP":
        return np.zeros_like(np.asarray(f, float))
    if shelf and corner:
        sl = width
        if width_kind == "q":
            sl = 1.0 / ((1.0 / (width * width) - 2.0) / (A + 1.0 / A) + 1.0)
        factor = 10 ** (abs(gain) / 80.0 / sl)
        fc = fc * factor if kind == "LS" else fc / factor
    w0 = 2 * np.pi * fc / fs
    cw, sw = np.cos(w0), np.sin(w0)
    if width_kind == "q":
        alpha = sw / (2 * width)
    elif width_kind == "slope":
        alpha = sw / 2 * np.sqrt((A + 1 / A) * (1 / width - 1) + 2)
    else:
        alpha = sw * np.sinh(np.log(2.0) / 2 * width * w0 / sw)
    beta = 2 * np.sqrt(A) * alpha
    if kind == "PK":
        b = [1 + alpha * A, -2 * cw, 1 - alpha * A]
        a = [1 + alpha / A, -2 * cw, 1 - alpha / A]
    elif kind == "LS":
        b = [A * ((A + 1) - (A - 1) * cw + beta), 2 * A * ((A - 1) - (A + 1) * cw), A * ((A + 1) - (A - 1) * cw - beta)]
        a = [(A + 1) + (A - 1) * cw + beta, -2 * ((A - 1) + (A + 1) * cw), (A + 1) + (A - 1) * cw - beta]
    elif kind == "HS":
        b = [A * ((A + 1) + (A - 1) * cw + beta), -2 * A * ((A - 1) + (A + 1) * cw), A * ((A + 1) + (A - 1) * cw - beta)]
        a = [(A + 1) - (A - 1) * cw + beta, 2 * ((A - 1) - (A + 1) * cw), (A + 1) - (A - 1) * cw - beta]
    elif kind == "LP":
        b = [(1 - cw) / 2, 1 - cw, (1 - cw) / 2]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "HP":
        b = [(1 + cw) / 2, -(1 + cw), (1 + cw) / 2]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "BP":
        b = [alpha, 0, -alpha]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    elif kind == "NO":
        b = [1, -2 * cw, 1]
        a = [1 + alpha, -2 * cw, 1 - alpha]
    else:
        return None
    z = np.exp(-1j * 2 * np.pi * np.asarray(f, float) / fs)
    h = (b[0] + b[1] * z + b[2] * z * z) / (a[0] + a[1] * z + a[2] * z * z)
    return 20 * np.log10(np.abs(h) + 1e-30)


def _param(p: str, name: str) -> float | None:
    m = re.search(rf"\b{name}\s+({_NUM})", p)
    return float(m.group(1)) if m else None


def filter_db(params: str, f: np.ndarray, fs: int = FS) -> tuple[np.ndarray | None, str]:
    """'ON PK Fc 1000 Hz Gain -3 dB Q 1.41' → (응답, 못 그리면 이유). 엔진의 ParseFilterLine 과 같은 규칙."""
    zero = np.zeros_like(np.asarray(f, float))
    words = params.split()
    if not words or words[0] == "OFF":
        return zero, ""
    if words[0] != "ON" or len(words) < 2:
        return None, "필터"
    tw = re.match(r"[A-Za-z]*", words[1]).group(0)
    rest = params[params.find(words[1]) + len(tw):]
    if tw == "None":
        return zero, ""
    if tw == "IIR":
        return None, "IIR 필터"
    kind = _TYPES.get(tw)
    if kind is None:
        return None, f"필터 {tw}"
    shelf = kind in ("LS", "HS")
    fc = _param(rest, "Fc")
    if fc is None or fc <= 0:
        return None, f"필터 {tw}"
    gain = _param(rest, "Gain")
    if gain is None:
        if kind == "PK" or shelf:
            return None, f"필터 {tw}"
        gain = 0.0
    elif not (kind == "PK" or shelf or kind == "BP"):
        gain = 0.0
    width, wk = 0.0, "q"
    q = _param(rest, "Q")
    if q is not None:
        width, wk = q, "q"
    i = rest.find("BW")
    if i >= 0 and not shelf:
        bw = _param(rest[i:], "Oct")
        if bw is not None:
            width, wk = bw, "bw"
    m = re.match(rf"\s*({_NUM})\s*dB", rest)
    if m and shelf:
        width, wk = float(m.group(1)), "slope"
    corner = False
    if width == 0:
        if kind == "PK":
            return None, f"필터 {tw}"
        if kind in ("LP", "HP", "BP"):
            width, wk = 0.70710678118654752, "q"
        elif shelf:
            width, wk = 0.9, "slope"
        elif kind == "NO":
            width, wk = 30.0, "q"
        else:
            width, wk = 0.7071, "q"
    elif shelf:
        if wk == "slope":
            width /= 12.0
        corner = not tw.endswith("C")
    if width <= 0:
        return None, f"필터 {tw}"
    return biquad_db(kind, fc, gain, width, f, fs, wk, corner), ""


def graphic_eq_db(params: str, f: np.ndarray) -> np.ndarray | None:
    pts = []
    for part in params.split(";"):
        nums = re.findall(_NUM, part)
        if len(nums) >= 2:
            pts.append((float(nums[0]), float(nums[1])))
    pts = sorted(p for p in pts if p[0] > 0)
    if not pts:
        return None
    xs = np.log([p[0] for p in pts])
    return np.interp(np.log(np.asarray(f, float)), xs, [p[1] for p in pts])


@dataclass
class Response:
    db: dict = field(default_factory=dict)        # "L"/"R" → 배열 (프리앰프 포함)
    preamp: dict = field(default_factory=dict)    # "L"/"R" → 합친 프리앰프 dB
    skipped: list = field(default_factory=list)   # 그리지 못한 것 (중복 없이, 순서대로)

    @staticmethod
    def flat(f: np.ndarray, names=SIDES) -> "Response":
        return Response({s: np.zeros(len(f)) for s in names}, {s: 0.0 for s in names}, [])

    def skip(self, what: str):
        if what and what not in self.skipped:
            self.skipped.append(what)


def _sides(params: str, names=SIDES) -> set:
    out = set()
    for c in params.replace(",", " ").split():
        c = c.upper()
        if c == "ALL":
            return set(names)
        if c.isdigit():
            c = names[int(c) - 1] if 1 <= int(c) <= len(names) else ""
        elif c not in names:
            c = _ALIAS.get(c, "")
        if c in names:
            out.add(c)
    return out


class Evaluator:
    def __init__(self, f: np.ndarray, fs: int = FS, names=SIDES):
        self.names = tuple(names)
        self.f = np.asarray(f, float)
        self.fs = fs
        self.r = Response.flat(self.f, self.names)
        self.sel = set(self.names)

    def add(self, sides: set, db=None, preamp: float = 0.0):
        for s in sides:
            if db is not None:
                self.r.db[s] = self.r.db[s] + db
            if preamp:
                self.r.db[s] = self.r.db[s] + preamp
                self.r.preamp[s] += preamp

    def run(self, text: str, base: Path | None = None, depth: int = 0):
        """text 를 지금 채널 선택에서 이어서 계산."""
        stack: list[tuple[bool, bool]] = []          # (지금 켜짐, 이미 한 갈래 탔음)
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith("#"):
                continue
            m = _CMD.match(line)
            if not m:
                continue
            cmd, p = _command(m.group(1)), m.group(2).strip()
            if cmd == "If":
                on = self._cond(p)
                stack.append((on, on))
                continue
            if cmd == "ElseIf" and stack:
                _cur, taken = stack[-1]
                on = (not taken) and self._cond(p)
                stack[-1] = (on, taken or on)
                continue
            if cmd == "Else" and stack:
                _cur, taken = stack[-1]
                stack[-1] = (not taken, True)
                continue
            if cmd == "EndIf" and stack:
                stack.pop()
                continue
            if stack and not all(on for on, _ in stack):
                continue
            if cmd == "Channel":
                self.sel = _sides(p, self.names)
            elif cmd == "Preamp":
                m2 = re.match(rf"({_NUM})", p)
                if m2:
                    self.add(self.sel, preamp=float(m2.group(1)))
            elif cmd == "Filter":
                db, why = filter_db(p, self.f, self.fs)
                if db is None:
                    self.r.skip(why)
                else:
                    self.add(self.sel, db)
            elif cmd == "GraphicEQ":
                db = graphic_eq_db(p, self.f)
                if db is not None:
                    self.add(self.sel, db)
            elif cmd == "Include":
                if depth > 8:
                    continue
                path = Path(p.strip().strip('"'))
                if not path.is_absolute() and base is not None:
                    path = base / path
                try:
                    from .engine_ctl import _decode
                    sub = _decode(path.read_bytes())
                except OSError:
                    self.r.skip(f"없는 파일 {path.name}")
                    continue
                self.run(sub, path.parent, depth + 1)       # 엔진처럼: 채널 선택은 Include 뒤에도 이어짐
            elif cmd in SKIP_NAMES:
                self.r.skip(SKIP_NAMES[cmd])
            # IGNORE 와 그 밖의 'Xxx:' 줄 (설명 글 등) 은 지나감

    def _cond(self, expr: str) -> bool:
        m = re.fullmatch(r"\s*sampleRate\s*==\s*(\d+)\s*", expr)
        if m:
            return int(m.group(1)) == self.fs
        return True                                         # 모르는 조건은 첫 갈래로


def evaluate(text: str, f: np.ndarray, base: Path | None = None, fs: int = FS) -> Response:
    ev = Evaluator(f, fs)
    ev.run(text, base)
    return ev.r


# ---------- 엔진으로 잰 응답 (VST · 컨볼루션 · 채널 섞기까지) ----------
def read_ir_file(path) -> tuple[int, np.ndarray]:
    """DdkCheck --ir 파일 → (샘플레이트, ir[입력, 출력, n])."""
    raw = Path(path).read_bytes()
    if raw[:6] != b"DDKIR1":
        raise ValueError("IR 파일 형식이 아니에요")
    n, ch, ins, fs = np.frombuffer(raw[6:22], "<i4")
    data = np.frombuffer(raw[22:], "<f4", count=int(ins) * int(n) * int(ch))
    return int(fs), data.reshape(int(ins), int(n), int(ch)).transpose(0, 2, 1)


def ir_to_db(ir: np.ndarray, fs: int, f: np.ndarray, frac: float = 48.0) -> np.ndarray:
    """임펄스 응답 → f 에서의 크기 (dB). 1/frac 옥타브로 파워 평균 (빗살 같은 잔결은 조금 눌러서)."""
    n = len(ir)
    spec = np.abs(np.fft.rfft(ir.astype(float))) ** 2
    fb = np.arange(len(spec)) * fs / n
    cs = np.concatenate([[0.0], np.cumsum(spec)])
    f = np.asarray(f, float)
    lo = np.searchsorted(fb, f * 2 ** (-0.5 / frac))
    hi = np.maximum(np.searchsorted(fb, f * 2 ** (0.5 / frac)), lo + 1)
    hi = np.minimum(hi, len(spec))
    lo = np.minimum(lo, hi - 1)
    p = (cs[hi] - cs[lo]) / (hi - lo)
    return 10 * np.log10(p + 1e-24)


def engine_ir(config: Path, guid: str, channels: int = 2, fs: int = FS, exe=None, timeout: float = 60.0,
              volume: float | None = None) -> tuple[tuple[int, np.ndarray] | None, str]:
    """DdkCheck 로 config.txt 를 실제 엔진에 돌린 임펄스 응답. ((샘플레이트, ir[입력, 출력, n]) | None, 오류)."""
    import os
    import subprocess
    import tempfile
    from . import engine_ctl
    if volume is None:
        from .volume import device_volume_db
        volume = device_volume_db(guid or "")               # 라우드니스 보정은 지금 볼륨 기준으로 그림
    exe = exe or engine_ctl.check_exe()
    if exe is None:
        return None, "엔진 검사 도구(DdkCheck)가 없어요"
    fd, out = tempfile.mkstemp(suffix=".ddkir")
    os.close(fd)
    try:
        r = subprocess.run([str(exe), str(config), "--guid", guid or "{00000000-0000-0000-0000-000000000000}",
                            "--rate", str(fs), "--channels", str(max(2, channels)), "--ir", out, "--ir-len", "65536",
                            *(["--mask", MASKS[channels]] if channels in MASKS else []),
                            *(["--volume", f"{volume:.2f}"] if volume is not None else [])],
                           capture_output=True, timeout=timeout, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if not Path(out).stat().st_size:
            err = [ln.split("\t", 2)[-1] for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.startswith("error")]
            return None, (err[0] if err else f"엔진 검사가 끝나지 않았어요 (코드 {r.returncode})")
        return read_ir_file(out), ""
    except subprocess.TimeoutExpired:
        return None, "엔진 검사가 너무 오래 걸려요"
    except (OSError, ValueError) as e:
        return None, str(e)
    finally:
        try:
            os.unlink(out)
        except OSError:
            pass


def engine_response(config: Path, f: np.ndarray, guid: str, channels: int = 2, fs: int = FS,
                    exe=None, timeout: float = 60.0, volume: float | None = None) -> tuple[dict | None, str]:
    """실제 엔진으로 잰 응답. ({"L":…, "R":…, "LR":…, "RL":…} | None, 오류).
    L/R = 같은 쪽 (왼→왼 · 오→오), LR = 왼쪽 입력이 오른쪽 출력으로, RL = 그 반대 (XTC · 크로스피드 같은 것)."""
    got, err = engine_ir(config, guid, channels, fs, exe, timeout, volume)
    if got is None:
        return None, err
    rate, ir = got
    out_db = {s: ir_to_db(ir[i, i], rate, f) for i, s in enumerate(SIDES[:ir.shape[0]])}
    if ir.shape[0] >= 2 and ir.shape[1] >= 2:
        out_db["LR"] = ir_to_db(ir[0, 1], rate, f)
        out_db["RL"] = ir_to_db(ir[1, 0], rate, f)
    return out_db, ""


def engine_gain(text: str, folder: Path, f: np.ndarray, guid: str, channels: int = 2, fs: int = FS, exe=None,
                timeout: float = 60.0) -> dict | None:
    """실제 엔진으로 잰, 출력 채널마다 소리가 커질 수 있는 정도 {채널: dB} (못 재면 None). text 는 folder 에 써 놓고 잼.
    좌우 입력은 한쪽만 · L=R(모노) · L=-R(역상) 중 가장 큰 것 — spatial.SpatialModel.gain_curve_db 와 같은 기준.
    5.1 · 7.1 이면 나머지 채널로 들어온 소리도 두 개씩 재서 더함 (서로 다른 소리로 보고 파워로)."""
    from concurrent.futures import ThreadPoolExecutor
    names = LAYOUTS.get(channels, SIDES)
    pairs = [names[i:i + 2] for i in range(0, len(names), 2)]

    def one(k: int):
        # DdkCheck 는 앞의 두 채널에만 임펄스를 넣음 → 다른 채널은 그 둘을 옮겨서
        move = "" if k == 0 else "Device: all\nChannel: all\nCopy: {}=L {}=R L=0*L R=0*R\n".format(*pairs[k])
        cfg = Path(folder) / f"gain{k}.txt"
        cfg.write_text(move + text, "utf-8")
        got, _err = engine_ir(cfg, guid, channels, fs, exe, timeout)
        if got is None or got[1].shape[0] < 2:
            return None
        rate, (a, b) = got
        return [np.maximum.reduce([ir_to_db(h, rate, f) for h in (a[i], b[i], a[i] + b[i], a[i] - b[i])]) for i in range(a.shape[0])]
    with ThreadPoolExecutor(len(pairs)) as ex:
        got = list(ex.map(one, range(len(pairs))))
    if any(g is None for g in got):
        return None
    return {name: 10 * np.log10(sum(10 ** (g[i] / 10) for g in got)) for i, name in enumerate(names)}
