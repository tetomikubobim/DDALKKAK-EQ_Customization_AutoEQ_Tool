"""개발자에게 로그 보내기 · 커피 보내기 (설정 창 '개발자에게' 칸).

보내는 길: 앱 → Google Apps Script 접수 주소(tools/feedback/Code.gs) → 개발자 지메일. 앱에는 접수 주소만 있고 비밀번호 · 토큰은 없음.
사용자가 내용을 보고 '보내기'를 눌렀을 때만 보냄. PC 를 알아보는 번호 같은 것은 안 보냄."""
from __future__ import annotations

import base64
import json
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request

from . import paths, ui_prefs

SEND_URL = "https://script.google.com/macros/s/AKfycbxuKr1cmJlle5FZ1KXBviju71K2KZCCeTPZDvj21mbrH9_GPMhrQDYK9po0ZJFEti7NXg/exec"
COFFEE_URL = "https://buymeacoffee.com/tetomikubobim"

MAX_BYTES = 1_000_000            # zip 크기 (스크립트 쪽도 같은 값)
MAX_NOTE, MAX_CONTACT = 2000, 200
PER_DAY = 5
TIMEOUT_S = 45.0                 # Apps Script 는 처음 깨어날 때 몇 초 걸림
HOSTS = ("script.google.com", "script.googleusercontent.com")
ERRORS = {"busy": "오늘은 받을 수 있는 만큼 다 받았어요. 내일 다시 보내거나 파일로 저장해 주세요.",
          "big": "보고서가 너무 커요. 'EQ 설정도 보내기'를 끄거나 파일로 저장해 주세요.",
          "bad": "접수하는 쪽에서 내용을 못 읽었어요. 파일로 저장해서 보내 주세요."}


class SendError(Exception):
    pass


def ready() -> bool:
    return _allowed(SEND_URL)


def _allowed(url: str) -> bool:
    p = urllib.parse.urlsplit(url)
    return p.scheme == "https" and p.hostname in HOSTS


class _Redirect(urllib.request.HTTPRedirectHandler):
    """Apps Script 는 답을 다른 구글 주소에서 줌 — 거기로만 따라감."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _allowed(newurl):
            raise SendError("접수 주소가 올바르지 않아요.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _post(url: str, body: bytes) -> bytes:
    req = urllib.request.Request(url, body, {"Content-Type": "application/json", "User-Agent": "DDALKKAK-EQ"})

    def go(ctx=None):
        op = urllib.request.build_opener(_Redirect(), urllib.request.HTTPSHandler(context=ctx or ssl.create_default_context()))
        with op.open(req, timeout=TIMEOUT_S) as r:
            return r.read(100_000)
    try:
        return go()
    except urllib.error.URLError as e:
        if not isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            raise
        import certifi
        return go(ssl.create_default_context(cafile=certifi.where()))


def _today() -> str:
    return time.strftime("%Y-%m-%d")


def sent_today() -> int:
    d = ui_prefs.get("feedback", {})
    return int(d.get("n", 0)) if isinstance(d, dict) and d.get("day") == _today() else 0


def send(zip_bytes: bytes, note: str = "", contact: str = "", headline: str = "", post=None) -> str:
    """접수 번호를 돌려줌. 기다리는 함수 (화면 스레드에서 부르지 않기). 안 되면 SendError(사용자에게 보여 줄 글)."""
    if not ready():
        raise SendError("아직 접수 주소가 없어요.")
    if len(zip_bytes) > MAX_BYTES:
        raise SendError(ERRORS["big"])
    body = json.dumps({"v": 1, "app": paths.APP_VERSION, "note": note.strip()[:MAX_NOTE], "contact": contact.strip()[:MAX_CONTACT],
                       "headline": headline[:200], "zip": base64.b64encode(zip_bytes).decode("ascii")}).encode("utf-8")
    try:
        raw = (post or _post)(SEND_URL, body)
    except SendError:
        raise
    except (TimeoutError, socket.timeout):
        raise SendError("응답이 없어요. 이미 갔을 수도 있으니 잠시 뒤에 다시 보내 주세요.") from None
    except urllib.error.HTTPError as e:
        raise SendError(f"접수하지 못했어요 (오류 {e.code}). 파일로 저장해서 보내 주세요.") from None
    except (OSError, ValueError) as e:
        why = getattr(e, "reason", None) or e
        if isinstance(why, (TimeoutError, socket.timeout)):
            raise SendError("응답이 없어요. 이미 갔을 수도 있으니 잠시 뒤에 다시 보내 주세요.") from None
        raise SendError("연결하지 못했어요. 인터넷을 확인해 주세요.") from None
    try:
        d = json.loads(raw.decode("utf-8"))
        ok, num = bool(d["ok"]), str(d.get("id") or "")
    except (ValueError, KeyError, TypeError):
        raise SendError("접수하는 쪽이 이상한 답을 보냈어요. 파일로 저장해서 보내 주세요.") from None
    if not ok or not num:
        raise SendError(ERRORS.get(str(d.get("error")), ERRORS["bad"]))
    return num[:40]


def count_sent():
    """보낸 횟수 기록 (화면 스레드에서)."""
    ui_prefs.put("feedback", {"day": _today(), "n": sent_today() + 1})


def coffee_ready() -> bool:
    p = urllib.parse.urlsplit(COFFEE_URL)
    return p.scheme == "https" and p.hostname in ("buymeacoffee.com", "www.buymeacoffee.com") and len(p.path) > 1
