"""
메인 그래프에서 필터 점 끌기: 고른 블록이 PEQ · Auto EQ · 개인화 프로필이면 필터마다 점을 그래프에 올림.

- 점 위치 = (주파수, 게인). 게인이 없는 종류(로우컷 · 노치 …)는 0 dB 줄 위에서 좌우로만.
- 끌기 = 주파수 · 게인, 점 위에서 휠 = Q, 빈 곳 두 번 누르기 = 피크 추가, 오른쪽 클릭 = 끄기 · 빼기.
- 값은 블록 설정의 표(PeqEditor)와 같은 목록을 고치므로 저장 · 되돌리기도 표에서 고친 것과 같음.
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QMenu

from ..core import chains
from . import theme


def hz_text(f: float) -> str:
    return f"{f / 1000:.2f} kHz" if f >= 1000 else f"{f:.0f} Hz"


class GraphPoints:
    CURVE = "지금 고른 블록만 따로 (점을 끌어 고치기)"
    COLOR = "PICK"                                      # 그 선의 색 (theme 의 이름)
    LIVE_MS = 200                                       # 끄는 동안 소리에 보내는 간격

    def __init__(self, win, plot):
        self.win, self.plot = win, plot
        self.dragging = False
        # EQ 선 − 고른 블록 곡선 = 다른 블록 · 프리앰프가 더하는 양 (주파수마다, dB). 있으면 고른 블록 선은 안 그리고
        # 점을 EQ 선 위에 올림 (점 높이 = 게인 + 그 주파수의 이 값). None = 좌우 EQ 가 달라서 고른 블록 선을 따로 그림.
        self.rest = None
        self._last = None                               # 마지막으로 그린 고른 블록 곡선
        self.soon = QTimer(win)                         # 블록을 바꿔 고른 뒤 (표를 채우고 나서) 다시 그리기
        self.soon.setSingleShot(True)
        self.soon.setInterval(0)
        self.soon.timeout.connect(self.draw)
        self._live = QTimer(win)
        self._live.setSingleShot(True)
        self._live.setInterval(self.LIVE_MS)
        self._live.timeout.connect(self._send_live)

    def editor(self):
        """고른 블록의 필터 표. 점으로 고칠 수 없는 블록이면 None."""
        w = self.win
        b = w._block()
        if b is None or w._multi:
            return None
        if b.kind == "peq":
            return w.ed_peq if w.ed_peq.block is b else None
        if b.kind == "profile" and w._ae_rows_key is not None and w._ae_rows_key[0] == b.id and b.params.get("ae") != {}:
            return w.ed_ae_flt if w._block_state(b) is not None else None
        return None

    def filters(self) -> list:
        ed = self.editor()
        return ed.filters if ed is not None else []

    @staticmethod
    def _y(f: dict) -> float:
        return float(f.get("gain", 0)) if f.get("type", "PK") in chains.GAIN_TYPES else 0.0

    def _shift(self, hz: float) -> float:
        if self.rest is None:
            return 0.0
        from ..core.fr import GRID
        return float(np.interp(np.log10(max(hz, 1.0)), np.log10(GRID), self.rest))

    def merge_with(self, eq):
        """EQ 선(한쪽, 좌우가 다르면 None)을 받아 점을 그 위에 올리고 다시 그림. 끄는 중에는 그대로 (점이 튀지 않게)."""
        if self.dragging:
            return
        rest = None
        if eq is not None and self._last is not None and self.editor() is not None and len(eq) == len(self._last):
            rest = np.asarray(eq, float) - self._last
        same = (rest is None) == (self.rest is None) and (rest is None or np.allclose(rest, self.rest, atol=1e-3))
        self.rest = rest
        if not same:
            self.draw()

    # ---------- PointEditViewBox 가 부름 ----------
    def points_xy(self) -> list[tuple[float, float]]:
        return [(float(np.log10(max(10.0, float(f.get("fc", 1000))))), self._y(f) + self._shift(float(f.get("fc", 1000))))
                for f in self.filters()]

    def on_drag(self, i: int, hz: float, db: float, finish: bool = False):
        ed = self.editor()
        if ed is None or not 0 <= i < len(ed.filters):
            self.dragging = False
            return
        f = ed.filters[i]
        hz = float(np.clip(hz, 20, 20000))
        kw = {"fc": round(hz, 1) if hz < 200 else float(round(hz))}
        if f.get("type", "PK") in chains.GAIN_TYPES:
            kw["gain"] = round(float(np.clip(db - self._shift(hz), -30, 30)), 1)
        ed.set_values(i, **kw)
        self.dragging = not finish
        self.draw()
        if finish:
            self._live.stop()
            self.plot.set_tip(None)
            ed.on_change("")
            return
        self.plot.set_tip(hz_text(kw["fc"]) + (f"  {kw['gain']:+.1f} dB" if "gain" in kw else ""), kw["fc"],
                          self._y(f) + self._shift(kw["fc"]))
        if not self._live.isActive():
            self._live.start()

    def _send_live(self):
        """끄는 중에도 들리게 (되돌리기에는 놓을 때 한 번만 남음 — 창의 _remember 가 dragging 을 봄)."""
        ed = self.editor()
        if self.dragging and ed is not None:
            ed.on_change("")
            if self.win.info.installed:
                self.win.apply(quiet=True)

    def on_add_at(self, hz: float, db: float):
        ed = self.editor()
        if ed is not None:
            ed.add_filter(fc=float(round(np.clip(hz, 20, 20000))), gain=round(float(np.clip(db - self._shift(hz), -30, 30)), 1))

    def on_wheel(self, i: int, steps: float):
        ed = self.editor()
        if ed is None or not 0 <= i < len(ed.filters) or ed.filters[i].get("type", "PK") not in chains.Q_TYPES:
            return
        q = float(np.clip(float(ed.filters[i].get("q", 1)) * 1.12 ** steps, 0.1, 20))
        ed.set_values(i, q=round(q, 2 if q < 10 else 1))
        self.draw()
        ed.on_change("")

    def on_menu(self, i: int | None, hz: float, screen_pos):
        ed = self.editor()
        if ed is None:
            return
        m = QMenu(self.win)
        if i is None:
            m.addAction(f"여기에 필터 추가 ({hz_text(hz)})", lambda: self.on_add_at(hz, 0.0))
        else:
            f = ed.filters[i]
            on = bool(f.get("on", True))
            m.addAction("끄기" if on else "켜기", lambda: (ed.set_values(i, on=not on), ed.on_change("")))
            m.addAction(f"빼기 ({chains.filter_label(f)})",
                        lambda: ed.remove_filter(i))
        m.exec(screen_pos)

    # ---------- 그리기 ----------
    def draw(self):
        fs = self.filters()
        p = self.plot
        ed = self if self.editor() is not None else None
        if p.plotItem.vb.editor is not ed:
            p.set_point_editor(ed)
        on = [f for f in fs if f.get("on", True)]
        off = [f for f in fs if not f.get("on", True)]
        if ed is None:
            self.rest = None
        self._last = (self._curve(on) if on else self._flat()) if ed is not None else None
        if self.rest is not None and self._last is not None:
            p.set_curve("edit", None, theme.BLUE)        # EQ 선만 (끄는 동안에도 EQ 선이 따라 움직임)
            p.set_curve("eq", self._last + self.rest, theme.ACCENT, 2.6, name="EQ", fill=True)
        else:
            p.set_curve("edit", self._last if on and ed is not None else None, getattr(theme, self.COLOR), 1.6, name=self.CURVE)
        dot = theme.BLUE if self.rest is not None else getattr(theme, self.COLOR)      # 점은 올라가 있는 선에 맞춤
        for key, lst, color in (("pts", on, dot), ("pts_off", off, theme.TEXT_OFF)):
            hz = [float(f.get("fc", 1000)) for f in lst]
            p.set_markers(key, hz, [self._y(f) + self._shift(h) for f, h in zip(lst, hz)], color)

    @staticmethod
    def _flat():
        from ..core.fr import GRID
        return np.zeros(len(GRID))

    @staticmethod
    def _curve(fs: list):
        from pathlib import Path
        from ..core.fr import GRID
        s = chains.Setup()
        c = s.main_chain()
        c.blocks.append(chains.Block.new("peq", filters=[{**f, "ch": ""} for f in fs]))
        return chains.chain_response(s, c, GRID, Path("."), master=False).db["L"]
