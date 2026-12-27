"""
장치별 처리 체인 (EqualizerAPO 의 Configuration Editor 처럼): 블록을 추가해서 사용자가 알아서 꾸밈.

- 체인 = (장치, 블록 목록). '모든 장치' 체인이 먼저 걸리고, 장치 체인은 그 장치에서만 뒤에 더해짐 (APO 의 Device: 와 같음)
- 저장: 엔진 설정 폴더의 chains.json (앱 몫), 엔진이 읽는 건 chains.txt (config.txt 가 Include)
- 그룹: 블록을 묶는 블록. 그룹을 끄면 안의 블록이 한꺼번에 빠짐 (DAC 하나에 스피커 · 헤드폰을 번갈아 쓸 때).
  그룹 안은 '모든 채널'에서 시작하고, 그룹이 끝나면 다시 '모든 채널'로 돌아감. 그룹 안에 그룹은 없음.
- 블록 종류: 그룹 · Auto EQ(프로필) · PEQ · 기본 조정 · 그래픽 EQ · 크로스피드 · 리버브 · 프리셋 · VST ·
  컨볼루션 · 방 보정 · 라우드니스 보정 · 직접 쓰기. 블록·그룹마다 '적용 채널'(params["ch"], 비면 전체).
  예전 블록은 읽을 때 옮김: 필터 → PEQ(1개), 프리앰프 → 기본 조정, 채널 고르기 → 뒤 블록들의 적용 채널.
  (XTC · 3D 업믹스는 VST 플러그인으로 — 예전 설정의 그 블록은 읽을 때 빠짐)
- 방 보정은 장치 샘플레이트마다 FIR(WAV) 을 만들어 chains\\<블록 id>\\ 에 둠 (값이 같으면 다시 안 만듦)
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import ClassVar

from . import engine_ctl, paths, setup_backup, shortcut, stems, tube, vital

CHAINS_JSON = "chains.json"
CHAINS_FILE = "chains.txt"
CHAINS_DIR = "chains"
PROFILES_DIR = "profiles"            # 이름으로 고른 프로필의 APO txt
CONV_DIR = "convolution"
RATES = (44100, 48000, 88200, 96000)
DITHER_BITS = (0, 16, 24)

LIVE = ""                            # 프로필 블록: 이름으로 고른 개인화 프로필이 아니라 블록 자신의 Auto EQ
# Auto EQ 블록은 자기 측정 · 타겟 · 필터를 params["ae"] 에 들고 있음 (블록마다 따로, 개인화 창과 상관없음):
#   {"name": 기기 이름, "text": APO txt, "state": 프로필 dict, "graph": {"meas", "target", "label"}}  · 빈 dict = 아직 측정 안 고름
# "ae" 가 아예 없으면 예전 버전 블록 → 그때 만든 profile.txt 를 그대로 씀

KINDS = (  # (종류, 메뉴 이름, 설명) — '+ 추가' 메뉴 차례
    ("group", "그룹", "블록을 묶어 한 번에 켜고 끄기"),
    ("profile", "Auto EQ", "측정값과 타겟으로 헤드폰·이어폰 보정"),
    ("peq", "PEQ", "필터를 하나씩 (피크 · 셸프 · 로우컷 · 하이컷 …)"),
    ("basic", "기본 조정", "프리앰프 · 지연 · 채널 섞기 · 밸런스"),
    ("geq", "그래픽 EQ", "주파수별 dB"),
    ("level", "자동 노멀라이즈", "곡마다 다른 크기를 비슷하게"),
    ("vital", "딸깍 인핸서", "저음 · 선명함 · 넓이를 노브로"),
    ("deepbass", "딥 베이스", "맨 밑의 저음 채우기"),
    ("virtualbass", "가상 저음", "작은 스피커에서도 저음이 있는 것처럼"),
    ("tube", "딸깍 진공관", "진공관을 지난 듯 따뜻하게"),
    ("deesser", "디에서", "'ㅅ' 소리가 쏠 때만 줄이기"),
    ("crossfeed", "HRTF 크로스피드 (5128 기반)", "앞 스피커로 듣는 것처럼"),
    ("reverb", "리버브", "작은 방 울림 (크로스피드 뒤에)"),
    ("loudness", "라우드니스 보정", "작게 들어도 저음이 안 죽게 (Windows 볼륨에 따라)"),
    ("preset", "프리셋 가져오기", "EqualizerAPO txt · CamillaDSP yml"),
    ("vst", "VST 플러그인", "VST3 · VST2"),
    ("convolution", "컨볼루션", "IR · BRIR WAV"),
    ("room", "방 보정 (유사 디락)", "측정 마이크로 잰 방 응답을 보정"),
    ("text", "직접 쓰기", "EqualizerAPO 문법 그대로"),
)
OLD_KINDS = {"filter": "필터", "preamp": "프리앰프", "channel": "채널 고르기"}   # 읽을 때만 (옮김)
KIND_NAMES = {k: n for k, n, _ in KINDS}
DSP_KINDS = ("level", "vital", "deepbass", "virtualbass", "tube", "deesser", "crossfeed", "reverb", "loudness")      # 'DSP' 탭에서 켜고 끄는 것 — 체인 맨 끝에 이 차례로 (블록 목록엔 안 보임).
# level 은 자리만 여기고 실제로는 스템보다도 앞 (엔진이 들어온 소리에 바로, _front_lines)

# PEQ 필터 종류 (저장 값, 이름). HP/LP 는 기울기(slope)로 2차 섹션을 겹침.
PEQ_TYPES = (("PK", "피크"), ("LSC", "로우 셸프"), ("HSC", "하이 셸프"), ("HP", "로우컷"), ("LP", "하이컷"),
             ("BP", "밴드패스"), ("NO", "노치"), ("AP", "올패스"), ("AP1", "올패스 (1차)"))
PEQ_TYPE_NAMES = dict(PEQ_TYPES)
SLOPES = (("12", "12 dB"), ("24", "24 dB"), ("36", "36 dB"), ("48", "48 dB"), ("LR24", "LR 24"), ("LR48", "LR 48"))  # dB/oct
GAIN_TYPES = ("PK", "LSC", "HSC")
Q_TYPES = ("PK", "LSC", "HSC", "BP", "NO", "AP")
BASIC_TYPES = (("preamp", "프리앰프"), ("delay", "지연"), ("copy", "채널 섞기"), ("balance", "좌우 밸런스"))
BASIC_NAMES = dict(BASIC_TYPES)
CHANNELS = ("L", "R", "C", "SUB", "RL", "RR", "SL", "SR")       # 적용 채널 체크 (장치에 있는 것만 보여 줌)


def new_filter(**kw) -> dict:
    f = {"on": True, "type": "PK", "fc": 1000.0, "gain": 0.0, "q": 1.0, "slope": "24", "ch": ""}
    f.update(kw)
    return f


def new_item(t: str, **kw) -> dict:
    d = {"preamp": {"db": -3.0}, "delay": {"ms": 0.0, "ch": ""}, "copy": {"expr": "L=L R=R"},
         "balance": {"db": 0.0}}.get(t, {})
    return {"type": t, "on": True, **d, **kw}


def butterworth_qs(order: int) -> list[float]:
    """짝수 차수 버터워스 → 2차 섹션 Q 들."""
    import math
    return [1 / (2 * math.cos((2 * k - 1) * math.pi / (2 * order))) for k in range(1, order // 2 + 1)]


def cut_qs(slope: str, q: float = 0.7071) -> list[float]:
    """로우컷·하이컷 기울기 → 겹칠 2차 섹션 Q. 12 dB/oct 는 사용자 Q, LR 은 버터워스를 두 번."""
    s = str(slope or "12")
    if s.startswith("LR"):                       # 링크위츠-라일리 2k 차 = 버터워스 k 차를 두 번
        bw = max(2, int(s[2:]) // 12)
        return butterworth_qs(bw + bw % 2) * 2
    n = max(2, int(s) // 6) if s.isdigit() else 2
    n += n % 2
    return [float(q)] if n == 2 else butterworth_qs(n)


def peq_lines(f: dict) -> list[str]:
    """PEQ 필터 하나 → Filter 줄 (꺼진 건 없음)."""
    if not f.get("on", True):
        return []
    t = str(f.get("type", "PK")).upper()
    fc, g, q = float(f.get("fc", 1000)), float(f.get("gain", 0)), float(f.get("q", 1))
    if t in GAIN_TYPES:
        return [f"Filter: ON {t} Fc {fc:.10g} Hz Gain {g:.10g} dB Q {q:.10g}"]
    if t in ("BP", "NO", "AP"):
        return [f"Filter: ON {t} Fc {fc:.10g} Hz Q {q:.10g}"]
    if t == "AP1":
        return [f"Filter: ON AP Fc {fc:.10g} Hz Order 1"]
    if t in ("HP", "LP"):
        return [f"Filter: ON {t}Q Fc {fc:.10g} Hz Q {qq:.10g}" for qq in cut_qs(f.get("slope", "12"), q)]
    return []


def filter_label(f: dict) -> str:
    t = str(f.get("type", "PK"))
    s = f"{PEQ_TYPE_NAMES.get(t, t)} {float(f.get('fc', 1000)):g} Hz"
    if t in GAIN_TYPES:
        s += f" {float(f.get('gain', 0)):+.1f} dB"
    if t in ("HP", "LP"):
        s += " " + dict(SLOPES).get(str(f.get("slope", "12")), "") + "/oct"
    return s


def default_params(kind: str) -> dict:
    d = {
        "profile": {"profile": LIVE},
        "peq": {"filters": []},
        "basic": {"items": [new_item("preamp")]},
        "geq": {"points": [[31.0, 0.0], [62.0, 0.0], [125.0, 0.0], [250.0, 0.0], [500.0, 0.0], [1000.0, 0.0],
                           [2000.0, 0.0], [4000.0, 0.0], [8000.0, 0.0], [16000.0, 0.0]]},
        "vital": dict(vital.DEFAULTS),
        "level": {"target": -14.0},
        "deepbass": {"hz": 20, "amount": 50},
        "virtualbass": {"fc": 80, "harm": 50, "orig": 100},
        "tube": dict(tube.DEFAULTS),
        "deesser": {"amount": 50, "freq": 7000},
        "crossfeed": {},
        "reverb": {"amount": 50},
        "loudness": {"ref_db": 0.0, "phon": 75.0, "amount": 100},
        "preamp": {"db": -3.0},
        "filter": {"type": "PK", "fc": 1000.0, "gain": 0.0, "q": 1.0},
        "preset": {"name": ""},
        "vst": {"name": "", "path": "", "kind": "", "chunk": "", "layout": 0, "source": ""},
        "convolution": {"file": "", "source": ""},
        "channel": {"channels": "L R"},
        "room": {"correction": "single", "phase": True, "max_boost_db": 6.0, "bass_db": 3.0, "tilt_db": -0.6},
        "text": {"text": ""},
        "group": {"name": "그룹", "source": ""},
    }.get(kind, {})
    return {**d, "ch": ""} if kind in KIND_NAMES or kind in OLD_KINDS else d


@dataclass
class Block:
    kind: str
    params: dict = field(default_factory=dict)
    enabled: bool = True
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    children: list["Block"] = field(default_factory=list)   # 그룹만

    @staticmethod
    def new(block_kind: str, **params) -> "Block":
        p = default_params(block_kind)
        p.update(params)
        return Block(block_kind, p)

    def label(self) -> str:
        """줄 이름: 직접 지은 이름(title)이 있으면 그것, 없으면 내용에서 자동."""
        p = self.params
        k = self.kind
        if p.get("title"):
            return " ".join(str(p["title"]).split())
        if k == "profile":
            if p.get("profile"):
                return f"개인화 · {p['profile']}"
            return "Auto EQ · " + ("이전 보정" if "ae" not in p else (p["ae"] or {}).get("name") or "측정을 고르세요")
        if k == "peq":
            fs = p.get("filters") or []
            return f"PEQ · 필터 {sum(1 for f in fs if f.get('on', True))}" + (f"/{len(fs)}" if any(not f.get("on", True) for f in fs) else "")
        if k == "basic":
            items = [i for i in (p.get("items") or []) if i.get("on", True)]
            if len(items) == 1 and items[0]["type"] == "preamp":
                return f"기본 조정 · 프리앰프 {float(items[0].get('db', 0)):+.1f} dB"
            return "기본 조정 · " + (" · ".join(dict.fromkeys(BASIC_NAMES.get(i["type"], i["type"]) for i in items)) or "(비어 있음)")
        if k == "geq":
            return f"그래픽 EQ · {len(p.get('points') or [])}점"
        if k == "vital":
            return f"딸깍 인핸서 · {float(p.get('process', 0)):.0f}%"
        if k == "level":
            return "자동 노멀라이즈"
        if k == "deepbass":
            return f"딥 베이스 · {int(p.get('hz', 20))} Hz {int(p.get('amount', 50))}%"
        if k == "virtualbass":
            return f"가상 저음 · {_virtual_int(p, 'fc', 40, 200)} Hz {_virtual_int(p, 'harm')}%"
        if k == "tube":
            return f"딸깍 진공관 · 따뜻함 {tube.value(p, 'warm')} · 또렷함 {tube.value(p, 'clear')}"
        if k == "deesser":
            return f"디에서 · {int(p.get('amount', 50))}%"
        if k == "crossfeed":
            return "HRTF 크로스피드"
        if k == "reverb":
            return f"리버브 · {int(p.get('amount', 50))}%"
        if k == "loudness":
            return f"라우드니스 보정 · {int(p.get('amount', 100))}%"
        if k == "preamp":
            return f"프리앰프 {float(p.get('db', 0)):+.1f} dB"
        if k == "filter":
            t = p.get("type", "PK")
            g = "" if t in ("LPQ", "HPQ", "NO") else f" {float(p.get('gain', 0)):+.1f} dB"
            return f"필터 {t} {float(p.get('fc', 1000)):g} Hz{g} Q {float(p.get('q', 1)):g}"
        if k == "preset":
            return "프리셋 · " + (p.get("name") or "(고르세요)")
        if k == "vst":
            lay = engine_ctl.LAYOUTS[int(p.get("layout", 0))][0] if 0 < int(p.get("layout", 0)) < len(engine_ctl.LAYOUTS) else ""
            return "VST · " + (p.get("name") or "(고르세요)") + (f" · {lay}" if lay else "")
        if k == "convolution":
            return "컨볼루션 · " + (Path(p.get("file", "")).name or "(파일을 고르세요)")
        if k == "channel":
            return f"채널 · {p.get('channels', 'all')}"
        if k == "room":
            return "방 보정 · " + {"single": "유사 디락", "art": "유사 디락 ART"}.get(p.get("correction"), "끔")
        if k == "group":
            if p.get("source"):                       # 가져온 프리셋: 한 블록처럼
                return f"프리셋 · {p.get('name') or p['source']}"
            n = len(self.children)
            return f"{p.get('name') or '그룹'}  ({n}개)"
        if k == "text":
            first = next((ln for ln in str(p.get("text", "")).splitlines() if ln.strip()), "")
            return "직접 쓰기 · " + (first[:40] or "(비어 있음)")
        return k


def autoeq_text(b: Block) -> str | None:
    """Auto EQ 블록이 들고 있는 APO txt. 예전 블록(profile.txt 를 쓰는 것) · 이름으로 고른 개인화 프로필이면 None."""
    if b.kind != "profile" or b.params.get("profile") or "ae" not in b.params:
        return None
    return str((b.params["ae"] or {}).get("text") or "")


def walk(blocks: list[Block], on: bool = True, depth: int = 0):
    """블록을 차례로 (그룹은 그룹 다음에 안의 블록). (블록, 깊이, 실제로 켜졌는지 — 그룹이 꺼지면 안도 꺼짐)."""
    for b in blocks:
        eff = on and b.enabled
        yield b, depth, eff
        if b.kind == "group":
            yield from walk(b.children, eff, depth + 1)


def leaves(blocks: list[Block], enabled_only: bool = False) -> list[Block]:
    """그룹을 풀어 안의 블록까지 (그룹 자체는 빼고). enabled_only 면 실제로 켜진 것만."""
    return [b for b, _d, eff in walk(blocks) if b.kind != "group" and (eff or not enabled_only)]


def _known(d: dict) -> bool:
    return bool(d.get("kind")) and (d["kind"] in KIND_NAMES or d["kind"] in OLD_KINDS)   # 없어진 종류 (XTC · 3D 업믹스) 는 빠짐


def _params_from(kind: str, raw: dict) -> dict:
    """저장된 값 → 지금 쓰는 값 (예전 눈금은 옮기고, 없는 값은 처음 값으로)."""
    if kind == "vital":
        raw = vital.upgrade(raw)
    if kind == "deesser":                                      # 없앤 '보컬에만' (이제 늘 소리 전체에)
        raw = {k: v for k, v in raw.items() if k != "vocal"}
    if kind in ("deepbass", "virtualbass", "tube"):            # 나누기 · 바꾸기 전의 값은 버림
        raw = {k: v for k, v in raw.items() if k in default_params(kind) or k == "title"}
    return {**default_params(kind), **raw}


def _split_deepbass(c: "Chain"):
    """예전 딥 베이스의 '작은 스피커'(type 1) → 가상 저음 블록. 모드마다 종류가 다를 수 있어서 모드의 켜짐 · 값도 나눔."""
    b = next((b for b in c.blocks if b.kind == "deepbass"), None)
    if b is None:
        return
    small = lambda p: int((p or {}).get("type") or 0) == 1      # noqa: E731
    now = small(b.params)
    if not now and not any(small(m.knobs.get(b.id)) for m in c.modes):
        return
    v = Block("virtualbass", dict(b.params), b.enabled and now, b.id + "v")
    b.enabled = b.enabled and not now
    for m in c.modes:
        k = m.knobs.get(b.id) or b.params
        on = m.on.get(b.id, False)
        m.on[b.id], m.on[v.id] = on and not small(k), on and small(k)
        m.knobs[b.id], m.knobs[v.id] = dict(k), dict(k)
    c.blocks.insert(c.blocks.index(b) + 1, v)
    if now and not any(m.on[b.id] for m in c.modes):            # 헤드폰 쪽은 아무 데서도 안 씀
        c.blocks.remove(b)


def _block_from(d: dict) -> Block:
    raw = d.get("params") or {}
    return Block(d["kind"], dict(raw) if d["kind"] == "deepbass" else _params_from(d["kind"], raw), bool(d.get("enabled", True)),
                 str(d.get("id") or uuid.uuid4().hex[:8]),
                 [_block_from(x) for x in (d.get("children") or []) if _known(x)])          # 그룹 안 그룹도 됨


def _mode_from(d: dict) -> "Mode":
    on, knobs = d.get("on"), d.get("knobs")
    return Mode(str(d.get("name") or "모드"), {str(k): bool(v) for k, v in on.items()} if isinstance(on, dict) else {},
                 bool(d.get("stems")), [str(x) for x in d.get("apps") or [] if x] if isinstance(d.get("apps"), list) else [],
                 str(d.get("id") or uuid.uuid4().hex[:8]), shortcut.clean(d.get("key")),
                 {str(k): dict(v) for k, v in knobs.items() if isinstance(v, dict)} if isinstance(knobs, dict) else {})


def _ch_text(ch: str) -> str:
    ch = " ".join(str(ch or "").split())
    return "" if ch.lower() in ("", "all") else ch


def migrate_blocks(blocks: list[Block]) -> list[Block]:
    """예전 블록 → 새 블록 (소리는 그대로): 필터 → PEQ 1개, 프리앰프 → 기본 조정, 채널 고르기 → 뒤 블록들의 적용 채널.
    채널 고르기는 같은 단계의 다음 채널 고르기까지 (그룹은 원래 '모든 채널'에서 시작하니 안 건드림)."""
    out, cur = [], ""
    for b in blocks:
        if b.kind == "channel":
            if b.enabled:
                cur = _ch_text(b.params.get("channels", "all"))
            continue
        if b.kind == "group":                      # 예전엔 그룹 앞뒤로 'Channel: all' → 그룹 뒤는 다시 모든 채널
            b.children = migrate_blocks(b.children)
            out.append(b)
            cur = ""
            continue
        if b.kind == "filter":
            p = b.params
            t = str(p.get("type", "PK")).upper()
            t = {"LPQ": "LP", "HPQ": "HP"}.get(t, t)
            b = Block("peq", {"filters": [new_filter(type=t, fc=float(p.get("fc", 1000)), gain=float(p.get("gain", 0)),
                                                       q=float(p.get("q", 1)), slope="12")], "ch": p.get("ch", "")},
                      b.enabled, b.id)
        elif b.kind == "preamp":
            b = Block("basic", {"items": [new_item("preamp", db=float(b.params.get("db", 0)))], "ch": b.params.get("ch", "")},
                      b.enabled, b.id)
        if cur and not _ch_text(b.params.get("ch", "")):
            b.params["ch"] = cur
        out.append(b)
    return out





@dataclass
class Mode:
    """모드: 이 장치에서 무엇을 켜고 끌지 + DSP 값을 적어 둔 것. 블록(EQ · VST …) · 스템EQ 의 값은 모든 모드가 같이 씀."""
    name: str
    on: dict = field(default_factory=dict)         # {블록 id: 켜짐} — 그룹 안 블록 · DSP 블록까지. 딸깍 인핸서는 항목마다도 ("id/bass_on")
    stems: bool = False                            # 스템EQ 켜짐
    apps: list = field(default_factory=list)       # 이 프로그램(exe 이름)이 켜지면 저절로 이 모드로 (core/auto_mode.py)
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    key: str = ""                                  # 직접 정한 단축키 (core/shortcut.py, "" = 없음)
    knobs: dict = field(default_factory=dict)      # {DSP 블록 id: {값 이름: 값}} — 'DSP' 탭의 것만


@dataclass
class Chain:
    device: str = ""                   # "" = 모든 장치, 아니면 "{guid}"
    name: str = "모든 장치"
    enabled: bool = True
    blocks: list[Block] = field(default_factory=list)
    stems: dict = field(default_factory=dict)      # 스템별 EQ ('스템EQ' 탭, 빈 dict = 안 씀) — 늘 블록보다 앞
    modes: list[Mode] = field(default_factory=list)      # '모드' 탭 (없으면 아무 영향 없음)
    mode: str = ""                                # 지금 켜진 모드 (id, "" = 없음) — 켜고 끈 것은 save_mode 를 불러야 적힘
    song: str = ""                                # 곡별 스템EQ: 지금 stems 에 걸린 곡 ("" = 원래 값)
    song_base: dict = field(default_factory=dict) # 그동안 남겨 둔 원래 값 (stems.values)
    away: Mode | None = None                      # 프로그램 때문에 모드가 저절로 바뀐 동안 남겨 둔, 저장 안 한 상태 (id = 그때 모드, "" = 꺼짐)

    def used(self) -> bool:
        """블록 · 스템 설정 · 모드가 있는지 (없는 장치 줄은 목록에 안 보임)."""
        return bool(self.blocks) or bool(self.modes) or not stems.is_default(self.stems)


def dsp_block(chain: Chain, kind: str) -> Block | None:
    """'DSP' 탭이 맡는 블록: 맨 위 단계의 그 종류 첫 블록 (그룹 안의 것은 블록 목록에 그대로)."""
    return next((b for b in chain.blocks if b.kind == kind), None) if kind in DSP_KINDS else None


def dsp_blocks(chain: Chain) -> list[Block]:
    return [b for b in (dsp_block(chain, k) for k in DSP_KINDS) if b is not None]


def settle_dsp(chain: Chain):
    """DSP 탭 블록을 체인 맨 끝에 정해진 차례로."""
    tail = dsp_blocks(chain)
    ids = {id(b) for b in tail}
    chain.blocks[:] = [b for b in chain.blocks if id(b) not in ids] + tail


# ---------- 모드 ----------
def mode_of(chain: Chain | None) -> Mode | None:
    """지금 켜진 모드."""
    return next((s for s in chain.modes if s.id == chain.mode), None) if chain is not None and chain.mode else None


def _saved(chain: Chain) -> list[Mode]:
    """켜짐이 적혀 있는 것 모두 (모드 + 프로그램이 켜진 동안 남겨 둔 것)."""
    return chain.modes + ([chain.away] if chain.away is not None else [])


def _parts(b: Block, bid: str = "") -> dict:
    """모드에 적을 딸깍 인핸서 항목별 켜짐."""
    return {f"{bid or b.id}/{k}": bool(b.params.get(k, 1)) for k in vital.SWITCHES} if b.kind == "vital" else {}


def _knobs(b: Block) -> dict:
    """모드에 적을 DSP 값 (켜고 끄는 것은 on 에)."""
    return {k: v for k, v in b.params.items() if k not in ("ch", "title") and not (b.kind == "vital" and k in vital.SWITCHES)}


def _live(chain: Chain) -> dict:
    """지금 켜고 끈 상태 (Mode.on 과 같은 모양)."""
    on = {}
    for b, _d, _e in walk(chain.blocks):
        on[b.id] = b.enabled
        on.update(_parts(b))
    return on


def keep_mode(chain: Chain):
    """모드들에 적힌 것을 지금 있는 블록에 맞춤. 켜고 끈 것 · DSP 값은 안 적음 (save_mode 에서만).
    지운 블록은 빼고, 새 블록은 채움: 맨 위 단계는 꺼진 채로 (그 모드 소리가 그대로이게), 그룹 안에 넣은 것은 지금 그대로
    (그룹 내용은 같이 쓰는 것), 있던 블록을 묶은 새 그룹은 안에 켜 둔 게 있으면 켬. DSP 값이 안 적힌 모드(예전 파일)는 지금 값으로."""
    if mode_of(chain) is None:
        chain.mode = ""
    rows = [(b, depth) for b, depth, _eff in walk(chain.blocks)]
    for s in _saved(chain):
        old, s.on = s.on, {}
        for b, depth in rows:
            inside = [old[x.id] for x, _d, _e in walk(b.children) if x.id in old]
            s.on[b.id] = old[b.id] if b.id in old else any(inside) if inside else b.enabled and depth > 0
            s.on.update({k: old.get(k, v) for k, v in _parts(b).items()})
        s.knobs = {b.id: s.knobs.get(b.id) or _knobs(b) for b in dsp_blocks(chain)}


def save_mode(chain: Chain, mode: Mode):
    """지금 켜고 끈 상태 · DSP 값을 이 모드에 적음 (그 모드가 켜진 것이 됨)."""
    keep_mode(chain)
    mode.on, mode.stems = _live(chain), bool(chain.stems.get("on"))
    mode.knobs = {b.id: _knobs(b) for b in dsp_blocks(chain)}
    chain.mode, chain.away = mode.id, None


def mode_dirty(chain: Chain | None) -> bool:
    """켜진 모드에 저장 안 한 것이 있는지."""
    m = mode_of(chain)
    if m is None:
        return False
    keep_mode(chain)
    return m.on != _live(chain) or m.stems != bool(chain.stems.get("on")) or m.knobs != {b.id: _knobs(b) for b in dsp_blocks(chain)}


def mode_name(chain: Chain) -> str:
    """새 모드 이름: 켜 둔 그룹이 하나면 그 이름, 아니면 '모드 N'."""
    names = {s.name for s in chain.modes}
    on = [str(b.params.get("name") or "") for b in chain.blocks if b.kind == "group" and b.enabled]
    if len(on) == 1 and on[0] and on[0] not in names:
        return on[0]
    return next(n for n in (f"모드 {i}" for i in range(len(names) + 1, 2 * len(names) + 3)) if n not in names)


def add_mode(chain: Chain, name: str = "") -> Mode:
    """지금 상태를 새 모드로 (바로 그 모드가 켜짐)."""
    keep_mode(chain)
    s = Mode(name or mode_name(chain))
    chain.modes.append(s)
    save_mode(chain, s)
    return s


def use_mode(chain: Chain, mode_id: str) -> Mode | None:
    """이 모드로 바꿈: 적어 둔 대로 켜고 끄고 DSP 값을 맞춤 (블록 · 스템EQ 의 값은 안 건드림). 저장 안 한 것은 없어짐."""
    s = next((x for x in chain.modes if x.id == mode_id), None)
    if s is None:
        return None
    _put(chain, s)
    chain.mode, chain.away = s.id, None
    return s


def _put(chain: Chain, s: Mode):
    keep_mode(chain)
    for b, _d, _e in walk(chain.blocks):
        b.enabled = bool(s.on.get(b.id, b.enabled))
        b.params.update({k.split("/")[1]: int(s.on.get(k, v)) for k, v in _parts(b).items()})
    for b in dsp_blocks(chain):
        b.params.update(s.knobs[b.id])
    if chain.stems:
        chain.stems["on"] = s.stems


def mode_off(chain: Chain):
    """모드를 끔: 소리는 그대로 두고, 이제 어느 모드도 아님."""
    chain.mode, chain.away = "", None


def auto_use(chain: Chain, mode_id: str) -> Mode | None:
    """프로그램 때문에 저절로 바꿈. 저장 안 한 상태는 남겨 두었다가, 프로그램을 꺼서 돌아올 때 되살림 ("" = 모드를 안 켰던 때로)."""
    away = chain.away
    if away is not None and away.id == mode_id:
        _put(chain, away)
        chain.mode, chain.away = mode_id, None
        return mode_of(chain)
    if away is None and (not chain.mode or mode_dirty(chain)):
        away = Mode("", _live(chain), bool(chain.stems.get("on")), id=chain.mode, knobs={b.id: _knobs(b) for b in dsp_blocks(chain)})
    s = use_mode(chain, mode_id)
    if s is not None:
        chain.away = away
    return s


def send_mode(dst: Chain, src: Chain, mode: Mode) -> Mode:
    """모드를 다른 장치에도: 그 모드가 켜는 블록 · DSP · 스템 설정까지 dst 에 넣고 모드를 만듦 (뒤로는 서로 따로).
    장치끼리는 복사, '모든 장치'가 끼면 옮김 — 두 곳에 두면 한 장치에서 두 번 걸림. dst 의 지금 소리는 그대로
    (dst 에서 켜 둔 것이 없으면 바로 그 모드를 켬)."""
    keep_mode(src)
    keep_mode(dst)
    idle = not dst.mode and not any(b.enabled for b in dst.blocks) and not dst.stems.get("on")
    new = Mode(mode.name, {b.id: False for b, _d, _e in walk(dst.blocks)}, mode.stems)
    used = {a.lower() for m in dst.modes for a in m.apps}          # 그 장치에서 이미 다른 모드에 쓰는 프로그램은 빼고
    new.apps = [a for a in mode.apps if a.lower() not in used]

    def dup(b: Block, top: bool) -> Block:
        n = Block(b.kind, {**copy.deepcopy(b.params), **mode.knobs.get(b.id, {})}, not top and mode.on.get(b.id, b.enabled))
        new.on[n.id] = True if top else n.enabled
        new.on.update({k: mode.on.get(o, v) for (k, v), o in zip(_parts(b, n.id).items(), _parts(b))})
        n.children = [dup(x, False) for x in b.children]
        return n
    sent = [b for b in src.blocks if mode.on.get(b.id)]
    fx = {id(b) for b in dsp_blocks(src)}
    for b in sent:
        have = dsp_block(dst, b.kind) if id(b) in fx else None       # DSP 는 장치마다 하나: 있으면 그것을 쓰고 값은 이 모드에만
        if have is None:
            dst.blocks.append(dup(b, True))
            continue
        new.on[have.id], new.knobs[have.id] = True, dict(mode.knobs[b.id])
        new.on.update({k: mode.on.get(o, v) for (k, v), o in zip(_parts(b, have.id).items(), _parts(b))})
    if mode.stems and not (dst.stems.get("on") or any(m.stems for m in dst.modes)):
        dst.stems = {**stems.own(src), "on": False}
    settle_dsp(dst)
    dst.modes.append(new)
    keep_mode(dst)
    if not (dst.device and src.device):
        src.modes.remove(mode)
        new.key = mode.key                         # 옮긴 것이라 직접 정한 단축키도 따라감 (복사는 키 하나에 모드 하나라 원래 것만)
        live = src.mode in ("", mode.id)
        for b in sent:
            if live:
                b.enabled = False
        if live and mode.stems:
            src.stems["on"] = False
        src.blocks[:] = [b for b in src.blocks if b not in sent or b.enabled or any(m.on.get(b.id) for m in src.modes)]
        keep_mode(src)
    if idle:
        use_mode(dst, new.id)
    return new


LIMIT_DB = -0.1                        # 안전 리미터의 천장


@dataclass
class Setup:
    enabled: bool = True               # 전역 EQ 켜기 (끄면 원음 — user.txt 만)
    vst_bypass: bool = False           # VST/DSP 바이패스 (Ctrl+Alt+V) — VST 와 DSP 탭 블록을 모두 뺌 (자동 노멀라이즈 · 리미터는 그대로)
    chains: list[Chain] = field(default_factory=lambda: [Chain()])
    preamp_db: float = 0.0             # 전체 프리앰프 (왼쪽 띠 노브) — 모든 체인 앞에
    preamp_auto: bool = False          # 자동: 결과가 0 dB 를 넘는 만큼 내림 (앱이 계산해서 preamp_db 에 넣음)
    dither: int = 0                    # 디더 비트 (0 = 끔, 16, 24) — 모든 체인의 맨 끝
    dither_hp: bool = False            # 잡음을 고역으로 밀기
    limiter: bool = False              # 안전 리미터 (기본 끔) — 0 dB 를 넘는 순간만 줄임, 디더 바로 앞. 켜면 2 ms 늦음
    rescued: ClassVar[str] = ""       # chains.json 을 못 읽어서 백업으로 되살렸을 때 알릴 말 (저장 안 함)
    ai_ab: str = ""                    # AI EQ 블록(id)을 빼고 비교하는 중 — 필터 대신 같은 크기로 들리게 음량만
    preamp_dev: dict = field(default_factory=dict)   # 자동일 때 자기 체인이 있는 장치의 프리앰프 {장치: dB} (나머지 장치는 preamp_db)
    raw_ab: bool = False               # 왼쪽 띠 '원음과 비교' 중 — 블록을 모두 빼고 같은 크기로 들리게 음량만 (raw_text)
    mr: float = 0.0                    # 노래방: 보컬을 이 크기(dB)로 줄이는 중 (0 = 끔, -30 아래 = 없앰). 켜져 있는 동안만 — 앱을 켜면 늘 꺼짐
    key: int = 0                       # 노래방: 음정을 이만큼 옮김 (반음). 저장 안 함
    ahead: int = 0                     # 노래방: 글자를 맞추려고 소리를 이만큼 늦춤 (ms, 0 = 스템 설정대로). 저장 안 함

    def preamp_for(self, chain: Chain | None) -> float:
        """이 장치에 걸리는 전체 프리앰프."""
        return self.preamp_dev.get(chain.device, self.preamp_db) if self.preamp_auto and chain is not None else self.preamp_db

    def main_chain(self) -> Chain:
        for c in self.chains:
            if not c.device:
                return c
        c = Chain()
        self.chains.insert(0, c)
        return c

    def chain_for(self, device: str) -> Chain | None:
        for c in self.chains:
            if c.device.lower() == device.lower():
                return c
        return None

    def stems_for(self, chain: Chain | None) -> dict:
        """이 장치에 실제로 걸리는 스템 설정: 장치 것이 켜져 있으면 그것, 아니면 '모든 장치' 것."""
        for c in (chain, self.main_chain()):
            if c is not None and c.enabled and c.stems and c.stems.get("on"):
                return c.stems
        return {}

    def split_for(self, chain: Chain | None) -> dict:
        """이 장치에서 나누는 설정: stems_for 와 같고, 노래방이면 보컬을 줄인 사본."""
        if not self.mr:
            return self.stems_for(chain)
        d = self.stems_for(chain)
        return stems.without_vocals(d or self.main_chain().stems, self.mr)

    def key_now(self) -> int:
        """지금 실제로 옮겨져 있는 음정 (노래방일 때만, 원음과 비교 중에는 안 옮김)."""
        return self.key if self.mr and not self.raw_ab else 0

    def stems_on(self) -> bool:
        return self.enabled and any(c.enabled and c.stems.get("on") for c in self.chains if c.stems)

    def blocks(self, kind: str | None = None, enabled_only: bool = False):
        for c in self.chains:
            if enabled_only and not c.enabled:
                continue
            for b in leaves(c.blocks, enabled_only):
                if kind is None or b.kind == kind:
                    yield c, b

    # ----- 저장 형식 -----
    def to_json(self) -> str:
        d = asdict(self)
        del d["key"], d["ahead"]
        return json.dumps({"version": 2, **d}, ensure_ascii=False, indent=1)

    @staticmethod
    def from_json(text: str) -> "Setup":
        d = json.loads(text)
        chains = []
        for c in d.get("chains", []):
            blocks = migrate_blocks([_block_from(b) for b in c.get("blocks", []) if _known(b)])
            chains.append(Chain(str(c.get("device", "")), str(c.get("name", "모든 장치")), bool(c.get("enabled", True)), blocks,
                                stems.clean(c["stems"]) if c.get("stems") else {},
                                [_mode_from(x) for x in c.get("modes") or [] if isinstance(x, dict)], str(c.get("mode") or ""),
                                str(c.get("song") or ""), stems.values(c.get("song_base")) if c.get("song") else {},
                                replace(_mode_from(c["away"]), id=str(c["away"].get("id") or "")) if isinstance(c.get("away"), dict) else None))
        s = Setup(bool(d.get("enabled", True)), bool(d.get("vst_bypass", False)), chains or [Chain()],
                  float(d.get("preamp_db", 0.0) or 0.0), bool(d.get("preamp_auto", False)),
                  int(d.get("dither", 0) or 0) if d.get("dither") in DITHER_BITS else 0, bool(d.get("dither_hp", False)),
                  bool(d.get("limiter", False)), str(d.get("ai_ab") or ""),
                  {str(k): float(v) for k, v in (d.get("preamp_dev") or {}).items()}, bool(d.get("raw_ab", False)), min(0.0, float(d.get("mr") or 0.0)))
        s.main_chain()
        for c in s.chains:
            _split_deepbass(c)
            for b, _d, _e in walk(c.blocks):
                if b.kind in ("deepbass", "virtualbass"):
                    b.params = _params_from(b.kind, b.params)
        for c in s.chains:                                # 항목별로 나누기 전에 만든 모드: 지금 켜진 항목 그대로
            for b, _d, _e in walk(c.blocks):
                for m in _saved(c):
                    m.on = {**_parts(b), **m.on}
        for c in s.chains:
            settle_dsp(c)
            for b in dsp_blocks(c):
                for m in _saved(c):
                    if m.knobs.get(b.id):
                        m.knobs[b.id] = _knobs(Block(b.kind, _params_from(b.kind, m.knobs[b.id])))
            keep_mode(c)
        return s


def folder_of(info=None) -> Path:
    return engine_ctl.config_path(info).parent


def load(info=None) -> Setup:
    """chains.json. 없으면 예전 설정(profile·presets·plugins·speaker)에서 한 번 옮겨 만듦."""
    folder = folder_of(info)
    p = folder / CHAINS_JSON
    if not p.exists():
        return migrate(info)
    for _ in range(5):                                  # 백신 등이 잠깐 잡고 있으면 조금 기다림
        try:
            return parse(p.read_text("utf-8"), folder)
        except OSError:
            time.sleep(0.05)
        except Exception:  # noqa: BLE001 — 깨짐
            break
    return _rescue(info)


def parse(text: str, folder: Path) -> Setup:
    """chains.json 내용 → Setup (예전 판이면 옮겨서). 체인 설정이 아니면 ValueError."""
    d = json.loads(text)
    if not isinstance(d, dict) or not isinstance(d.get("chains"), list):
        raise ValueError("not a chains file")
    s = Setup.from_json(text)
    if int(d.get("version", 1)) < 2:
        split_crossfeed(s, folder)
    return s


def _rescue(info=None) -> Setup:
    """chains.json 이 있는데 못 읽음: 깨진 것은 따로 남기고 백업에서 되살림 (원본 파일은 여기서 안 건드림)."""
    folder = folder_of(info)
    setup_backup.keep_broken(folder / CHAINS_JSON)
    for when, p in setup_backup.candidates():
        try:
            s = parse(p.read_text("utf-8"), folder)
        except Exception:  # noqa: BLE001
            continue
        s.rescued = f"설정 파일이 깨져 있어서 {time.strftime('%m월 %d일 %H:%M', time.localtime(when))} 에 저장한 설정으로 되살렸어요."
        return s
    s = migrate(info)
    s.rescued = "설정 파일이 깨져 있고 백업도 없어서 처음 상태로 시작해요."
    return s


def _profile_had_crossfeed(name: str, folder: Path) -> bool:
    """예전 프로필 블록이 크로스피드까지 엔진에 넣었는지 (이제는 크로스피드 블록이 따로)."""
    try:
        if name == LIVE:
            return "Copy: XL=R XR=L" in engine_ctl._decode((folder / engine_ctl.PROFILE_FILE).read_bytes())
        from .profile import load_profile, profile_path
        return bool(load_profile(profile_path(name)).spatial.get("on", False))
    except Exception:  # noqa: BLE001
        return False


def split_crossfeed(s: Setup, folder: Path) -> int:
    """v1 체인 → v2: 크로스피드가 켜진 프로필 블록 바로 뒤에 크로스피드 블록 (소리 그대로). 넣은 개수."""
    n = 0
    for c in s.chains:
        for lst in [c.blocks] + [g.children for g, _d, _e in walk(c.blocks) if g.kind == "group"]:
            i = 0
            while i < len(lst):
                b = lst[i]
                if b.kind == "profile" and _profile_had_crossfeed(b.params.get("profile") or LIVE, folder) \
                        and not (i + 1 < len(lst) and lst[i + 1].kind == "crossfeed"):
                    cf = Block.new("crossfeed", ch=b.params.get("ch", ""))
                    cf.enabled = b.enabled
                    lst.insert(i + 1, cf)
                    n += 1
                i += 1
        settle_dsp(c)
    return n


def migrate(info=None) -> Setup:
    """v1.x / v2 초기판의 따로 놀던 설정 → 체인 하나 (+ 스피커 장치 체인)."""
    folder = folder_of(info)
    cfg = engine_ctl.config_path(info)
    try:
        old = cfg.read_text("utf-8")
    except OSError:
        old = ""
    s = Setup()
    main = s.main_chain()
    try:
        had = re.search(r"^\s*Filter", engine_ctl._decode((folder / engine_ctl.PROFILE_FILE).read_bytes()), re.M) is not None
    except OSError:
        had = False
    main.blocks.append(Block.new("profile") if had else Block.new("profile", ae={}))     # 예전 보정이 없으면 빈 Auto EQ
    # 예전에 전역 EQ 를 꺼 뒀으면 (config.txt 가 profile.txt 를 안 부름) 끈 채로
    s.enabled = (not old or "managed by the app" not in old or f"Include: {engine_ctl.PROFILE_FILE}" in old
                 or f"Include: {engine_ctl.CHAINS_FILE}" in old)
    try:
        for p in engine_ctl.list_imported(info):
            if p.enabled:
                main.blocks.append(Block.new("preset", name=p.name))
    except OSError:
        pass
    try:
        s.vst_bypass = engine_ctl.plugins_bypassed(info)
        for e in engine_ctl.load_plugins(info):
            b = Block.new("vst", **{k: getattr(e, k) for k in ("name", "path", "kind", "chunk", "layout", "source")})
            b.enabled = e.enabled
            main.blocks.append(b)
    except OSError:
        pass
    try:
        sp = json.loads((folder / "speaker.json").read_text("utf-8"))
    except (OSError, ValueError):
        sp = None
    if isinstance(sp, dict) and sp.get("enabled"):
        dev = str(sp.get("device") or "")
        ch = Chain(dev, str(sp.get("device_name") or "스피커")) if dev else main
        if sp.get("correction") in ("single", "art"):
            ch.blocks.append(Block.new("room", correction=sp["correction"], phase=bool(sp.get("phase", True)),
                                       max_boost_db=float(sp.get("max_boost_db", 6)), bass_db=float(sp.get("bass_db", 3)),
                                       tilt_db=float(sp.get("tilt_db", -0.6))))
        if dev and ch.blocks:                          # 옮길 블록이 있을 때만 장치 줄
            s.chains.append(ch)
    split_crossfeed(s, folder)
    return s


# ---------- 엔진 설정 만들기 ----------
def _hash(obj) -> str:
    return hashlib.sha1(json.dumps(obj, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:16]


def _rate_block(fs: int, body: str) -> list[str]:
    return [f"If: sampleRate == {fs}"] + [ln for ln in body.splitlines() if ln.strip()] + ["EndIf:"]


def _cached(sub: Path, key: str, make) -> list[str]:
    """sub/lines.txt 를 key 가 같으면 그대로, 다르면 make(sub) 로 다시 만듦."""
    stamp = sub / "key.txt"
    lines_f = sub / "lines.txt"
    try:
        if stamp.read_text("utf-8") == key:
            return lines_f.read_text("utf-8").splitlines()
    except OSError:
        pass
    if sub.exists():
        shutil.rmtree(sub, ignore_errors=True)
    sub.mkdir(parents=True, exist_ok=True)
    lines = make(sub)
    lines_f.write_text("\n".join(lines), "utf-8")
    stamp.write_text(key, "utf-8")
    return lines


def _rel(folder: Path, p: Path) -> str:
    return str(p.relative_to(folder)).replace("/", "\\")


def bypassed(setup: Setup, kind: str) -> bool:
    """'VST/DSP 바이패스'로 지금 빠져 있는 종류인지. 자동 노멀라이즈는 계속 걸림 (사용자 결정)."""
    return setup.vst_bypass and (kind == "vst" or kind in DSP_KINDS and kind != "level")


def block_lines(b: Block, folder: Path, setup: Setup, profile_text=None, notes: list | None = None,
                chan: str = "all") -> list[str]:
    """블록 하나 → 엔진 줄들. profile_text(name) → APO txt (이름으로 고른 프로필).
    chan: 이 블록의 적용 채널 — 블록 안에서 채널을 바꾸면 (필터·지연 하나만 L 등) 끝에 이걸로 되돌림."""
    notes = notes if notes is not None else []
    p = b.params
    k = b.kind
    if k == "peq":
        out = []
        for f in p.get("filters") or []:
            ls = peq_lines(f)
            fc = _ch_text(f.get("ch", ""))
            if ls and fc:
                out += [f"Channel: {fc}", *ls, f"Channel: {chan}"]
            else:
                out += ls
        return out
    if k == "basic":
        out = []
        for it in p.get("items") or []:
            if not it.get("on", True):
                continue
            t = it.get("type")
            if t == "preamp":
                out.append(f"Preamp: {float(it.get('db', 0)):.10g} dB")
            elif t == "delay":
                ms = float(it.get("ms", 0))
                ic = _ch_text(it.get("ch", ""))
                if abs(ms) < 1e-6:
                    continue
                out += ([f"Channel: {ic}"] if ic else []) + [f"Delay: {ms:.10g} ms"] + ([f"Channel: {chan}"] if ic else [])
            elif t == "copy":
                expr = " ".join(str(it.get("expr", "")).split())
                if expr:
                    out.append(f"Copy: {expr}")
            elif t == "balance":
                db = float(it.get("db", 0))
                if abs(db) >= 0.05:                # + = 오른쪽으로 → 왼쪽을 내림, - = 왼쪽으로 → 오른쪽을 내림
                    out += [f"Channel: {'L' if db > 0 else 'R'}", f"Preamp: {-abs(db):.10g} dB", f"Channel: {chan}"]
        return out
    if k == "geq":
        pts = [(float(a), float(b_)) for a, b_ in (p.get("points") or [])]
        return ["GraphicEQ: " + "; ".join(f"{f:.10g} {g:.10g}" for f, g in sorted(pts))] if pts else []
    if bypassed(setup, k):
        return ["# (VST bypassed)" if k == "vst" else "# (DSP bypassed)"]
    if k == "vital":
        return [vital.line(p)]
    if k == "crossfeed":
        from .spatial import default_model, headroom_db
        m = default_model()
        if m is None:
            notes.append("크로스피드 모델 파일이 없어요")
            return []
        head = headroom_db(m)
        return ([f"Preamp: {-head:.2f} dB"] if head >= 0.05 else []) + \
            [ln for ln in m.apo_lines(1) if not ln.startswith("#")][:-1] + [f"Channel: {chan}"]
    if k == "reverb":
        from .spatial import default_model, reverb_paths
        m = default_model()
        if m is None:
            notes.append("리버브 모델 파일이 없어요")
            return []
        amount = int(p.get("amount", 50))
        sub = folder / CHAINS_DIR / b.id

        def make(d: Path) -> list[str]:
            import soundfile as sf
            out = []
            for fs in RATES:
                h = reverb_paths(m, fs, amount)                      # (n, 입력 L/R, 출력 L/R)
                rel = _rel(folder, d)
                for side, i in (("L", 0), ("R", 1)):
                    sf.write(str(d / f"reverb_{side}_{fs}.wav"), h[:, i, :], fs, subtype="FLOAT")
                out += [f"If: sampleRate == {fs}", "Copy: RVLL=L RVLR=L RVRL=R RVRR=R", "Channel: RVLL RVLR",
                        f'Convolution: "{rel}\\reverb_L_{fs}.wav"', "Channel: RVRL RVRR",
                        f'Convolution: "{rel}\\reverb_R_{fs}.wav"', "Copy: L=L+RVLL+RVRL R=R+RVLR+RVRR", "EndIf:"]
            return out + [f"Channel: {chan}"]
        return _cached(sub, _hash(["reverb", 1, amount]), make)
    if k == "level":                                       # 맨 앞에 따로 (_front_lines)
        return []
    if k == "deepbass":
        return [deepbass_line(p)] if int(p.get("amount", 50)) > 0 else []
    if k == "virtualbass":
        return [bass_harmonics_line(p)] if _virtual_int(p, "harm") > 0 or _virtual_int(p, "orig") < 100 else []
    if k == "tube":
        return [tube.line(p)] if tube.value(p, "warm") or tube.value(p, "clear") else []
    if k == "deesser":
        return [deesser_line(p)]
    if k == "loudness":
        amount = int(p.get("amount", 100))
        if amount <= 0:
            return []
        return [f"LoudnessCorrection: State 1 ReferenceLevel {float(p.get('phon', 75)):g} "
                f"ReferenceOffset {float(p.get('ref_db', 0)):.2f} Attenuation {amount / 100:g}"]
    if k == "profile":
        name = p.get("profile") or LIVE
        if name == LIVE:
            text = autoeq_text(b)
            if text is None:
                return [f"Include: {engine_ctl.PROFILE_FILE}"]
            return [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
        if profile_text is None:
            notes.append(f"프로필 '{name}' 을(를) 만들 수 없어요")
            return []
        sub = folder / PROFILES_DIR
        sub.mkdir(parents=True, exist_ok=True)
        f = sub / (engine_ctl._safe_name(name) + ".txt")
        try:
            engine_ctl.atomic_write(f, profile_text(name))
        except Exception as e:  # noqa: BLE001
            notes.append(f"프로필 '{name}': {e}")
            return []
        return [f"Include: {_rel(folder, f)}"]
    if k == "preamp":
        return [f"Preamp: {float(p.get('db', 0)):.2f} dB"]
    if k == "filter":
        t = str(p.get("type", "PK")).upper()
        fc, g, q = float(p.get("fc", 1000)), float(p.get("gain", 0)), float(p.get("q", 1))
        if t in ("LPQ", "HPQ", "NO"):
            return [f"Filter: ON {t} Fc {fc:g} Hz Q {q:g}"]
        return [f"Filter: ON {t} Fc {fc:g} Hz Gain {g:g} dB Q {q:g}"]
    if k == "preset":
        for it in engine_ctl.list_imported_all(folder):
            if it.name == p.get("name"):
                return [f"Include: {_rel(folder, it.main)}"]
        notes.append(f"프리셋 '{p.get('name')}' 이(가) 없어요")
        return []
    if k == "vst":
        if not p.get("path"):
            return []
        e = engine_ctl.PluginEntry(p.get("name", ""), p["path"], p.get("kind", ""), True, p.get("chunk", ""),
                                   int(p.get("layout", 0)), p.get("source", ""))
        return [engine_ctl.plugin_line(e)]
    if k == "convolution":
        f = p.get("file")
        return [f'Convolution: "{f}"'] if f else []
    if k == "channel":
        return [f"Channel: {str(p.get('channels') or 'all').strip()}"]
    if k == "room":
        from . import roomcorr, speaker
        meas_path = folder / speaker.SPEAKER_DIR / speaker.MEAS_FILE
        meas = speaker.load_measurement(folder)
        if meas is None:
            notes.append("방 보정: 아직 측정하지 않았어요")
            return []
        sub = folder / CHAINS_DIR / b.id
        art = p.get("correction") == "art"

        def make(d: Path) -> list[str]:
            tgt = roomcorr.RoomTarget(bass_db=float(p.get("bass_db", 3)), tilt_db_oct=float(p.get("tilt_db", -0.6)))
            boost = float(p.get("max_boost_db", 6))
            opts = roomcorr.CorrectionOptions(max_boost_db=min(boost, 3.0) if art else boost,
                                              phase=bool(p.get("phase", True)), art=art, target=tgt)
            out = []
            for fs in RATES:
                m = meas if meas.fs == fs else meas.resampled(fs)
                rc = roomcorr.design_art(m, opts) if art else roomcorr.design_single(m, opts)
                body = roomcorr.apo_text(rc, d, prefix="room")
                body = body.replace('"room_', f'"{_rel(folder, d)}\\room_').replace("ART_", f"ART{b.id}_")
                out += _rate_block(fs, body)
            return out
        notes.append("방 보정: " + ("4096" if art else ("2048" if p.get("phase", True) else "0")) + " 샘플 지연")
        try:
            mt = meas_path.stat().st_mtime
        except OSError:
            mt = 0
        return _cached(sub, _hash(["room", 1, p, mt]), make)
    if k == "text":
        return [ln for ln in str(p.get("text", "")).splitlines()]
    return []


def _one(s: str) -> str:
    """주석에 넣을 이름은 한 줄로 (이름 속 줄바꿈이 엔진 명령으로 읽히지 않게)."""
    return " ".join(str(s).splitlines())


def _tail(setup: Setup) -> list[str]:
    """모든 체인의 맨 끝: 안전 리미터 · 디더."""
    out = ["", "Device: all", "Channel: all"]
    if setup.limiter:
        out += ["# safety limiter", f"Limiter: Ceiling {LIMIT_DB:g}"]
    if setup.dither:
        out += ["# dither (last)", f"Dither: Bits {setup.dither}" + (" HighPass" if setup.dither_hp else "")]
    return out


def match_db(setup: Setup, chain: Chain, folder: Path, profile_text=None, curves=None) -> float:
    """이 장치에서 EQ 를 다 건 소리가 원음보다 몇 dB 크게 들리는지 (음악 평균 · K-가중, 프리앰프 포함, 보통 음수).
    curves: 엔진으로 잰 (왼쪽, 오른쪽) 곡선 (fr.GRID 위) — 없으면 파이썬으로 그림 (VST · 컨볼루션 등은 빠짐)."""
    import numpy as np
    from .fr import GRID
    from .mobile import _LM_F, curves_offset_db

    def live():                                         # 예전 Auto EQ 블록만 쓰는 profile.txt
        try:
            return engine_ctl._decode((folder / engine_ctl.PROFILE_FILE).read_bytes())
        except OSError:
            return ""
    if curves is None:
        db = chain_response(setup, chain, _LM_F, folder, live, profile_text, level=vital.BASS_DB).db
        curves = (db["L"], db["R"])
    else:
        curves = [np.interp(np.log(_LM_F), np.log(GRID), np.asarray(y, float)) for y in curves]
    return max(-60.0, curves_offset_db([np.maximum(y, -120.0) for y in curves]))


# 딥 베이스: 헤드폰 앰프에 달린 저음 스위치(10 · 20 · 40 Hz)를 잰 곡선 그대로 — 1차 셸프, 최대 12.4 dB (Sound On Sound 의 측정 그래프에서 읽음).
DEEP_FC = {10: 17.9, 20: 49.0, 40: 106.7}            # 고르는 자리 → 셸프 가운데 (키우는 양이 절반인 주파수)
DEEP_DB = 12.4


def deepbass_line(p: dict) -> str:
    """세기는 가운데 주파수를 두고 키우는 양만 바꿈. Q = √A/(1+A) (A = 10^(dB/40)) 이면 2차 셸프가 정확히 1차 셸프가 됨."""
    g = DEEP_DB * min(100, max(0, int(p.get("amount", 50)))) / 100
    a = 10 ** (g / 40)
    return f"Filter: ON LSC Fc {DEEP_FC.get(int(p.get('hz', 20)), DEEP_FC[20]):g} Hz Gain {g:.10g} dB Q {a ** 0.5 / (1 + a):.10g}"


# 가상 저음: 저음을 키우는 대신 그 배음을 만들어 더함 (engine/core/BassHarmonics.h)
def _virtual_int(p: dict, key: str, lo: int = 0, hi: int = 100) -> int:
    return min(hi, max(lo, int(p.get(key, default_params("virtualbass")[key]))))


def bass_harmonics_line(p: dict) -> str:
    return f"BassHarmonics: Freq {_virtual_int(p, 'fc', 40, 200)} Amount {_virtual_int(p, 'harm')} Original {_virtual_int(p, 'orig')}"


def _original_bass_db(p: dict, f):
    """'원래 저음'을 줄인 만큼 (배음은 소리에 따라 달라져서 빼고): 12 dB/oct 로우컷을 그만큼 섞은 것."""
    import numpy as np
    s, keep = 1j * np.asarray(f, float) / _virtual_int(p, "fc", 40, 200), _virtual_int(p, "orig") / 100
    return 20 * np.log10(np.abs(keep + (1 - keep) * s * s / (s * s + 2 ** 0.5 * s + 1)) + 1e-6)


def _burst_room_db(b: Block) -> float:
    """그래프에는 안 보이지만 순간의 소리가 커지는 것 → 자동 프리앰프가 비워 둘 자리 (곡으로 잰 값)."""
    if b.kind == "virtualbass" and (h := _virtual_int(b.params, "harm")):
        return 3 * 10 ** ((h - 100) * 0.012)
    return 0.0


def deesser_line(p: dict) -> str:
    return f"DeEsser: Amount {min(100, max(0, int(p.get('amount', 50))))} Freq {min(12000, max(3000, int(p.get('freq', 7000))))}"


def level_block(setup: Setup, chain: Chain | None) -> Block | None:
    """이 장치에 걸리는 자동 노멀라이즈: 장치 것이 켜져 있으면 그것, 아니면 '모든 장치' 것."""
    for c in (chain, setup.main_chain()):
        if c is not None and c.enabled:
            b = next((b for b in leaves(c.blocks, True) if b.kind == "level"), None)
            if b is not None:
                return b
    return None


def _front_lines(setup: Setup, raw: bool = False) -> list[str]:
    """맨 앞에 오는 것: 자동 노멀라이즈 · 스템 (장치 것이 '모든 장치' 것을 대신함). raw = '원음과 비교' 중: 나누기만 하고 안 바꿈."""
    out: list[str] = []
    main = setup.main_chain()
    for c in setup.chains:
        if not c.enabled and not (setup.mr and c is main):
            continue
        ls = ["LevelMatch: On"] if c.enabled and any(b.kind == "level" for b in leaves(c.blocks, True)) else []
        d = c.stems if c.stems and c.stems.get("on") else {}
        if setup.mr and (d or c is main):                    # 노래방: 켜져 있는 설정마다 보컬만 줄임 ('모든 장치'에는 늘)
            d = setup.split_for(c)
        sl = stems.lines(d, setup.key_now(), setup.ahead if setup.mr else 0) if d else []
        ls += sl[:1] if raw else sl
        if ls:
            out += ["", f"# front: {'모든 장치' if not c.device else _one(c.name)}", f"Device: {c.device or 'all'}", "Channel: all", *ls]
    return out


def raw_text(setup: Setup, folder: Path, profile_text=None, measured=None) -> tuple[str, list[str]]:
    """'원음과 비교' 중의 chains.txt: 블록 대신 EQ 를 건 소리와 같은 크기로 들리게 음량만.
    올리지는 않음 (원음은 이미 0 dB 까지 차 있을 수 있어서 깨짐) → 그때는 메모로 알림.
    스템은 나누기만 하고 안 바꿈 — 빼면 늦는 시간이 달라져서 소리가 건너뜀. measured: {장치: (왼쪽, 오른쪽)} (match_db 의 curves)."""
    out = ["# DDALKKAK EQ processing chains (managed by the app)", "# comparing with the original: loudness match only"]
    out += _front_lines(setup, raw=True)
    over = 0.0

    def gain(c: Chain) -> float:
        nonlocal over
        db = match_db(setup, c, folder, profile_text, (measured or {}).get(c.device))
        over = max(over, db)
        return min(0.0, db)
    base = gain(setup.main_chain())
    out += ["", "Device: all", "Channel: all", f"Preamp: {base:.2f} dB"]
    for c in setup.chains:
        if c.device and c.enabled and c.used():
            out += ["", f"Device: {c.device}", "Channel: all", f"Preamp: {gain(c) - base:.2f} dB"]
    notes = [f"EQ 쪽이 {over:.1f} dB 더 커요 — 프리앰프 '자동'을 켜면 같은 크기로 비교돼요"] if over >= 0.3 else []
    return "\n".join(out + _tail(setup)) + "\n", notes


# 리버브 FIR 은 '크로스피드(원음)에 더하는 몫'으로 만든 것(spatial.reverb_paths) → 입력도 크로스피드를 거치기 전 소리라야 함
DRY_KEEP, DRY_IN, DRY_OUT = "Copy: DRYL=L DRYR=R", "Copy: RVLL=L RVLR=L RVRL=R RVRR=R", "Copy: RVLL=DRYL RVLR=DRYL RVRL=DRYR RVRR=DRYR"


def build_text(setup: Setup, folder: Path, profile_text=None) -> tuple[str, list[str]]:
    """chains.txt 내용과 메모. 끈 체인·끈 블록은 주석으로만."""
    notes: list[str] = []
    out = ["# DDALKKAK EQ processing chains (managed by the app — edit in the app; your own lines go in user.txt)"]
    used = set()
    out += _front_lines(setup)                          # 스템은 원음을 나누므로 맨 앞
    if abs(setup.preamp_db) >= 0.005:
        out += ["", "# master preamp" + (" (auto)" if setup.preamp_auto else ""), "Device: all", "Channel: all",
                f"Preamp: {setup.preamp_db:.2f} dB"]
    for c in setup.chains:                              # 자동: 장치마다 다른 만큼만 더하고 뺌
        diff = setup.preamp_for(c) - setup.preamp_db
        if c.device and abs(diff) >= 0.005:
            out += ["", f"# auto preamp for {_one(c.name)}: {setup.preamp_for(c):.2f} dB in total", f"Device: {c.device}", "Channel: all",
                    f"Preamp: {diff:.2f} dB"]
    for c in setup.chains:
        title = "모든 장치" if not c.device else f"{_one(c.name)} {c.device}"
        if not c.enabled:
            out.append(f"# (off) chain: {title}")
            continue
        if c.device and not c.blocks:
            out.append(f"# chain: {title} (no blocks of its own)")
            continue
        out += ["", f"# ===== chain: {title} =====", f"Device: {c.device or 'all'}", "Channel: all"]

        def listed(blocks, pre, depth):                 # 꺼진 그룹: 안의 블록은 이름만 (주석)
            pad = "#" + " " * (1 + 2 * depth)
            for j, x in enumerate(blocks, 1):
                out.append(f"{pad}[{pre}{j}] {_one(x.label())}")
                if x.kind == "group":
                    listed(x.children, f"{pre}{j}.", depth + 1)

        def emit(blocks, pre, depth, dch):              # 그룹 안 그룹도 차례로 (채널: 블록 → 그룹 → 바깥 그룹 → all)
            pad = "#" + " " * (1 + 2 * depth)
            for i, b in enumerate(blocks, 1):
                tag = f"{pre}{i}"
                if not b.enabled:
                    out.append(f"{pad}[{tag}] (off) {_one(b.label())}")
                    if b.kind == "group":
                        listed(b.children, tag + ".", depth + 1)
                    continue
                ch = _ch_text(b.params.get("ch", "")) or dch
                if b.kind == "group":
                    out.append(f"{pad}[{tag}] {_one(b.label())}")
                    emit(b.children, tag + ".", depth + 1, ch)
                    out.extend([f"{pad}[{tag}] end of group", "Channel: all"])
                    continue
                out.extend([f"{pad}[{tag}] {_one(b.label())}", f"Channel: {ch}"])
                used.add(b.id)
                if setup.ai_ab and b.id == setup.ai_ab:
                    from .ai_eq import block_match_db
                    out.append(f"Preamp: {block_match_db(b.params):.2f} dB")
                    continue
                ls = block_lines(b, folder, setup, profile_text, notes, ch)
                after = next((x for x in blocks[i:] if x.enabled), None)
                before = next((x for x in reversed(blocks[:i - 1]) if x.enabled), None)
                if b.kind == "crossfeed" and after is not None and after.kind == "reverb" and "Channel: L R" in ls:
                    ls.insert(ls.index("Channel: L R"), DRY_KEEP)      # 바로 뒤 리버브가 쓸 크로스피드 전 소리
                elif b.kind == "reverb" and before is not None and before.kind == "crossfeed":
                    ls = [ln.replace(DRY_IN, DRY_OUT) for ln in ls]
                out.extend(ls)

        emit(c.blocks, "", 0, "all")
        out += ["Channel: all"]
    out += _tail(setup)
    # 지운 블록이 남긴 WAV 폴더 치우기
    root = folder / CHAINS_DIR
    if root.is_dir():
        for d in root.iterdir():
            if d.is_dir() and d.name not in used:
                shutil.rmtree(d, ignore_errors=True)
    return "\n".join(out) + "\n", notes


def save(setup: Setup, info=None, profile_text=None, measured=None) -> tuple[str, list[str]]:
    """chains.json + chains.txt + config.txt. (chains.txt 내용, 메모). measured: '원음과 비교' 중일 때만 씀 (raw_text)."""
    folder = folder_of(info)
    folder.mkdir(parents=True, exist_ok=True)
    engine_ctl._ensure_side_files(folder)
    text, notes = raw_text(setup, folder, profile_text, measured) if setup.raw_ab else build_text(setup, folder, profile_text)
    js = setup.to_json()
    setup_backup.before_save(folder / CHAINS_JSON, js)
    engine_ctl.atomic_write(folder / CHAINS_JSON, js)
    setup_backup.after_save(js)
    engine_ctl.atomic_write(folder / CHAINS_FILE, text)
    engine_ctl.atomic_write(engine_ctl.config_path(info), engine_ctl.main_config_text(setup.enabled, folder))
    return text, notes


def import_convolution(src: Path, info=None) -> str:
    """WAV 를 설정 폴더로 복사 (오디오 서비스가 읽게) → 체인에 쓸 상대 경로."""
    folder = folder_of(info)
    d = folder / CONV_DIR
    d.mkdir(parents=True, exist_ok=True)
    src = Path(src)
    dst = d / src.name
    k = 2
    while dst.exists() and dst.read_bytes() != src.read_bytes():
        dst = d / f"{src.stem} ({k}){src.suffix}"
        k += 1
    if not dst.exists():
        shutil.copy2(src, dst)
    return _rel(folder, dst)


def convolution_note(path: Path, chans: list[str]) -> str:
    """WAV 채널 수가 적용 채널 수와 다를 때 어떻게 걸리는지 (엔진 BuildConvolution 과 같은 차례). 같거나 1채널이면 ''."""
    try:
        import soundfile as sf
        n = sf.info(str(path)).channels
    except Exception:  # noqa: BLE001 — 없거나 못 읽는 파일 (엔진이 오류로 알려 줌)
        return ""
    if n == 1 or n == len(chans) or not chans:
        return ""
    if n > len(chans):
        return (f"WAV 는 {n}채널인데 적용 채널은 {len(chans)}개({' '.join(chans)})라 앞의 {len(chans)}개만 쓰여요. "
                "채널을 섞는 파일이면 같이 받은 txt 를 '프리셋 가져오기'로 넣으세요.")
    return f"WAV 는 {n}채널이라 차례로 돌아가며 걸려요: " + " · ".join(f"{c} ← {i % n + 1}번" for i, c in enumerate(chans))


# ---------- 단축키·트레이용 ----------
def mode_chain(setup: Setup, device: str = "") -> Chain | None:
    """이 장치에서 쓰는 모드가 있는 곳: 이 장치에 모드가 있으면 그 장치, 없으면 '모든 장치' (둘 다 없으면 None)."""
    return next((c for c in (setup.chain_for(device) if device else None, setup.main_chain()) if c is not None and c.modes), None)


def profile_block(setup: Setup, device: str = "") -> Block | None:
    """이 장치에서 들리는 Auto EQ · 개인화 블록: 장치 블록 → '모든 장치' 블록, 켜진 것 먼저. 꺼 둔 그룹 안의 것은 안 봄."""
    def rec(blocks):
        for b in blocks:
            if b.kind != "group":
                yield b
            elif b.enabled:
                yield from rec(b.children)
    cs = [c for c in (setup.chain_for(device) if device else None, setup.main_chain()) if c is not None and c.enabled]
    found = [b for c in cs for b in rec(c.blocks) if b.kind == "profile"]
    return next((b for b in found if b.enabled), found[0] if found else None)


def cycle_profile(setup: Setup, names: list[str], device: str = "") -> str | None:
    """이 장치의 프로필 블록을 [실시간, 저장된 프로필 …] 차례로. 바꾼 이름 (블록이 없거나 바꿀 것이 없으면 None)."""
    b = profile_block(setup, device)
    if b is None:
        return None
    order = ([] if b.params.get("ae") == {} else [LIVE]) + list(names)      # 측정을 안 고른 Auto EQ 는 건너뜀
    cur = b.params.get("profile") or LIVE
    if not order or (order == [cur] and b.enabled):
        return None
    i = order.index(cur) if cur in order else -1
    b.params["profile"] = order[(i + 1) % len(order)]
    b.enabled = True
    return b.params["profile"]


# ---------- EQ 그래프 ----------
STEMS_SKIP = "스템 EQ"
GRAPH_SKIP = {"vst": "VST", "convolution": "컨볼루션", "room": "방 보정", "crossfeed": "크로스피드", "reverb": "리버브",
              "loudness": "라우드니스 보정"}


def chain_response(setup: Setup, chain: Chain, f, folder: Path, live_text=None, profile_text=None,
                   master: bool = True, only: set | None = None, level: float | None = None, names=("L", "R")):
    """이 체인이 걸리는 장치에서 들리는 EQ (크기만): '모든 장치' 체인 + (장치 체인이면) 그 장치 체인.
    live_text() → 예전 Auto EQ 블록의 profile.txt, profile_text(name) → 저장된 프로필 APO txt. 반환 apo_response.Response.
    master: 전체 프리앰프 포함 · only: 이 종류의 블록만 (예: Auto EQ 만 따로 그릴 때).
    level: 딸깍 인핸서의 저음 컴프레서를 이 크기(dB)의 소리에서 눌린 대로 (없으면 안 넣음) · names: 장치 채널 이름."""
    from . import apo_response as ar
    ev = ar.Evaluator(f, names=names)
    if not setup.enabled:
        return ev.r
    if master and only is None and abs(setup.preamp_for(chain)) >= 0.005:
        ev.run(f"Preamp: {setup.preamp_for(chain):.2f} dB", folder)
    order = [c for c in (setup.main_chain(), chain if chain.device else None) if c is not None and c.enabled]
    if only is None and any(stems.changed(d, k) for d in [stems.clean(setup.stems_for(chain))] if d["on"] for k in stems.KEYS):
        ev.r.skip(STEMS_SKIP)
    def leaves_with_ch(blocks, dch="all"):
        for b in blocks:
            if not b.enabled:
                continue
            ch = _ch_text(b.params.get("ch", "")) or dch
            if b.kind == "group":
                yield from leaves_with_ch(b.children, ch)
            else:
                yield b, ch

    for c in order:
        for b, ch in leaves_with_ch(c.blocks):
            if only is not None and b.kind not in only:
                continue
            ev.run(f"Channel: {ch}", folder)
            p = b.params
            if bypassed(setup, b.kind):
                continue
            try:
                if b.kind == "profile":
                    name = p.get("profile") or LIVE
                    if name == LIVE:
                        text = autoeq_text(b)
                        if text is None:
                            text = live_text() if live_text else ""
                    else:
                        text = profile_text(name) if profile_text else ""
                    ev.run(text or "", folder)
                elif b.kind == "virtualbass":
                    ev.add(ev.sel, _original_bass_db(p, ev.f))
                elif b.kind in ("peq", "basic", "geq", "text", "deepbass"):
                    ev.run("\n".join(block_lines(b, folder, setup, chan=ch)), folder)
                elif b.kind == "vital":
                    ev.add(ev.sel, vital.response_db(p, ev.f, level), vital.trim_db(p))
                elif b.kind == "preset":
                    it = next((i for i in engine_ctl.list_imported_all(folder) if i.name == p.get("name")), None)
                    if it is not None:
                        ev.run(engine_ctl._decode(it.main.read_bytes()), it.main.parent)
                elif b.kind == "tube":
                    ev.add(ev.sel, tube.response_db(p, ev.f))
                elif b.kind in GRAPH_SKIP:
                    ev.r.skip(GRAPH_SKIP[b.kind])
            except Exception as e:  # noqa: BLE001 — 그래프는 못 그려도 나머지는
                ev.r.skip(f"{b.label()} ({e})")
    return ev.r


# 자동 프리앰프가 엔진으로 재지 않는 것: 스템은 따로 더함(stems.boost_db) · 라우드니스는 볼륨 따라 달라짐 · VST 는 저장할 때마다 열기엔 느리고 소리에 따라 달라짐
NOT_MEASURED = {STEMS_SKIP, GRAPH_SKIP["vst"], GRAPH_SKIP["loudness"]}
_GAIN_LOCK = threading.Lock()
_GAIN_CACHE: dict = {}                   # (엔진이 읽은 글 · 파일 · 장치 · 채널 수) → 잰 것


def _file_stamps(text: str, folder: Path) -> tuple:
    """글이 부르는 파일의 (경로, 수정 시각, 크기) — 내용이 바뀌면 다시 재게."""
    out = []
    for m in _FILE_RE.finditer(text):
        try:
            st = (folder / m.group(1).strip('"')).stat()
            out.append((m.group(1), st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return tuple(out)


def _measured_extra(*a) -> dict:
    try:
        return _measure_extra(*a)
    except OSError:                                        # 재려고 쓰는 파일이 막혀도 저장은 되게 (파이썬 것만으로)
        return {}


def _measure_extra(setup: Setup, c: Chain, folder: Path, live_text, profile_text, n: int) -> dict:
    """파이썬이 못 그리는 것(컨볼루션 · 채널 섞기 · 크로스피드 · 리버브, 프리셋 안의 것도)이 더하는 크기 {채널: dB 곡선}.
    있을 때만 엔진(DdkCheck)으로 재서 파이썬 곡선과의 차이를 냄. 없거나 못 재면 {}. 실제 설정은 안 건드림."""
    from . import apo_response as ar
    from .fr import GRID
    r = chain_response(setup, c, GRID, folder, live_text, profile_text, master=False, names=ar.LAYOUTS[n])
    if not set(r.skipped) - NOT_MEASURED or engine_ctl.check_exe() is None:
        return {}
    s = Setup.from_json(setup.to_json())
    s.ai_ab, s.raw_ab, s.mr, s.limiter, s.dither = "", False, 0.0, False, 0
    s.preamp_auto, s.preamp_db, s.preamp_dev = False, 0.0, {}
    s.chains = [x for x in s.chains if not x.device or x.device.lower() == c.device.lower()]
    for x in s.chains:
        x.stems = {}
        for b in leaves(x.blocks):
            if b.kind in ("vst", "loudness", "level"):
                b.enabled = False
    view = Path(paths.user_dir()) / "preamp_view"
    with _GAIN_LOCK:                                       # 저장 · 모드 카드가 같이 부를 수 있음
        view.mkdir(parents=True, exist_ok=True)
        live = (live_text() if live_text else "") or ""
        (view / engine_ctl.PROFILE_FILE).write_text(live, "utf-8")
        text = _view_text(s, folder, view, profile_text)
        key = (text, live, _file_stamps(text, view), c.device.lower(), n)
        if key not in _GAIN_CACHE:
            gain = ar.engine_gain(text, view, GRID, c.device, n, timeout=15)
            if gain is None:
                return {}
            while len(_GAIN_CACHE) >= 32:
                _GAIN_CACHE.pop(next(iter(_GAIN_CACHE)))
            _GAIN_CACHE[key] = gain
        gain = _GAIN_CACHE[key]
    soft = (lambda v: smooth(v, 9)) if any(b.kind == "reverb" for x in s.chains if x.enabled for b in leaves(x.blocks, True)) else (lambda v: v)
    # 리버브의 잔물결은 1/6 옥타브로 (spatial.headroom_db 와 같게) · 소리가 안 나오는 채널은 파이썬 것 그대로
    return {k: soft(v) - soft(r.db[k]) for k, v in gain.items() if k in r.db and float(v.max()) > -100}


def auto_preamp_db(setup: Setup, folder: Path, live_text=None, profile_text=None, chain: Chain | None = None,
                   channels=(0,)) -> float:
    """자동 프리앰프: 이 체인의 장치(없으면 '모든 장치')에서 결과(전체 프리앰프 빼고)가 0 dB 를 넘는 만큼 내림 (0 이하).
    필터는 파이썬으로 그린 크기, 컨볼루션 · 채널 섞기 등이 있으면 엔진으로 잰 만큼 더해서.
    channels: 그 장치의 채널 수 (0 = 모름 → 5.1 · 7.1 이라고 보고 C · LFE · 서라운드까지)."""
    import numpy as np
    from . import apo_response as ar
    from .fr import GRID
    c = chain or setup.main_chain()
    on = [b for x in {id(x): x for x in (setup.main_chain(), c)}.values() if x.enabled for b in leaves(x.blocks, True)
          if not bypassed(setup, b.kind)]
    vs = [b.params for b in on if b.kind == "vital"]
    wide = sum(vital.headroom_db(p) for p in vs) + sum(map(_burst_room_db, on)) + stems.boost_db(setup.stems_for(c))
    comp, peak = any(vital.live(p)["bass_comp"] for p in vs), 0.0
    for n in sorted({k for x in channels for k in ((x,) if x in ar.LAYOUTS else (6, 8))}):
        mine, extra = 0.0, _measured_extra(setup, c, folder, live_text, profile_text, n)
        for _ in range(8 if comp else 1):     # 프리앰프를 내리면 저음 컴프레서가 덜 눌러서 다시 커짐 → 멈출 때까지
            r = chain_response(setup, c, GRID, folder, live_text, profile_text, master=False, level=-mine, names=ar.LAYOUTS[n])
            top = max([0.0] + [float(np.max(db + extra.get(k, 0.0))) + wide for k, db in r.db.items()])
            done, mine = top - mine < 0.1, max(mine, top)
            if done:
                break
        peak = max(peak, mine)
    return -round(peak, 2) if peak > 0.005 else 0.0


def set_auto_preamp(setup: Setup, folder: Path, live_text=None, profile_text=None, channels: dict | None = None):
    """자동 프리앰프를 장치마다 따로 (한 장치의 부스트 때문에 다른 장치까지 작아지지 않게). channels: {장치: 채널 수, 0 = 모름}."""
    ch = {k.lower(): v for k, v in (channels or {}).items()}
    setup.preamp_db = auto_preamp_db(setup, folder, live_text, profile_text, channels=tuple(ch.values()) or (0,))
    setup.preamp_dev = {c.device: auto_preamp_db(setup, folder, live_text, profile_text, c, (ch.get(c.device.lower(), 0),))
                        for c in setup.chains if c.device and c.enabled and c.used()}


# ---------- 모드마다의 곡선 ('모드' 탭 카드) ----------
def with_mode(setup: Setup, device: str, mode_id: str) -> Setup:
    """이 모드를 켰을 때의 설정 (사본). 이 장치에 걸리는 체인만, 비교 중이라는 표시는 빼고."""
    s = Setup.from_json(setup.to_json())
    s.enabled, s.ai_ab, s.raw_ab = True, "", False
    s.chains = [c for c in s.chains if not c.device or c.device.lower() == device.lower()]
    c = s.chain_for(device)
    if c is not None:
        c.enabled = True
        use_mode(c, mode_id)
    for c in s.chains:
        c.modes, c.mode, c.away = [], "", None
    if s.preamp_auto:                                      # 켠 것에 맞춰 다시 계산됨 (mode_curve)
        s.preamp_db, s.preamp_dev = 0.0, {}
    return s


def _view_text(s: Setup, live: Path, view: Path, profile_text=None) -> str:
    """그리기용 chains.txt: view 폴더에 두고 엔진으로 재도 같게 — 실제 설정 폴더(live)의 파일은 온전한 경로로."""
    for c in s.chains:
        for b, _d, _e in walk(c.blocks):
            it = next((i for i in engine_ctl.list_imported_all(live) if i.name == b.params.get("name")), None) if b.kind == "preset" else None
            if it is not None:
                b.kind, b.params = "text", {"text": f'Include: "{it.main}"', "ch": b.params.get("ch", "")}

    def fix(line: str) -> str:
        m = _FILE_RE.search(line)
        return line if m is None or (view / m.group(1).strip('"')).exists() else _rebase(line, str(live) + "\\")
    return "\n".join(fix(ln) for ln in build_text(s, view, profile_text)[0].splitlines()) + "\n"


def ripples(setup: Setup, chain: Chain) -> bool:
    """이 장치에 걸리는 것 가운데 곡선이 잔물결처럼 삐죽한 것(방 보정 컨볼루션 · 리버브)이 켜져 있는지 → 그래프를 부드럽게."""
    on = [c for c in (setup.main_chain(), chain) if c.enabled]
    return any(b.kind in ("convolution", "reverb", "room") for c in on for b in leaves(c.blocks, True))


def smooth(db, n: int = 17):
    """그래프용: 파워로 평균해서 부드럽게 (GRID 17점 = 약 1/3 옥타브, 9점 = 1/6)."""
    import numpy as np
    p = np.pad(10 ** (np.asarray(db, float) / 10), n // 2, mode="edge")
    return 10 * np.log10(np.convolve(p, np.ones(n) / n, "valid"))


def mode_curve(s: Setup, device: str, live: Path, view: Path, live_text: str = "", profile_text=None,
               channels: dict | None = None) -> tuple[dict, str]:
    """with_mode 로 만든 설정의 EQ 곡선 ({L, R}, 못 넣은 것 설명). 필터만이면 바로, VST · 컨볼루션 등이 있으면 엔진으로 잼. 실제 설정은 안 건드림."""
    from . import apo_response as ar
    from .fr import GRID
    if s.preamp_auto:
        set_auto_preamp(s, live, lambda: live_text, profile_text, channels)
    c = s.chain_for(device) or s.main_chain()
    r = chain_response(s, c, GRID, live, lambda: live_text, profile_text)
    out, need = {k: r.db[k] for k in ("L", "R")}, [x for x in dict.fromkeys(r.skipped) if x != STEMS_SKIP]
    if need and engine_ctl.check_exe() is not None:
        view.mkdir(parents=True, exist_ok=True)
        (view / engine_ctl.PROFILE_FILE).write_text(live_text, "utf-8")
        (view / "mode.txt").write_text(_view_text(s, live, view, profile_text), "utf-8")
        db, _msg = ar.engine_response(view / "mode.txt", GRID, device, (channels or {}).get(device.lower()) or 2)
        if db is not None:
            out = {"L": db["L"], "R": db.get("R", db["L"])}
            if ripples(s, c) or any(b.kind == "vst" for _c, b in s.blocks(enabled_only=True)):
                out = {k: smooth(v) for k, v in out.items()}       # 작은 카드에서는 큰 모양만
            return out, ""
    return out, ("곡선에 없는 것: " + ", ".join(need)) if need else ""


# ---------- 블록 옮기기 (끌어서 놓기) ----------
def find_parent(chain: Chain, b: Block) -> tuple[list, Block | None]:
    """b 가 들어 있는 목록과 그 그룹 (맨 위면 None). 그룹 안 그룹도 찾음."""
    def rec(lst, g):
        for x in lst:
            if x is b:
                return lst, g
            if x.kind == "group":
                r = rec(x.children, x)
                if r is not None:
                    return r
        return None
    r = rec(chain.blocks, None)
    if r is None:
        raise ValueError("block not in chain")
    return r


def contains(group: Block, b: Block) -> bool:
    """b 가 group 안 어딘가에 (몇 단계 아래든) 있는지."""
    return any(x is b for x, _d, _e in walk(group.children))


def move_to(chain: Chain, b: Block, group: Block | None, index: int) -> bool:
    """b 를 group(없으면 맨 위) 의 index 자리로. 그룹 안에 그룹도 됨 (자기 자신 · 자기 안으로는 안 됨). 옮겼으면 True."""
    if group is not None and (group is b or (b.kind == "group" and contains(b, group))):
        return False
    src, _g = find_parent(chain, b)
    dst = chain.blocks if group is None else group.children
    i = next(k for k, x in enumerate(src) if x is b)
    if src is dst and index in (i, i + 1):
        return False
    src.pop(i)
    if src is dst and index > i:
        index -= 1
    dst.insert(max(0, min(index, len(dst))), b)
    return True


def move_many(chain: Chain, blocks: list[Block], group: Block | None, index: int) -> bool:
    """여러 블록을 한꺼번에 group(없으면 맨 위) 의 index 자리로 (준 순서대로 나란히). 하나라도 못 들어가면 안 옮김."""
    if not blocks or any(group is not None and (group is b or contains(b, group)) for b in blocks):
        return False
    dst = chain.blocks if group is None else group.children
    ids = {id(b) for b in blocks}
    ref = next((x for x in dst[index:] if id(x) not in ids), None)        # 이 블록 앞에 (없으면 맨 끝)
    before = [id(x) for x in dst]
    for b in blocks:
        src, _g = find_parent(chain, b)
        src.pop(next(k for k, x in enumerate(src) if x is b))
    pos = len(dst) if ref is None else next(k for k, x in enumerate(dst) if x is ref)
    dst[pos:pos] = blocks
    return [id(x) for x in dst] != before


# ---------- 가져온 프리셋 → 블록 (그룹 안에 줄마다) ----------
_LINE = re.compile(r"^\s*([A-Za-z]+\d*)\s*(?:\s[^:]*)?:\s*(.*?)\s*$")
_NUM = r"(-?(?:\d+\.?\d*|\.\d+))"             # 1.2.3 같은 것은 안 맞음 → 그 줄은 '직접 쓰기'로 (엔진이 읽는 대로)
_F_GAIN = re.compile(rf"^(ON|OFF)\s+(PK|PEQ|Modal|LSC|HSC)\s+Fc\s+{_NUM}\s*Hz\s+Gain\s+{_NUM}\s*dB\s+Q\s+{_NUM}$", re.I)
_F_Q = re.compile(rf"^(ON|OFF)\s+(LPQ|HPQ|BP|NO|AP)\s+Fc\s+{_NUM}\s*Hz\s+Q\s+{_NUM}$", re.I)
_F_AP1 = re.compile(rf"^(ON|OFF)\s+AP\s+Fc\s+{_NUM}\s*Hz\s+Order\s+1$", re.I)
_FILE_RE = re.compile(r'("[^"]+\.(?:wav|txt|vst3|dll)"|[^\s"=+*;]+\.(?:wav|txt|vst3|dll))', re.I)


def _rebase(line: str, prefix: str) -> str:
    """직접 쓰기로 옮기는 줄의 상대 파일 경로 → 설정 폴더 기준 (chains.txt 에서 읽으니까)."""
    def fix(m):
        tok = m.group(1)
        q = tok.startswith('"')
        path = tok.strip('"')
        if re.match(r"^[A-Za-z]:[\\/]|^[\\/]", path):
            return tok
        new = prefix + path.replace("/", "\\")
        return f'"{new}"' if q or " " in new else new
    return _FILE_RE.sub(fix, line)


def _loudness_from(arg: str, ch: str) -> Block | None:
    """EqualizerAPO 의 라우드니스 줄 → 블록. 거기서 ReferenceLevel 은 '청취 위치가 75 dB 가 되는 Windows 볼륨(dB)'.
    우리가 쓴 줄(40 이상 = 음압)이나 ReferenceOffset 이 있는 줄은 None (그대로 엔진이 읽음)."""
    w = arg.split()
    try:
        d = {w[i].lower(): float(w[i + 1]) for i in range(0, len(w) - 1, 2)}
    except ValueError:
        return None
    if d.get("referencelevel", 99) >= 40 or d.get("referenceoffset", 0) != 0 or set(d) - {
            "state", "referencelevel", "referenceoffset", "attenuation"}:
        return None
    b = Block.new("loudness", ref_db=d["referencelevel"], phon=75.0,
                  amount=int(round(100 * min(1.0, max(0.0, d.get("attenuation", 1.0))))), ch=ch)
    b.enabled = d.get("state", 1) != 0
    return b


def expand_preset(text: str, prefix: str) -> list[Block] | None:
    """EqualizerAPO txt → 블록 목록 (소리는 그대로). prefix = 설정 폴더에서 그 프리셋 폴더까지 (예: 'imported\\x\\').
    필터 · 프리앰프 · 지연(ms) · 채널 섞기 · 그래픽 EQ · 컨볼루션 은 블록으로, 나머지(If · Include · VST …)는
    그 자리에 '직접 쓰기'로. Device:/Stage: 가 있거나 If 안에서 채널을 바꾸면 펼치지 않음 (None)."""
    out: list[Block] = []
    ch = ""
    pending_text: list[str] = []
    depth = 0

    def flush_text():
        if pending_text:
            out.append(Block.new("text", text="\n".join(pending_text), ch=ch))
            pending_text.clear()

    def last(kind):
        return out[-1] if out and out[-1].kind == kind and out[-1].params.get("ch", "") == ch and not pending_text else None

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _LINE.match(line)
        if not m:
            continue                                   # 명령이 아닌 줄 (엔진도 건너뜀)
        cmd, arg = m.group(1), m.group(2)
        low = cmd.lower()
        if low in ("device", "stage"):
            return None
        if low in ("if", "elseif", "else", "endif") or depth:
            if low == "if":
                depth += 1
            if low == "channel":
                return None
            pending_text.append(_rebase(line, prefix))
            if low == "endif":
                depth -= 1
            continue
        if low == "channel":
            if not arg.split():                          # 'Channel:' 만 = 아무 채널도 안 고름 → 블록으로 못 나타냄
                return None
            flush_text()
            ch = _ch_text(arg)
            continue
        if low == "preamp":
            mm = re.match(rf"^{_NUM}\s*dB$", arg, re.I)
            if mm:
                flush_text()
                b = last("basic") or Block.new("basic", items=[], ch=ch)
                if not any(x is b for x in out):
                    out.append(b)
                b.params["items"].append(new_item("preamp", db=float(mm.group(1))))
                continue
        if low.startswith("filter"):
            g, q, a1 = _F_GAIN.match(arg), _F_Q.match(arg), _F_AP1.match(arg)
            f = None
            if g:
                t = {"PEQ": "PK", "MODAL": "PK"}.get(g.group(2).upper(), g.group(2).upper())
                f = new_filter(on=g.group(1).upper() == "ON", type=t, fc=float(g.group(3)), gain=float(g.group(4)),
                               q=float(g.group(5)))
            elif q:
                t = {"LPQ": "LP", "HPQ": "HP"}.get(q.group(2).upper(), q.group(2).upper())
                f = new_filter(on=q.group(1).upper() == "ON", type=t, fc=float(q.group(3)), q=float(q.group(4)), slope="12")
            elif a1:
                f = new_filter(on=a1.group(1).upper() == "ON", type="AP1", fc=float(a1.group(2)))
            if f is not None:
                flush_text()
                b = last("peq") or Block.new("peq", filters=[], ch=ch)
                if not any(x is b for x in out):
                    out.append(b)
                b.params["filters"].append(f)
                continue
        if low == "delay":
            mm = re.match(rf"^{_NUM}\s*ms$", arg, re.I)
            if mm:
                flush_text()
                b = last("basic") or Block.new("basic", items=[], ch=ch)
                if not any(x is b for x in out):
                    out.append(b)
                b.params["items"].append(new_item("delay", ms=float(mm.group(1)), ch=""))
                continue
        if low == "copy":
            flush_text()
            b = last("basic") or Block.new("basic", items=[], ch=ch)
            if not any(x is b for x in out):
                out.append(b)
            b.params["items"].append(new_item("copy", expr=arg))
            continue
        if low == "graphiceq":
            pts = []
            try:
                for part in arg.split(";"):
                    if part.strip():
                        a, b_ = part.split()
                        pts.append([float(a), float(b_)])
            except ValueError:
                pts = []
            if pts:
                flush_text()
                out.append(Block.new("geq", points=pts, ch=ch))
                continue
        if low == "loudnesscorrection":
            b = _loudness_from(arg, ch)
            if b is not None:
                flush_text()
                out.append(b)
                continue
        if low == "convolution":
            path = arg.strip().strip('"')
            if path.lower().endswith(".wav"):
                flush_text()
                rel = path if re.match(r"^[A-Za-z]:[\\/]|^[\\/]", path) else prefix + path.replace("/", "\\")
                out.append(Block.new("convolution", file=rel, ch=ch))
                continue
        pending_text.append(_rebase(line, prefix))
    flush_text()
    return out
