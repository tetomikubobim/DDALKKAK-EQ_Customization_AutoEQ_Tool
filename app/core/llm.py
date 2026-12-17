"""
LLM 연결 (사용자가 넣은 API 키로): Gemini · OpenAI 호환 · Groq · Ollama(내 PC) · Claude. 글자만 주고받음.

설정은 앱 설정(ui_prefs)의 "ai" 하나에 (provider · models · urls · auto_tr · fix_query), 키는 secret_store 에 따로.
chat() 은 기다리는 함수 → 백그라운드 스레드에서. connect() 가 가사 쪽(lyrics_llm)에 꽂아 줌.
모델마다 받는 값이 달라서(온도 · 길이 이름 · 생각하는 정도) 400 이 오면 다음 모양으로 다시 보내고, 통한 것을 기억함.
"""
from __future__ import annotations

import ipaddress
import json
import socket
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from . import lyrics_llm, secret_store, ui_prefs

TIMEOUT_S = 120.0
LOCAL_TIMEOUT_S = 300.0         # 내 PC 에서 도는 모델은 느릴 수 있음
HEADROOM = 8000                 # 답 길이 + 생각(thinking)에 쓸 몫 — 빠듯하면 답이 빈 채로 옴
RETRY_CODES = (429, 500, 502, 503, 504, 529)
USER_AGENT = "DDALKKAK-EQ"
ANTHROPIC_VERSION = "2026-10-21"


class LLMError(Exception):
    def __init__(self, message: str, status: int | None = None):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class Provider:
    label: str
    url: str
    kind: str                   # gemini · openai · claude
    needs_key: bool = True
    url_editable: bool = False
    model: str = ""             # 처음 고를 모델 ('' = 목록에서 고르게)
    key_page: str = ""


PROVIDERS = {
    "gemini": Provider("Gemini", "https://generativelanguage.googleapis.com/v1beta", "gemini", key_page="https://aistudio.google.com/apikey"),
    "claude": Provider("Claude", "https://api.anthropic.com/v1", "claude", model="claude-opus-5-5",
                       key_page="https://platform.claude.com/settings/keys"),
    "openai": Provider("OpenAI 호환", "https://api.openai.com/v1", "openai", False, True, key_page="https://platform.openai.com/api-keys"),
    "groq": Provider("Groq", "https://api.groq.com/openai/v1", "openai", key_page="https://console.groq.com/keys"),
    "ollama": Provider("Ollama (내 PC)", "http://127.0.0.1:11434/v1", "openai", False, True, key_page="https://ollama.com/download"),
}
DEFAULTS = {"provider": "gemini", "models": {}, "urls": {}, "auto_tr": False, "fix_query": False, "auto_look": False}
_good: dict[tuple, int] = {}    # (제공자, 주소, 모델) → 통한 요청 모양


# ---------------- 설정 ----------------
def prefs() -> dict:
    d = ui_prefs.get("ai", {})
    d = {**DEFAULTS, **(d if isinstance(d, dict) else {})}
    if d["provider"] not in PROVIDERS:
        d["provider"] = DEFAULTS["provider"]
    for k in ("models", "urls"):
        if not isinstance(d[k], dict):
            d[k] = {}
    return d


def put(**kv):
    ui_prefs.put("ai", {**prefs(), **kv})


def model_of(pid: str) -> str:
    return str(prefs()["models"].get(pid) or PROVIDERS[pid].model)


def url_of(pid: str) -> str:
    p = PROVIDERS[pid]
    return (str(prefs()["urls"].get(pid) or "") if p.url_editable else "").strip().rstrip("/") or p.url


def set_model(pid: str, model: str):
    put(models={**prefs()["models"], pid: model.strip()})


def set_url(pid: str, url: str):
    put(urls={**prefs()["urls"], pid: url.strip().rstrip("/")})


def key_of(pid: str) -> str:
    return secret_store.get("llm." + pid)


def set_key(pid: str, key: str) -> bool:
    return secret_store.put("llm." + pid, key)


def missing(pid: str | None = None) -> str:
    """아직 못 쓰는 이유 ('' = 쓸 수 있음)."""
    pid = pid or prefs()["provider"]
    p = PROVIDERS[pid]
    if not key_of(pid) and (p.needs_key or (pid == "openai" and url_of(pid) == p.url)):
        return "API 키를 넣어 주세요"
    return "" if model_of(pid) else "모델을 골라 주세요"


def ready() -> bool:
    return not missing()


def name() -> str:
    pid = prefs()["provider"]
    return f"{PROVIDERS[pid].label} · {model_of(pid)}"


def connect():
    """지금 설정대로 가사 쪽에 꽂음 (못 쓰면 뺌)."""
    if ready():
        lyrics_llm.connect(lambda system, prompt, n, t: chat(system, prompt, n, t), name())
    else:
        lyrics_llm.connect(None)


# ---------------- HTTP ----------------
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *_a, **_k):      # 다른 주소로 옮겨 가며 키가 새지 않게
        return None


