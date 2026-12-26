"""
모드에 정하는 단축키: "Ctrl+Shift+F5" 같은 글 ↔ Windows 의 (누르고 있을 키, 가상 키). Qt 없음.
다른 프로그램에서 쓰는 키를 뺏지 않게, 흔히 쓰는 짧은 조합은 받지 않음 (problem).
"""
from __future__ import annotations

ALT, CTRL, SHIFT = 0x1, 0x2, 0x4                    # RegisterHotKey 의 MOD_*
MODS = ((CTRL, "Ctrl"), (ALT, "Alt"), (SHIFT, "Shift"))
F1, F12, F24 = 0x70, 0x7B, 0x87
KEYS = {**{c: chr(c) for c in (*range(0x30, 0x3A), *range(0x41, 0x5B))}, **{0x60 + i: f"Num{i}" for i in range(10)},
        **{F1 + i: f"F{i + 1}" for i in range(24)},
        0x20: "Space", 0x21: "PageUp", 0x22: "PageDown", 0x23: "End", 0x24: "Home", 0x25: "←", 0x26: "↑", 0x27: "→", 0x28: "↓", 0x2D: "Insert",
        0xBA: ";", 0xBB: "=", 0xBC: ",", 0xBD: "-", 0xBE: ".", 0xBF: "/", 0xC0: "`", 0xDB: "[", 0xDC: "\\", 0xDD: "]", 0xDE: "'"}
VKS = {v: k for k, v in KEYS.items()}
FIXED = {"Ctrl+Alt+E": "전역 EQ 켜기/끄기", "Ctrl+Alt+V": "VST/DSP 바이패스", "Ctrl+Alt+P": "프로필 돌리기"}


def text(mods: int, vk: int) -> str:
    """모르는 키면 빈 글."""
    return "+".join([n for m, n in MODS if mods & m] + [KEYS[vk]]) if vk in KEYS else ""


def parse(s: str) -> tuple[int, int] | None:
    *mods, key = str(s or "").split("+")
    names = {n: m for m, n in MODS}
    if key not in VKS or any(m not in names for m in mods):
        return None
    return sum({names[m] for m in mods}), VKS[key]


def clean(s) -> str:
    """저장된 글 → 쓸 수 있는 단축키 (아니면 빈 글)."""
    got = parse(s) if isinstance(s, str) else None
    return text(*got) if got and not problem(*got) else ""


def problem(mods: int, vk: int) -> str:
    """못 쓰는 조합이면 이유 (화면에 그대로 보임), 괜찮으면 빈 글."""
    name = text(mods, vk)
    if not name:
        return "이 키는 쓸 수 없어요."
    if name in FIXED:
        return f"딸깍EQ 의 '{FIXED[name]}' 단축키예요."
    if name == "Alt+F4":
        return "창을 닫는 키라서 쓸 수 없어요."
    if F12 < vk <= F24:
        return ""
    if F1 <= vk <= F12:
        return "" if mods else "F1~F12 는 Ctrl · Alt · Shift 와 같이 눌러 주세요."
    if bin(mods).count("1") < 2:
        return "Ctrl · Alt · Shift 가운데 두 개와 같이 눌러 주세요 (예: Ctrl+Shift+1)."
    return ""
