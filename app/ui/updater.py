"""
업데이트 버튼 · 알림 (상단 바). 네트워크·받기는 백그라운드 스레드, 결과는 타이머로 받아 화면에서 처리.

- 시작하고 몇 초 뒤 조용히 확인 (exe 로 실행할 때만): 새 버전이면 버튼이 '⬆ vX 업데이트'로 바뀌고 한 번 물어봄.
  '아니요'면 그 버전은 시작할 때 다시 묻지 않음 (버튼으로는 언제든)
- 버튼: 확인 → 새 버전이면 받을지 물어봄 → 받는 동안 진행률 표시 (계속 써도 됨)
  → 다 받으면 '지금 다시 시작해서 바꿀까요?' → 예: 창을 닫고(저장 안 한 프로필은 평소처럼 물어봄) 설치 파일이 바꾸고 다시 켬
- exe 가 아니거나 프로그램 폴더에 쓸 수 없으면 릴리스 페이지를 열어 줌
"""
from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QPushButton, QMessageBox

from ..core import paths
from ..core import update as upd
from . import theme

IDLE_TEXT = "업데이트 확인"
AUTO_DELAY_MS = 3000
NOTES_MAX = 600


class UpdateController:
    def __init__(self, window, button: QPushButton):
        self.w = window
        self.btn = button
        self.release: upd.Release | None = None
        self.ready: Path | None = None             # 받아 둔 설치 파일 (다시 시작하면 적용)
        self.pending_apply = False                 # 창을 닫을 때 적용
        self._workdir: Path | None = None
        self._job = None                           # (future, 완료 콜백)
        self._prog = (0, 0)
        self._cancel = False
        self.sync = False                          # 테스트: 백그라운드 없이 바로 실행
        self.engine_check = None                   # 창이 넣어 줌: 설치된 엔진이 예전 것인지 (→ '⬆ 엔진 업데이트')
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="update")
        self._timer = QTimer(window)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._poll)
        self.btn.setText(IDLE_TEXT)
        self.btn.setToolTip(f"지금 버전 v{paths.APP_VERSION} · GitHub 에 새 버전이 나왔는지 확인하고, 있으면 받아서 바꿔요 "
                            "(프로필·설정은 그대로)")
        self.btn.clicked.connect(lambda: self.on_click())

    # ---------- 백그라운드 ----------
    def _run(self, fn, done):
        if self.sync:
            fut = _Done(fn)
            done(fut)
            return
        self._job = (self._pool.submit(fn), done)
        self._timer.start()

    def _poll(self):
        if self._job is None:
            self._timer.stop()
            return
        fut, done = self._job
        if not fut.done():
            got, total = self._prog
            if total:
                self.btn.setText(f"받는 중 {100 * got // total}%")
            elif got:
                self.btn.setText(f"받는 중 {got / 1e6:.0f}MB")
            return
        self._timer.stop()
        self._job = None
        done(fut)

    @property
    def busy(self) -> bool:
        return self._job is not None

    # ---------- 버튼 모양 ----------
    def _show_idle(self):
        self.btn.setEnabled(True)
        eng = self.engine_pending()
        if self.ready is not None:
            self.btn.setText("⬆ 다시 시작해서 업데이트")
        elif self.release is not None and self.release.newer:
            self.btn.setText(f"⬆ v{self.release.version} 업데이트")
        elif eng:
            self.btn.setText("⬆ 엔진 업데이트")
        else:
            self.btn.setText(IDLE_TEXT)
        hot = self.ready is not None or (self.release is not None and self.release.newer) or eng
        # 새 버전이 있으면 옅은 로즈 바탕으로 눈에 띄게 (사이드바 아래 버튼)
        self.btn.setStyleSheet(f"background: {theme.ACCENT_SOFT}; color: {theme.ACCENT_PRESS}; font-weight: 700; "
                               f"border: 1px solid {theme.ACCENT_SOFT2};" if hot else "")

    # ---------- 확인 ----------
    def auto_check_later(self):
        """시작할 때: exe 로 실행 중이고 자동 확인을 끄지 않았으면 몇 초 뒤 조용히 확인."""
        if upd.frozen() and upd.load_settings().get("auto", True):
            QTimer.singleShot(AUTO_DELAY_MS, lambda: self.check(manual=False))

    def engine_pending(self) -> bool:
        """앱은 새 버전인데 설치된 엔진은 예전 것 — 보통은 설치 파일이 같이 바꾸고, 관리자 승인을 안 했을 때만 남음."""
        return bool(self.engine_check()) if self.engine_check is not None else False

    def show_state(self):
        if not self.busy:
            self._show_idle()

    def on_click(self):
        if self.busy:
            return
        if self.ready is not None:
            self._ask_restart()
            return
        if self.engine_pending() and not (self.release is not None and self.release.newer):
            self.w.update_engine(ask=True)   # 엔진 업데이트는 창이 (관리자 승인)
            self._show_idle()
            return
        self.check(manual=True)

    def check(self, manual: bool):
        if self.busy:
            return
        self.btn.setEnabled(False)
        self.btn.setText("확인 중…")
        self._run(upd.latest_release, lambda fut: self._checked(fut, manual))

    def _checked(self, fut, manual: bool):
        try:
            rel = fut.result()
        except Exception as e:  # noqa: BLE001
            self._show_idle()
            if manual:
                QMessageBox.warning(self.w, "업데이트 확인", f"확인하지 못했어요 (인터넷 연결을 확인해 주세요).\n\n{e}")
            return
        self.release = rel
        self._show_idle()
        if rel is None or not rel.newer:
            if manual:
                QMessageBox.information(self.w, "업데이트 확인", f"최신 버전이에요 (v{paths.APP_VERSION}).")
            return
        if manual:
            self.start(rel, ask=True)
            return
        st = upd.load_settings()
        if st.get("dismissed") == rel.version:
            return                                   # 이 버전은 '나중에'를 골랐음 → 버튼 표시만
        r = QMessageBox.question(self.w, "새 버전", self._new_text(rel) + "\n\n지금 업데이트할까요?\n"
                                 "('아니요'면 이 버전은 다시 묻지 않아요. 위의 업데이트 버튼으로 언제든 할 수 있어요)")
        if r == QMessageBox.StandardButton.Yes:
            self.start(rel, ask=False)
        else:
            st["dismissed"] = rel.version
            upd.save_settings(st)

    @staticmethod
    def _new_text(rel: upd.Release) -> str:
        txt = f"새 버전 v{rel.version} 이 나왔어요 (지금 v{paths.APP_VERSION})."
        if rel.notes:
            notes = rel.notes if len(rel.notes) <= NOTES_MAX else rel.notes[:NOTES_MAX] + " …"
            txt += f"\n\n바뀐 점:\n{notes}"
        return txt

    # ---------- 받기 ----------
    def start(self, rel: upd.Release, ask: bool = True):
        ok, why = upd.can_self_update()
        if not ok or rel.asset_url is None:
            why = why or "릴리스에 받을 설치 파일이 없어요"
            r = QMessageBox.question(self.w, "업데이트", f"자동으로 바꿀 수 없어요: {why}\n\n릴리스 페이지를 열까요?")
            if r == QMessageBox.StandardButton.Yes:
                self._open_page(rel.page_url)
            return
        if ask:
            size = f" (약 {rel.asset_size / 1e6:.0f}MB)" if rel.asset_size else ""
            r = QMessageBox.question(self.w, "업데이트", self._new_text(rel) + f"\n\n받을까요?{size} "
                                     "받는 동안 계속 쓸 수 있고, 다 받으면 다시 시작할지 물어봐요.")
            if r != QMessageBox.StandardButton.Yes:
                return
        self._cleanup_work()
        self._workdir = upd.new_workdir()
        self._prog = (0, rel.asset_size)
        self._cancel = False
        self.btn.setEnabled(False)
        self.btn.setText("받는 중…")
        work = self._workdir

        def job():
            f = upd.download(rel.asset_url, work / rel.asset_name, progress=self._set_prog, cancel=lambda: self._cancel)
            return upd.check_setup(f, rel)
        self._run(job, self._downloaded)

    def _set_prog(self, got: int, total: int):
        self._prog = (got, total)

    def _downloaded(self, fut):
        try:
            self.ready = fut.result()
        except Exception as e:  # noqa: BLE001
            self.ready = None
            self._cleanup_work()
            self._show_idle()
            QMessageBox.warning(self.w, "업데이트", f"받지 못했어요.\n\n{e}\n\n릴리스 페이지에서 직접 받을 수도 있어요: {upd.RELEASES_PAGE}")
            return
        self._show_idle()
        self._ask_restart()

    def _ask_restart(self):
        v = f"v{self.release.version}" if self.release else "새 버전"
        r = QMessageBox.question(self.w, "업데이트", f"{v} 을 다 받았어요. 지금 프로그램을 다시 시작해서 바꿀까요?\n"
                                 "엔진도 바뀐 버전이면 같이 바꿔요 (관리자 확인 창이 한 번 뜨고 소리가 1~2초 끊겨요).\n"
                                 "(저장 안 한 프로필이 있으면 먼저 물어봐요. '아니요'면 나중에 버튼으로 할 수 있어요)")
        if r == QMessageBox.StandardButton.Yes:
            self.pending_apply = True
            tray = getattr(self.w, "tray", None)
            if tray is not None:
                tray.quitting = True                 # 트레이로 숨기지 말고 정말 닫기
            self.w.close()                           # closeEvent 가 apply_on_close() 를 부름
            if self.pending_apply and self.w.isVisible():
                self.pending_apply = False           # 닫기를 취소함

    def apply_on_close(self) -> bool:
        """창이 실제로 닫힐 때(closeEvent 끝): 새 버전 적용을 띄움. 띄웠으면 True."""
        if not self.pending_apply or self.ready is None:
            return False
        try:
            upd.launch_setup(self.ready)
            return True
        except Exception as e:  # noqa: BLE001
            self.pending_apply = False
            QMessageBox.warning(self.w, "업데이트", f"새 버전을 실행하지 못했어요.\n\n{e}")
            return False

    # ---------- 기타 ----------
    def _cleanup_work(self):
        if self._workdir is not None:
            shutil.rmtree(self._workdir, ignore_errors=True)
            self._workdir = None

    @staticmethod
    def _open_page(url: str):
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices
        QDesktopServices.openUrl(QUrl(url))

    def shutdown(self):
        """창을 닫을 때: 받는 중이면 멈추고, 적용하지 않을 임시 폴더는 지움."""
        self._cancel = True
        self._pool.shutdown(wait=False, cancel_futures=True)
        if not self.pending_apply:
            self._cleanup_work()


class _Done:
    """sync 모드용: 바로 실행한 결과를 future 처럼."""

    def __init__(self, fn):
        try:
            self._r, self._e = fn(), None
        except Exception as e:  # noqa: BLE001
            self._r, self._e = None, e

    def done(self) -> bool:
        return True

    def result(self):
        if self._e is not None:
            raise self._e
        return self._r
