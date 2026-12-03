"""
폰으로 보내기: 같은 와이파이에서 PC 가 잠깐 서버를 열고 폰이 받아 감 (QR 로 처음 한 번 페어링).

- HTTP GET: /v1/info · /v1/bundle · /v1/ir/<rate>.wav — 토큰(Authorization: Bearer) 필요
- HTTP POST /v1/upload: 폰에서 고친·만든 프리셋을 PC 로 (폰 프리셋 폴더에 JSON + EqualizerAPO txt 로 저장)
- UDP 찾기: 폰이 PORT_DISCOVERY 로 'DDEQ_DISCOVER <pc_id>' 를 브로드캐스트 → 이 PC 면 'DDEQ_HERE <pc_id> <http 포트>'
  (페어링한 뒤엔 IP 가 바뀌어도 QR 없이 '다시 받기')
- 서버는 '폰으로 보내기' 창이 열려 있을 때만 켬
- pc_id·토큰은 앱 설정(settings.json)에 저장. '페어링 초기화'로 새로 만들면 예전에 페어링한 폰은 못 받음
형식은 docs/mobile/protocol.md
"""
from __future__ import annotations

import hmac
import json
import math
import secrets
import socket
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote, urlparse, parse_qs

from . import paths, ui_prefs

PORT_HTTP = 47811            # 먼저 시도하는 포트 (쓰는 중이면 아무 포트)
PORT_DISCOVERY = 47810
PREF_KEY = "phone_link"
QR_SCHEME = "ddeq"


def pairing(reset: bool = False) -> dict:
    """{'id': PC 식별자, 'token': 비밀 토큰}. 없거나 reset 이면 새로 만듦."""
    d = ui_prefs.get(PREF_KEY) or {}
    if reset or not d.get("id") or not d.get("token"):
        d = {"id": uuid.uuid4().hex[:12], "token": secrets.token_urlsafe(18)}
        ui_prefs.put(PREF_KEY, d)
    return d


def local_ips() -> list[str]:
    """이 PC 의 사설망 IPv4 (기본 경로 쪽 먼저). 루프백·링크로컬 제외."""
    out: list[str] = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))          # 실제로 보내지 않음 — 기본 경로의 내 주소만 얻음
            out.append(s.getsockname()[0])
        finally:
            s.close()
    except OSError:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ip = info[4][0]
            if ip not in out:
                out.append(ip)
    except OSError:
        pass
    return [ip for ip in out if not ip.startswith(("127.", "169.254.", "0."))]


def qr_uri(pc_id: str, token: str, port: int, ips: list[str], pc_name: str) -> str:
    return (f"{QR_SCHEME}://pair?v=1&id={pc_id}&t={quote(token)}&p={port}"
            f"&h={','.join(ips)}&n={quote(pc_name)}")


# ---------- 폰 → PC 프리셋 ----------
UPLOAD_FORMAT = "ddalkkak-phone-preset"
UPLOAD_MAX_BYTES = 256 * 1024


def phone_presets_dir():
    d = paths.user_dir() / "phone_presets"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _num(v, lo: float, hi: float) -> float:
    x = float(v)
    if not math.isfinite(x):
        raise ValueError("숫자가 아니에요")
    return min(max(x, lo), hi)


def _filters(raw) -> list:
    from .filters import Biquad
    out = []
    for f in (raw or [])[:64]:
        kind = str(f.get("type", "PK")).upper()
        if kind not in ("PK", "LSC", "HSC"):
            continue
        out.append(Biquad(kind, _num(f["fc"], 20, 20000), _num(f["gain"], -30, 30), _num(f["q"], 0.1, 20), "폰",
                          bool(f.get("enabled", True))))
    return out


def save_phone_preset(data: dict, overwrite: bool = False) -> tuple[str, bool]:
    """
    폰이 보낸 프리셋 저장 → (저장한 이름, 덮어썼는지).
    같은 이름이 있고 overwrite 가 아니면 FileExistsError (폰이 '덮어쓰기 / 새 프리셋으로'를 물어봄).
    """
    from .balance import ChannelEQ
    from .export import equalizer_apo_text
    from .profile import safe_filename
    if data.get("format") != UPLOAD_FORMAT or int(data.get("version", 0)) != 1:
        raise ValueError("딸깍 EQ 폰 프리셋이 아니에요")
    name = str(data.get("name") or "폰 프리셋").strip()[:80] or "폰 프리셋"
    flt = _filters(data.get("filters"))
    chs = None
    if isinstance(data.get("channels"), dict):
        c = data["channels"]
        chs = tuple(ChannelEQ(_num(c[k].get("preamp", 0), -30, 0), _filters(c[k].get("filters"))) for k in ("L", "R"))
        if all(x.empty for x in chs):
            chs = None
    d = phone_presets_dir()
    stem = safe_filename(name)
    existed = (d / f"{stem}.json").exists()
    if existed and not overwrite:
        raise FileExistsError(name)
    keep = {k: data.get(k) for k in ("format", "version", "name", "source", "preamp", "filters", "channels", "balance", "sent")}
    (d / f"{stem}.json").write_text(json.dumps(keep, ensure_ascii=False, indent=2), encoding="utf-8")
    (d / f"{stem} ParametricEQ.txt").write_text(equalizer_apo_text(flt, name, channels=chs), encoding="utf-8")
    return name, existed


