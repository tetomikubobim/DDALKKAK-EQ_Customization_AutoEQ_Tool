"""
블록 목록: 마우스로 끌어서 옮기기.

- 줄 사이에 놓으면 그 자리로, 그룹 줄 한가운데에 놓으면 그룹 안(끝)으로, 그룹 밖 줄 사이에 놓으면 그룹 밖으로.
- Ctrl+클릭 = 하나씩 더 고르기/빼기, Shift+클릭 = 사이를 다 고르기. 고른 줄 하나를 끌면 고른 것이 다 같이 감.
- 그룹은 자기 안에 못 들어감. 놓을 자리는 선(사이) 또는 테두리(그룹 안)로 보여 줌.
- 목록은 창(ProcessorWindow)이 채움: rows() → [(블록, 들어 있는 목록, 깊이, 켜짐)], on_drop(블록, 그룹|None, 자리).
"""
from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, QPoint, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QApplication, QListWidget

from ..core import chains
from . import theme


class BlockList(QListWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows = lambda: []                 # 창이 바꿔 끼움
        self.on_drop = lambda b, group, index: None
        self.moving = lambda b: [b]            # b 를 끌 때 같이 가는 블록들 (여러 개 고른 경우)
        # 목록 밖(예: 오른쪽 그룹 설정 칸)에 놓기: hover_outside(블록|None, 화면 좌표) 로 표시, drop_outside 로 처리
        self.hover_outside = lambda b, gpos: None
        self.drop_outside = lambda b, gpos: None
        self._press: QPoint | None = None
        self._press_row = -1
        self._drag_row = -1
        self._target = None                    # (그룹|None, 자리, 표시: ('line', y) | ('box', 줄))
        self.setMouseTracking(True)
        self.setSelectionMode(QListWidget.SelectionMode.ExtendedSelection)

    # ---------- 고르기 ----------
    def setCurrentRow(self, row: int, *_):
        """그 줄 하나만 고름 (Ctrl 을 누르고 있어도 — Ctrl+Z 같은 단축키 때문에)."""
        super().setCurrentRow(row, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def click_row(self, row: int, mods):
        """누른 줄 고르기: 그냥 = 하나만, Ctrl = 더하기/빼기, Shift = 지금 줄부터 여기까지."""
        f = QItemSelectionModel.SelectionFlag
        if mods & Qt.KeyboardModifier.ShiftModifier and self.currentRow() >= 0:
            cur = self.currentRow()
            self.blockSignals(True)
            for i in range(self.count()):
                self.item(i).setSelected(min(cur, row) <= i <= max(cur, row))
            self.blockSignals(False)
            self.itemSelectionChanged.emit()
        elif mods & Qt.KeyboardModifier.ControlModifier:
            if not self.item(row).isSelected():
                super().setCurrentRow(row, f.Select)
                return
            rest = [i for i in range(self.count()) if i != row and self.item(i).isSelected()]
            if len(rest) == 1:
                self.setCurrentRow(rest[0])
            elif rest:                                       # 마지막 하나는 안 뺌
                self.item(row).setSelected(False)
                super().setCurrentRow(rest[-1], f.NoUpdate)
        else:
            self.setCurrentRow(row)

    # ---------- 놓을 자리 ----------
    def drop_target(self, y: int, block):
        """y(뷰포트 좌표) 에 block 을 놓으면 → (그룹|None, 자리, 표시) 또는 None (놓을 수 없는 곳).
        그룹 안 그룹도 됨 — 다만 그룹을 자기 자신이나 자기 안으로는 못 넣음."""
        rows = self.rows()
        if not rows:
            return None, 0, ("line", 0)
        mv = self.moving(block)
        owner = {id(x.children): x for x, _l, _d, _e in rows if x.kind == "group"}

        def ok(grp) -> bool:
            return grp is None or not any(grp is m or (m.kind == "group" and chains.contains(m, grp)) for m in mv)
        n = len(rows)
        for i in range(n):
            r = self.visualItemRect(self.item(i))
            if y > r.bottom() and i < n - 1:
                continue
            b, lst, depth, _eff = rows[i]
            if y > r.bottom():                                  # 맨 아래 빈 곳 → 맨 위 단계 끝
                top = [x for x, _l, d, _e in rows if d == 0]
                return None, len(top), ("line", r.bottom() + 1)
            frac = (y - r.top()) / max(1, r.height())
            g = owner.get(id(lst))                               # 이 줄이 들어 있는 그룹 (맨 위면 None)
            if b.kind == "group" and ok(b) and 0.25 <= frac <= 0.75:
                return b, len(b.children), ("box", i)            # 그룹 줄 가운데 = 그 그룹 안 끝
            if not ok(g):
                return None
            k = next(n_ for n_, x in enumerate(lst) if x is b)
            if frac < 0.5:
                return g, k, ("line", r.top())
            opened = i + 1 < n and rows[i + 1][2] == depth + 1   # 펼친 그룹 머리 아래 = 그 그룹 맨 앞
            if b.kind == "group" and opened and ok(b):
                return b, 0, ("line", r.bottom() + 1)
            return g, k + 1, ("line", r.bottom() + 1)
        return None

    # ---------- 마우스 ----------
    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self._press = e.position().toPoint()
            it = self.itemAt(self._press)
            self._press_row = self.row(it) if it is not None else -1
            if self._press_row >= 0:
                # 누를 때는 고르지 않음 — 끌지 않고 떼면 그때 고름 (끄는 동안 오른쪽 설정 칸이 그대로 남게)
                self.setFocus(Qt.FocusReason.MouseFocusReason)
            e.accept()                                # 빈 곳을 눌러도 고른 것은 그대로
            return
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        p = e.position().toPoint()
        if self._press is not None and self._press_row >= 0 and self._drag_row < 0 and \
                (p - self._press).manhattanLength() >= QApplication.startDragDistance() and \
                e.buttons() & Qt.MouseButton.LeftButton:
            self._drag_row = self._press_row
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        if self._drag_row >= 0:
            rows = self.rows()
            if 0 <= self._drag_row < len(rows):
                b = rows[self._drag_row][0]
                if self.viewport().rect().contains(p):
                    self._target = self.drop_target(p.y(), b)
                    self.hover_outside(None, None)
                else:
                    self._target = None
                    self.hover_outside(b, e.globalPosition().toPoint())
            self.viewport().update()
            return
        if self._press is not None:
            return                                    # 누른 채 조금 움직임 (아직 끌기 전) — 목록이 선택을 바꾸지 않게
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if self._drag_row >= 0:
            rows = self.rows()
            row, tgt = self._drag_row, self._target
            self._drag_row, self._press, self._press_row, self._target = -1, None, -1, None
            self.unsetCursor()
            self.viewport().update()
            self.hover_outside(None, None)
            inside = self.viewport().rect().contains(e.position().toPoint())
            if 0 <= row < len(rows):
                if inside and tgt is not None:
                    self.on_drop(rows[row][0], tgt[0], tgt[1])
                elif not inside:
                    self.drop_outside(rows[row][0], e.globalPosition().toPoint())
            e.accept()
            return
        row = self._press_row
        self._press, self._press_row = None, -1
        if e.button() == Qt.MouseButton.LeftButton and row >= 0:
            self.click_row(row, e.modifiers())            # 끌지 않고 뗌 = 고르기
            e.accept()
            return
        super().mouseReleaseEvent(e)

    def paintEvent(self, e):
        super().paintEvent(e)
        if not self.count():
            p = QPainter(self.viewport())
            p.setPen(QColor(theme.TEXT3))
            p.drawText(self.viewport().rect().adjusted(12, 0, -12, 0), int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap),
                       "아직 블록이 없어요\n아래 '+ 추가'로 넣어 보세요")
            p.end()
            return
        if self._drag_row < 0 or self._target is None:
            return
        kind, v = self._target[2]
        p = QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor(theme.ACCENT), 2.5)
        p.setPen(pen)
        if kind == "line":
            y = max(1, min(int(v), self.viewport().height() - 2))
            p.drawLine(8, y, self.viewport().width() - 8, y)
            p.setBrush(QColor(theme.ACCENT))
            p.drawEllipse(QPoint(8, y), 3, 3)
        else:
            r = self.visualItemRect(self.item(int(v))).adjusted(2, 2, -2, -2)
            p.drawRoundedRect(r, 9, 9)
        p.end()
