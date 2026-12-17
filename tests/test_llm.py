"""LLM 연결 · 키 보관 · AI EQ 답 읽기. 가짜 서버(127.0.0.1)로만 — 실제 서비스에는 안 물어봄."""
import json
import os
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = Path(tempfile.mkdtemp())
os.environ["APPDATA"] = str(TMP / "cfg")
os.environ["XDG_CONFIG_HOME"] = str(TMP / "cfg")

import numpy as np  # noqa: E402

from app.core import ai_eq, llm, lyrics_llm, paths, secret_store  # noqa: E402
from app.core.fr import GRID  # noqa: E402

KEY = "sk-secret-123456"
SEEN = []
ANSWER = []             # 차례대로 보낼 (상태, 본문, 머리글)


class H(BaseHTTPRequestHandler):
    def _go(self, body):
        SEEN.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
        st, d, hs = (ANSWER.pop(0) + ({},))[:3] if ANSWER else (200, {}, {})
        raw = json.dumps(d).encode()
        self.send_response(st)
        for k, v in hs.items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        self._go(None)

    def do_POST(self):
        self._go(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

    def log_message(self, *a):
        pass


SRV = ThreadingHTTPServer(("127.0.0.1", 0), H)
threading.Thread(target=SRV.serve_forever, daemon=True).start()
BASE = f"http://127.0.0.1:{SRV.server_port}"
REAL = dict(llm.PROVIDERS)
llm.time = type("T", (), {"sleep": staticmethod(lambda s: None)})      # 다시 시도할 때 안 기다림
OPENAI_OK = {"choices": [{"message": {"content": "안녕"}, "finish_reason": "stop"}]}


def use(pid, model="m", key=KEY):
    from dataclasses import replace
    llm.PROVIDERS[pid] = replace(REAL[pid], url=BASE)
    llm.put(provider=pid, urls={})
    llm.set_model(pid, model)
    llm.set_key(pid, key)
    llm._good.clear()
    SEEN.clear()
    ANSWER.clear()


def fails(fn):
    try:
        fn()
    except llm.LLMError as e:
        assert KEY not in str(e), "오류 글에 키가 안 나옴"
        return str(e)
    raise AssertionError("오류가 나야 함")


def test_keys():
    assert secret_store.get("x") == ""
    secret_store.put("x", " " + KEY + " ")
    secret_store._memory.clear()
    if os.name == "nt":
        assert secret_store.get("x") == KEY
        raw = (paths.user_dir() / "keys.json").read_text("utf-8")
        assert KEY not in raw and "x" in raw
        (paths.user_dir() / "keys.json").write_text('{"x": "AAAA"}', "utf-8")
        secret_store._memory.clear()
        assert secret_store.get("x") == "", "다른 PC 에서 온 파일은 조용히 없는 것으로"
    secret_store.put("x", "")
    assert secret_store.get("x") == ""


def test_shapes():
    # Gemini: 생각 부분은 빼고, 키는 주소가 아니라 머리글에
    use("gemini")
    ANSWER.append((200, {"candidates": [{"content": {"parts": [{"text": "생각", "thought": True}, {"text": "안녕"}]}, "finishReason": "STOP"}]}))
    assert llm.chat("시스템", "물음", 100) == "안녕"
    p, h, b = SEEN[-1]
    assert p == "/models/m:generateContent" and h["x-goog-api-key"] == KEY and KEY not in p
    assert b["system_instruction"]["parts"][0]["text"] == "시스템" and b["generationConfig"]["maxOutputTokens"] > 100
    # Claude: 온도는 안 보냄. 모르는 값이라고 400 이면 하나씩 빼고, 통한 모양을 기억
    use("claude", "")
    assert llm.model_of("claude") == "claude-opus-5-5"
    ok = {"content": [{"type": "thinking", "thinking": ""}, {"type": "text", "text": "안녕"}], "stop_reason": "end_turn"}
    ANSWER.extend([(400, {"error": {"message": "no " + KEY}}), (200, ok), (200, ok)])
    assert llm.chat("s", "p", 100, 0.3) == "안녕" == llm.chat("s", "p", 100, 0.3)
    p, h, b = SEEN[0]
    assert p == "/messages" and h["x-api-key"] == KEY and h["anthropic-version"] and "temperature" not in b
    assert b["fallbacks"] == "default" and "anthropic-beta" in h and b["output_config"] == {"effort": "low"} and b["max_tokens"] >= 16000
    assert len(SEEN) == 3 and all("fallbacks" not in x[2] and "anthropic-beta" not in x[1] for x in SEEN[1:])
    # OpenAI 호환 · Groq · Ollama
    for pid in ("openai", "groq", "ollama"):
        use(pid, key="" if pid == "ollama" else KEY)
        ANSWER.append((200, OPENAI_OK))
        assert llm.chat("s", "p") == "안녕"
        p, h, b = SEEN[-1]
        assert p == "/chat/completions" and b["messages"][0] == {"role": "system", "content": "s"}
        assert h.get("authorization") == (None if pid == "ollama" else "Bearer " + KEY)


def test_errors():
    use("groq")
    ANSWER.append((401, {"error": {"message": f"bad key {KEY}"}}))
    assert "키가 맞지" in fails(lambda: llm.chat("s", "p")) and len(SEEN) == 1
    ANSWER.extend([(503, {}), (429, {}, {"Retry-After": "1"}), (200, OPENAI_OK)])
    assert llm.chat("s", "p") == "안녕", "바쁘면 다시"
    ANSWER.append((302, {}, {"Location": BASE + "/evil"}))
    SEEN.clear()
    assert "넘어가서" in fails(lambda: llm.chat("s", "p")) and len(SEEN) == 1, "다른 주소로 키를 안 들고 감"
    ANSWER.append((200, {"choices": [{"message": {"content": "반"}, "finish_reason": "length"}]}))
    assert "잘렸" in fails(lambda: llm.chat("s", "p"))
    ANSWER.append((200, {"choices": [{"message": {"content": None}, "finish_reason": "stop"}]}))
    assert "빈 답" in fails(lambda: llm.chat("s", "p"))
    use("claude")
    ANSWER.append((200, {"content": [], "stop_reason": "refusal"}))
    assert "거절" in fails(lambda: llm.chat("s", "p"))
    # http 로는 집 밖에 키를 안 보냄
    use("openai")
    llm.set_url("openai", "http://example.com/v1")
    assert "http 주소로는" in fails(lambda: llm.chat("s", "p"))
    assert llm.is_private("192.168.0.5") and llm.is_private("localhost") and not llm.is_private("8.8.8.8") and not llm.is_private("localhost.evil.com")
    use("groq", key="")
    assert llm.missing() and "키" in fails(lambda: llm.chat("s", "p")) and not SEEN
    use("groq", model="")
    assert "모델" in llm.missing()


def test_models_and_connect():
    use("gemini")
    ANSWER.append((200, {"models": [{"name": "models/b", "supportedGenerationMethods": ["generateContent"]},
                                    {"name": "models/e", "supportedGenerationMethods": ["embedContent"]}]}))
    assert llm.list_models("gemini") == ["b"]
    use("groq")
    ANSWER.append((200, {"data": [{"id": "z"}, {"id": "whisper-1"}, {"id": "a"}]}))
    assert llm.list_models("groq") == ["a", "z"]
    llm.connect()
    ANSWER.append((200, OPENAI_OK))
    assert lyrics_llm.available() and lyrics_llm._ask("s", "p", 10, 0.1) == "안녕"
    llm.set_key("groq", "")
    llm.connect()
    assert not lyrics_llm.available()
    assert KEY not in json.dumps(llm.prefs())


def test_ai_eq_parse():
    p = ai_eq.parse('좋아요!\n```json\n{"summary": "보컬", "filters": [{"type": "peak", "fc": "3 kHz", "gain": "+2", "q": 1, "why": "앞으로"},'
                    '{"type": "LSC", "fc": 100, "gain": -30, "q": 9}, {"type": "???", "fc": 1, "gain": 1}]}\n``` 끝')
    assert [(f["type"], f["fc"], f["gain"], f["q"]) for f in p.filters] == [("LSC", 100, -9.0, 1.2), ("PK", 3000, 2.0, 1.0)]
    assert p.summary == "보컬" and len(p.notes) == 2
    p = ai_eq.parse("Preamp: -3 dB\nFilter 1: ON PK Fc 2500 Hz Gain -1.5 dB Q 1.41\nFilter 2: ON HSC Fc 8 kHz Gain 2 dB Q 0.7")
    assert [(f["type"], f["fc"], f["gain"]) for f in p.filters] == [("PK", 2500, -1.5), ("HSC", 8000, 2.0)]
    p = ai_eq.parse(json.dumps({"filters": [{"type": "PK", "fc": 1000, "gain": 6, "q": 1}] * 14}))
    assert len(p.filters) == ai_eq.MAX_FILTERS and np.max(p.response()) <= ai_eq.MAX_BOOST + 0.6, "겹쳐도 너무 커지지 않게"
    assert ai_eq.parse('{"filters": [], "summary": "EQ 로는 안 돼요"}').filters == []
    for bad in ("", "안녕", '{"a": 1}', '{"filters": [{"type": "PK", "fc": "NaN", "gain": 1}]}', '{"filters": [3, null]}', "[" * 5000):
        try:
            ai_eq.parse(bad)
        except ValueError:
            continue
        raise AssertionError(bad[:40])


def test_ai_eq_prompt():
    ctx = ai_eq.Context("HD 600", np.linspace(5, -5, len(GRID)), np.zeros_like(GRID), "Harman", blocks=["Auto EQ"],
                        current=[{"type": "PK", "fc": 3000.0, "gain": 2.0, "q": 1.0}], asked=["보컬 앞으로"])
    t = ai_eq.export_text(ctx, "치찰음 줄이기")
    for s in ("HD 600", "Harman", "1000:+0.0", "PK 3000 Hz, +2.0 dB", "보컬 앞으로", "JSON"):
        assert s in t, s
    assert t.rstrip().endswith("치찰음 줄이기") and "없음" in ai_eq.prompt(ai_eq.Context(), "x")
    use("groq")
    good = {"choices": [{"message": {"content": '{"summary":"a","filters":[{"type":"PK","fc":7000,"gain":-2,"q":2}]}'}, "finish_reason": "stop"}]}
    ANSWER.extend([(200, OPENAI_OK), (200, good)])
    assert ai_eq.propose(ctx, "치찰음").filters[0]["fc"] == 7000 and len(SEEN) == 2, "못 읽는 답이면 한 번 더"
    assert ai_eq.match_db([{"type": "PK", "fc": 1000, "gain": 6, "q": 0.5}]) > 1 and ai_eq.match_db([]) == 0


if __name__ == "__main__":
    fns = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for fn in fns:
        fn()
        print("ok", fn.__name__)
    print(len(fns), "passed")