def is_private(host: str) -> bool:
    """내 PC · 집 안 네트워크 주소인지 (http 여도 키를 보내도 되는 곳)."""
    if host == "localhost":
        return True
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private


def _open(req, timeout, local: bool):
    def go(ctx=None):
        hs = [_NoRedirect()] + ([urllib.request.HTTPSHandler(context=ctx)] if ctx else [])
        if local:
            hs.append(urllib.request.ProxyHandler({}))
        return urllib.request.build_opener(*hs).open(req, timeout=timeout)
    try:
        return go()
    except urllib.error.URLError as e:
        if not isinstance(getattr(e, "reason", None), ssl.SSLCertVerificationError):
            raise
        from .squig import _certifi_context
        ctx = _certifi_context()
        if ctx is None:
            raise
        return go(ctx)


def _error_text(raw: bytes, key: str) -> str:
    """오류 응답에서 사람이 읽을 부분만 (키가 섞여 있으면 지움)."""
    s = raw.decode("utf-8", "replace")
    try:
        d = json.loads(s)
        d = d[0] if isinstance(d, list) and d else d
        e = d.get("error", d) if isinstance(d, dict) else d
        s = str(e.get("message") or e) if isinstance(e, dict) else str(e)
    except ValueError:
        pass
    if key:
        s = s.replace(key, "…")
    return " ".join(s.split())[:240]


def _explain(status: int, why: str) -> str:
    head = {401: "API 키가 맞지 않아요", 403: "이 키로는 쓸 수 없어요", 404: "모델이나 주소를 찾지 못했어요",
            413: "보낸 글이 너무 길어요", 429: "요청이 너무 많거나 한도를 다 썼어요"}.get(status) \
        or ("서비스가 잠시 안 돼요" if status >= 500 else "요청을 받지 않았어요")
    if 300 <= status < 400:
        head = "주소가 다른 곳으로 넘어가서 멈췄어요. 주소를 확인해 주세요"
    return f"{head} (HTTP {status}{': ' + why if why else ''})"


def _request(url: str, headers: dict, body: dict | None, key: str, timeout: float, retries: int = 2) -> dict:
    u = urllib.parse.urlsplit(url)
    local = is_private(u.hostname or "")
    if u.scheme not in ("http", "https") or not u.hostname:
        raise LLMError("주소는 https:// 로 시작해야 해요")
    if u.scheme == "http" and key and not local:
        raise LLMError("암호화되지 않은 http 주소로는 API 키를 보내지 않아요. https 주소를 쓰세요.")
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    heads = {"User-Agent": USER_AGENT, "Accept": "application/json", **({"Content-Type": "application/json"} if data else {}), **headers}
    last: LLMError | None = None
    for attempt in range(retries + 1):
        wait = 1.5 * (attempt + 1)
        try:
            with _open(urllib.request.Request(url, data=data, headers=heads), timeout, local) as r:
                d = json.loads(r.read().decode("utf-8"))
            if not isinstance(d, dict):
                raise LLMError("응답을 읽지 못했어요")
            return d
        except urllib.error.HTTPError as e:
            with e:
                last = LLMError(_explain(e.code, _error_text(e.read(20000), key)), e.code)
            if e.code not in RETRY_CODES:
                raise last from None
            try:
                wait = min(10.0, max(wait, float(e.headers.get("Retry-After") or 0)))
            except ValueError:
                pass
        except (TimeoutError, socket.timeout):
            raise LLMError("답이 너무 늦어요. 잠시 뒤 다시 해 보거나 더 빠른 모델을 골라 보세요") from None
        except (OSError, urllib.error.URLError) as e:
            why = getattr(e, "reason", e)
            if isinstance(why, (TimeoutError, socket.timeout)):
                raise LLMError("연결이 너무 오래 걸려요") from None
            last = LLMError("연결하지 못했어요" + (" — 프로그램이 켜져 있는지 확인해 주세요" if local else " — 인터넷을 확인해 주세요") + f" ({why})")
            if local:
                break
        except ValueError:
            raise LLMError("응답을 읽지 못했어요 — 주소를 확인해 주세요") from None
        if attempt < retries:
            time.sleep(wait)
    raise last


# ---------------- 요청 모양 ----------------
def _headers(pid: str, key: str) -> dict:
    kind = PROVIDERS[pid].kind
    if kind == "gemini":
        return {"x-goog-api-key": key}
    if kind == "claude":
        return {"x-api-key": key, "anthropic-version": ANTHROPIC_VERSION}
    return {"Authorization": "Bearer " + key} if key else {}