class PhoneLink:
    """
    provider(): (묶음 dict, {레이트: wav bytes}) — 서버를 켤 때 한 번 만들어 둠 (IR 계산이 조금 걸림).
    events: 폰이 받아 간 기록 [(시각, 폰 IP, 무엇)] — 화면이 주기적으로 읽음.
    """

    def __init__(self, provider, pc_name: str | None = None, reset: bool = False):
        self.provider = provider
        p = pairing(reset)
        self.pc_id, self.token = p["id"], p["token"]
        self.pc_name = pc_name or socket.gethostname()
        self.bundle: dict | None = None
        self.wavs: dict[int, bytes] = {}
        self.events: list[tuple[float, str, str]] = []
        self._lock = threading.Lock()
        self.httpd: ThreadingHTTPServer | None = None
        self.udp: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        self.port = 0
        self.discovery_ok = False

    # ----- 묶음 -----
    def rebuild(self):
        b, w = self.provider()
        with self._lock:
            self.bundle, self.wavs = b, w

    # ----- 시작 / 정지 -----
    def start(self, host: str = "0.0.0.0", port: int = PORT_HTTP, discovery: bool = True):
        if self.bundle is None:
            self.rebuild()
        handler = _make_handler(self)
        try:
            self.httpd = ThreadingHTTPServer((host, port), handler)
        except OSError:
            self.httpd = ThreadingHTTPServer((host, 0), handler)
        self.httpd.daemon_threads = True
        self.port = self.httpd.server_address[1]
        t = threading.Thread(target=self.httpd.serve_forever, name="phone-http", daemon=True)
        t.start()
        self._threads.append(t)
        if discovery:
            try:
                u = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                u.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                u.bind(("", PORT_DISCOVERY))
                u.settimeout(0.5)
                self.udp = u
                self.discovery_ok = True
                t2 = threading.Thread(target=self._discovery_loop, name="phone-udp", daemon=True)
                t2.start()
                self._threads.append(t2)
            except OSError:
                self.udp = None            # 다른 창이 쓰는 중 등 — QR·직접 주소로는 여전히 받을 수 있음

    def stop(self):
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        if self.udp is not None:
            u, self.udp = self.udp, None
            try:
                u.close()
            except OSError:
                pass
        for t in self._threads:
            t.join(timeout=2)
        self._threads.clear()

    @property
    def running(self) -> bool:
        return self.httpd is not None

    def uri(self) -> str:
        return qr_uri(self.pc_id, self.token, self.port, local_ips(), self.pc_name)

    # ----- 내부 -----
    def _log(self, ip: str, what: str):
        with self._lock:
            self.events.append((time.time(), ip, what))

    def _discovery_loop(self):
        while self.udp is not None:
            u = self.udp
            try:
                data, addr = u.recvfrom(512)
            except socket.timeout:
                continue
            except OSError:
                break
            parts = data.decode("ascii", "replace").split()
            if len(parts) == 2 and parts[0] == "DDEQ_DISCOVER" and parts[1] == self.pc_id:
                try:
                    u.sendto(f"DDEQ_HERE {self.pc_id} {self.port}".encode("ascii"), addr)
                except OSError:
                    pass

    def authorized(self, header: str | None, query_token: str | None) -> bool:
        got = ""
        if header and header.startswith("Bearer "):
            got = header[7:].strip()
        elif query_token:
            got = query_token
        return bool(got) and hmac.compare_digest(got.encode(), self.token.encode())


def _make_handler(link: PhoneLink):
    class H(BaseHTTPRequestHandler):
        server_version = "DDALKKAK-EQ"

        def log_message(self, *a):            # 콘솔 출력 안 함
            pass

        def _send(self, code: int, body: bytes, ctype: str):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, obj):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        def do_GET(self):  # noqa: N802
            u = urlparse(self.path)
            q = parse_qs(u.query)
            if not link.authorized(self.headers.get("Authorization"), (q.get("t") or [None])[0]):
                self._json(401, {"error": "unauthorized"})
                return
            ip = self.client_address[0]
            with link._lock:
                b, wavs = link.bundle, link.wavs
            if u.path == "/v1/info":
                self._json(200, {"format": "ddalkkak-link", "version": 1, "pc_id": link.pc_id, "pc_name": link.pc_name,
                                 "profile": (b or {}).get("profile"), "created": (b or {}).get("created")})
            elif u.path == "/v1/bundle":
                self._json(200, b)
                link._log(ip, "bundle")
            elif u.path.startswith("/v1/ir/") and u.path.endswith(".wav"):
                rest = u.path[len("/v1/ir/"):-4]              # "48000" · "spatial/48000" · "reverb/48000_L"
                fs = int(rest) if rest.isdigit() else rest
                if fs in wavs:
                    self._send(200, wavs[fs], "audio/wav")
                    link._log(ip, f"ir{fs}")
                else:
                    self._json(404, {"error": "no such rate"})
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            u = urlparse(self.path)
            if not link.authorized(self.headers.get("Authorization"), None):
                self._json(401, {"error": "unauthorized"})
                return
            if u.path != "/v1/upload":
                self._json(404, {"error": "not found"})
                return
            try:
                n = int(self.headers.get("Content-Length") or 0)
            except ValueError:
                n = 0
            if n <= 0 or n > UPLOAD_MAX_BYTES:
                self._json(413, {"error": "too large"})
                return
            try:
                data = json.loads(self.rfile.read(n).decode("utf-8"))
                overwrite = (parse_qs(u.query).get("overwrite") or ["0"])[0] == "1"
                name, existed = save_phone_preset(data, overwrite)
            except FileExistsError:
                self._json(409, {"error": "exists"})
                return
            except Exception as e:  # noqa: BLE001
                self._json(400, {"error": str(e)})
                return
            link._log(self.client_address[0], "upload:" + name)
            self._json(200, {"ok": True, "name": name, "overwritten": existed})

        def do_PUT(self):  # noqa: N802
            self._json(405, {"error": "not allowed"})

        do_DELETE = do_PUT

    return H
