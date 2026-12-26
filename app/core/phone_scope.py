"""
전역 적용(PC 엔진)에 걸린 것 중 폰으로 갈 수 있는 것 / PC 에서만 되는 것 나누기.

폰 앱(DDALKKAK_EQ_Android)이 하는 것: 프로필 PEQ(+좌우)·컨볼루션 IR, 앱에 내장된 크로스피드·리버브.
못 하는 것: VST 플러그인, 채널 섞기(Copy)·여러 채널 컨볼루션, 방 보정 등.
가져온 EqualizerAPO 프리셋은 줄을 보고 판단: PK/셸프 필터와 프리앰프뿐이면 '프로필로 옮기면 폰에도'.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from . import engine_ctl

PHONE = "phone"            # 묶음으로 폰에 감
BUILTIN = "builtin"        # 폰 앱에 같은 기능이 내장 (앱에서 따로 켬)
CONVERTIBLE = "convertible"  # 지금은 PC 만, 프로필로 옮기면 폰에도
PC_ONLY = "pc"

_CMD = re.compile(r"^\s*([A-Za-z]+)(?:\s+[^:]*)?:\s*(.*?)\s*$")
_PEQ_TYPES = {"PK", "PEQ", "LS", "HS", "LSC", "HSC", "LS 6DB", "HS 6DB"}
_WHY = {
    "Convolution": "컨볼루션", "MultiConvolution": "여러 채널 컨볼루션", "VSTPlugin": "VST 플러그인",
    "Copy": "채널 섞기(Copy)", "GraphicEQ": "그래픽 EQ", "Delay": "지연",
    "LoudnessCorrection": "라우드니스 보정", "Filter": "PK·셸프가 아닌 필터",
}

_OTHER_APO = {"FilterCurve", "SubwooferRouting", "Hilbert", "Velvet", "Dither", "Send", "NewChannel", "Expression"}


@dataclass
class Block:
    kind: str          # profile · crossfeed · preset · vst · 그 밖의 체인 블록 · chain
    name: str
    where: str         # PHONE · BUILTIN · CONVERTIBLE · PC_ONLY
    why: str = ""


def classify_preset_text(text: str) -> tuple[str, str]:
    """(where, why). Include 는 따라가지 않음 (따로 가져온 파일도 목록에 있음)."""
    reasons: list[str] = []
    for line in text.splitlines():
        m = _CMD.match(line)
        if not m or line.lstrip().startswith("#"):
            continue
        cmd, params = m.group(1), m.group(2)
        if cmd in ("Preamp", "Device", "Stage", "Include", "Eval", "If", "ElseIf", "Else", "EndIf", "Caption"):
            continue
        if cmd == "Channel":
            chans = {c.upper() for c in params.split()}
            if chans <= {"L", "R", "ALL", "1", "2"}:
                continue
            reasons.append("L/R 말고 다른 채널")
            continue
        if cmd == "Filter" or (cmd.startswith("Filter") and cmd[6:].isdigit()):
            p = params.split()
            if p and p[0].upper() == "OFF":
                continue
            ftype = " ".join(p[1:3]).upper() if len(p) > 2 and p[2].upper() == "6DB" else (p[1].upper() if len(p) > 1 else "")
            if ftype in _PEQ_TYPES or ftype == "NONE":       # 'ON None' = 아무것도 안 하는 칸
                continue
            reasons.append(_WHY["Filter"])
            continue
        if cmd in _WHY or cmd in _OTHER_APO:
            reasons.append(_WHY.get(cmd, cmd))
        # 그 밖의 'Xxx: …' 줄은 EqualizerAPO 명령이 아님 (설명 글 등) — 엔진도 건너뜀
    if not reasons and not apo_peq_filters(text):
        return PC_ONLY, "옮길 PK·셸프 필터가 없어요"
    if not reasons:
        return CONVERTIBLE, "PK·셸프 필터만 있어요 — 프로필로 불러오면 폰에도 보낼 수 있어요"
    uniq = list(dict.fromkeys(reasons))
    return PC_ONLY, ", ".join(uniq[:4]) + (" 등" if len(uniq) > 4 else "")


PC_KIND_WHY = {
    "vst": "VST 플러그인", "convolution": "컨볼루션", "channel": "채널 고르기", "room": "방 보정 — 스피커용", "text": "직접 쓴 줄",
    "peq": "PEQ 블록 — 폰에는 Auto EQ · 개인화만 가요", "basic": "기본 조정 (프리앰프 · 지연 · 채널 섞기)",
    "geq": "그래픽 EQ", "loudness": "라우드니스 보정 — Windows 볼륨을 따라감",
    "vital": "딸깍 인핸서 — PC 엔진에서만", "deepbass": "딥 베이스 — PC 엔진에서만", "virtualbass": "가상 저음 — PC 엔진에서만", "tube": "딸깍 진공관 — PC 엔진에서만",
    "deesser": "디에서 — PC 엔진에서만", "level": "자동 노멀라이즈 — PC 엔진에서만",
}


def engine_blocks(info=None, state=None) -> list[Block]:
    """'모든 장치' 체인에 켜져 있는 블록들 (장치 체인은 그 장치에서만 → PC 에서만). 엔진이 없으면 프로필(·크로스피드)만."""
    from . import chains
    out: list[Block] = []
    try:
        setup = chains.load(info) if engine_ctl.config_path(info).parent.is_dir() else None
    except Exception:  # noqa: BLE001
        setup = None
    on = setup.enabled if setup is not None else True
    pname = getattr(state, "profile_name", "") or "지금 프로필"
    main = setup.main_chain() if setup is not None else None
    blocks = chains.leaves(main.blocks, enabled_only=True) if main is not None and main.enabled else []
    has_profile = setup is None or any(b.kind == "profile" for b in blocks)
    if state is not None or has_profile or not blocks:
        out.append(Block("profile", pname, PHONE, "Auto EQ · 개인화 · 좌우 (PEQ · 컨볼루션 IR)" + ("" if on else " (PC 전역 EQ 는 꺼짐)")))
    try:
        sp = state.spatial_model() if state is not None and hasattr(state, "spatial_model") else None
    except Exception:  # noqa: BLE001
        sp = None
    if sp or (setup is not None and on and any(b.kind in ("crossfeed", "reverb") for b in blocks)):
        out.append(Block("crossfeed", "크로스피드 · 리버브", BUILTIN, "폰 앱 홈에서 따로 켜요"))
    if setup is None or not on:
        return out
    if setup.stems_for(main):
        out.append(Block("stems", "스템 EQ", PC_ONLY, "그래픽 카드로 소리를 나눠요"))
    folder = engine_ctl.config_path(info).parent
    imported = {p.name: p for p in engine_ctl.list_imported_all(folder)}
    for b in blocks:
        if b.kind == "profile":
            name = b.params.get("profile") or ""
            if name and name != pname:
                out.append(Block("profile", name, PC_ONLY, "개인화 프로필 — 개인화 창에서 열어 '내보내기'에서 폰으로 보내요"))
        elif b.kind == "preset":
            p = imported.get(b.params.get("name", ""))
            if p is None:
                continue
            try:
                where, why = classify_preset_text(engine_ctl._decode(p.main.read_bytes()))
            except OSError:
                where, why = PC_ONLY, "파일을 못 읽음"
            out.append(Block("preset", p.name, where, why))
        elif chains.bypassed(setup, b.kind):
            continue
        elif b.kind == "vst":
            out.append(Block("vst", b.params.get("name", "VST"), PC_ONLY, f"{b.params.get('kind') or 'VST'} 플러그인"))
        elif b.kind in ("crossfeed", "reverb"):
            continue                                     # 위의 '폰 앱에 내장' 한 줄
        elif b.kind in ("preamp", "filter"):
            out.append(Block(b.kind, b.label(), PC_ONLY, "폰에는 Auto EQ · 개인화만 가요"))
        else:
            out.append(Block(b.kind, b.label(), PC_ONLY, PC_KIND_WHY.get(b.kind, "")))
    for c in setup.chains:
        if c.device and c.enabled and chains.leaves(c.blocks, enabled_only=True):
            out.append(Block("chain", f"{c.name} 블록", PC_ONLY, "그 장치에서만"))
    return out


def info_payload(blocks: list[Block]) -> list[dict]:
    """/v1/info 의 'scope' (가산적 — 모르는 앱은 무시)."""
    return [asdict(b) for b in blocks]


def summary_text(blocks: list[Block]) -> str:
    """창에 보일 몇 줄."""
    groups = ((PHONE, "📱 폰으로 가요"), (BUILTIN, "📱 폰 앱에 내장"), (CONVERTIBLE, "↪ 프로필로 옮기면 폰에도"),
              (PC_ONLY, "🖥 PC 에서만"))
    lines = []
    for where, title in groups:
        items = [b for b in blocks if b.where == where]
        if items:
            lines.append(title + ": " + " · ".join(f"{b.name} ({b.why})" if b.why else b.name for b in items))
    return "\n".join(lines)


_FILTER = re.compile(r"^\s*Filter\s*\d*\s*:\s*ON\s+(PK|PEQ|LSC|HSC|LS|HS)\s+Fc\s+([\d.]+)\s*Hz\s+Gain\s+(-?[\d.]+)\s*dB"
                     r"(?:\s+Q\s+([\d.]+))?", re.I)


def apo_peq_filters(text: str) -> list[dict]:
    """PK·셸프 Filter 줄 → [{type, fc, gain, q}] (LS/HS 는 Q 0.71 셸프로). 끈 필터는 뺌."""
    out = []
    for line in text.splitlines():
        m = _FILTER.match(line)
        if not m:
            continue
        t = m.group(1).upper()
        t = {"PEQ": "PK", "LS": "LSC", "HS": "HSC"}.get(t, t)
        q = float(m.group(4)) if m.group(4) else 0.71
        out.append({"type": t, "fc": float(m.group(2)), "gain": float(m.group(3)), "q": q})
    return out


def preset_to_profile(name: str, text: str) -> str:
    """PK·셸프만 있는 EqualizerAPO 프리셋 → PC 프로필 (같은 이름이 있으면 ' (2)' …). 저장한 이름."""
    from .phone_link import _filters
    from .profile import Profile, profile_path, save_profile
    where, why = classify_preset_text(text)
    if where != CONVERTIBLE:
        raise ValueError(f"폰으로 옮길 수 없는 프리셋이에요: {why}")
    filters = apo_peq_filters(text)
    if not filters:
        raise ValueError("옮길 필터가 없어요")
    base = name.strip()[:70] or "APO 프리셋"
    final, k = base, 2
    while profile_path(final).exists():
        final, k = f"{base} ({k})", k + 1
    save_profile(Profile(name=final, device_fit=_filters(filters), measurement_source="EqualizerAPO 프리셋에서"))
    return final