def _bodies(pid: str, model: str, system: str, prompt: str, max_tokens: int, temperature: float, effort: str) -> list[tuple[dict, dict]]:
    """보낼 모양들 [(본문, 더할 머리글)] — 앞에서부터, 400 이면 다음 것."""
    n = max_tokens + HEADROOM
    kind = PROVIDERS[pid].kind
    if kind == "gemini":
        base = {"system_instruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [{"text": prompt}]}]}
        return [({**base, "generationConfig": {"maxOutputTokens": n, "temperature": temperature}}, {}), (base, {})]
    if kind == "claude":            # 새 모델은 온도를 안 받고, 늘 생각하므로 정도(effort)로 조절
        base = {"model": model, "max_tokens": max(16000, n), "system": system, "messages": [{"role": "user", "content": prompt}]}
        mid = {**base, "output_config": {"effort": effort}}
        out = [(mid, {}), (base, {})]
        if model.startswith(("claude-opus-5", "claude-sonnet-5-5", "claude-fable-5")):     # 거절되면 서비스가 다른 모델로 이어서 답함
            out.insert(0, ({**mid, "fallbacks": "default"}, {"anthropic-beta": "server-side-fallback-2026-07-01"}))
        return out
    base = {"model": model, "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    old, new = {**base, "max_tokens": n, "temperature": temperature}, {**base, "max_completion_tokens": n}
    return [(x, {}) for x in ((new, base) if pid == "openai" and url_of(pid) == PROVIDERS[pid].url else (old, new, base))]


def _answer(kind: str, d: dict) -> str:
    """응답 → 글자. 비었으면 이유를 적어 LLMError."""
    text, why = "", ""
    try:
        if kind == "gemini":
            c = (d.get("candidates") or [{}])[0]
            text = "".join(p.get("text", "") for p in (c.get("content") or {}).get("parts") or [] if not p.get("thought"))
            why = (d.get("promptFeedback") or {}).get("blockReason") or c.get("finishReason") or ""
        elif kind == "claude":
            text = "".join(b.get("text", "") for b in d.get("content") or [] if b.get("type") == "text")
            why = d.get("stop_reason") or ""
        else:
            c = (d.get("choices") or [{}])[0]
            text, why = (c.get("message") or {}).get("content") or "", c.get("finish_reason") or ""
    except (AttributeError, IndexError, TypeError):
        raise LLMError("응답을 읽지 못했어요") from None
    why = str(why)
    if why.lower() in ("refusal", "content_filter", "safety", "prohibited_content", "blocklist", "recitation"):
        raise LLMError(f"AI 가 답하기를 거절했어요 ({why})")
    if why.lower() in ("max_tokens", "length"):
        raise LLMError("답이 길이 제한에서 잘렸어요. 다른 모델을 골라 보세요")
    if not str(text).strip():
        raise LLMError("AI 가 빈 답을 보냈어요" + (f" ({why})" if why else ""))
    return str(text).strip()


def chat(system: str, prompt: str, max_tokens: int = 2000, temperature: float = 0.3, effort: str = "low") -> str:
    """한 번 묻고 답 받기. 기다리는 함수."""
    pid = prefs()["provider"]
    why = missing(pid)
    if why:
        raise LLMError(why)
    p, model, base, key = PROVIDERS[pid], model_of(pid), url_of(pid), key_of(pid)
    url = {"gemini": f"{base}/models/{urllib.parse.quote(model.removeprefix('models/'), safe='')}:generateContent",
           "claude": f"{base}/messages"}.get(p.kind, f"{base}/chat/completions")
    shapes = _bodies(pid, model, system, prompt, max_tokens, temperature, effort)
    slot = (pid, base, model)
    first = _good.get(slot, 0)
    timeout = LOCAL_TIMEOUT_S if is_private(urllib.parse.urlsplit(url).hostname or "") else TIMEOUT_S
    last = None
    for i in range(first if first < len(shapes) else 0, len(shapes)):
        body, extra = shapes[i]
        try:
            d = _request(url, {**_headers(pid, key), **extra}, body, key, timeout)
        except LLMError as e:
            if e.status not in (400, 422):
                raise
            last = e
            continue
        _good[slot] = i
        return _answer(p.kind, d)
    raise last


def list_models(pid: str) -> list[str]:
    """이 키로 쓸 수 있는 모델 이름들. 기다리는 함수."""
    p, key, base = PROVIDERS[pid], key_of(pid), url_of(pid)
    url = base + {"gemini": "/models?pageSize=1000", "claude": "/models?limit=1000"}.get(p.kind, "/models")
    d = _request(url, _headers(pid, key), None, key, 20.0, 1)
    if p.kind == "gemini":
        rows = [str(m.get("name", "")).removeprefix("models/") for m in d.get("models") or []
                if "generateContent" in (m.get("supportedGenerationMethods") or [])]
    else:
        rows = [str(m.get("id", "")) for m in d.get("data") or []]
        skip = ("whisper", "tts", "embedding", "dall-e", "moderation", "image", "audio", "realtime", "transcribe", "sora", "orpheus", "guard")
        rows = [m for m in rows if p.kind == "claude" or not any(x in m.lower() for x in skip)]
    rows = [m for m in rows if m]
    return rows if p.kind == "claude" else sorted(rows)


def test() -> str:
    """짧게 물어보고 되는지."""
    return chat("한 단어로만 답하세요.", "'안녕'이라고만 답하세요.", 50, 0.0)
