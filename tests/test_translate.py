"""Dịch và gợi ý name với một server giả, vừa đóng vai endpoint OpenAI-compatible vừa đóng vai Google."""
import json
import re
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from videosub import config, jobs, llm, srt, translator
from videosub.jobs import UserError

KEY = "sk-test-SECRET-12345"
SRT = "5\n00:00:01,000 --> 00:00:02,000\nJin 来了\n走吧\n\n6\n00:00:03,100 --> 00:00:04,200\n\n\n9\n00:00:05,000 --> 00:00:06,000\n你好\n"
TAGS = re.compile(r"\[TRANSLATE_(\d+)\](.*?)\[/TRANSLATE_\1\]", re.S)


def fake_ai(body):
    prompt = body["messages"][-1]["content"]
    return "\n".join(f"[TRANSLATE_{n}]vi:{t.replace('Jin', 'Lý')}[/TRANSLATE_{n}]" for n, t in TAGS.findall(prompt))


def fake_google(body):
    return [["vi:" + t for t in body[0][0]]]


@pytest.fixture
def server(monkeypatch):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            with srv.guard:
                srv.requests.append((self.path, {k.lower(): v for k, v in self.headers.items()}, body))
                srv.times.append(time.monotonic())
                srv.running += 1
                srv.peak = max(srv.peak, srv.running)
                status, headers = srv.failures.pop(0) if srv.failures else (srv.status, {})
            time.sleep(srv.delay)
            with srv.guard:
                srv.running -= 1
            if status != 200:
                data = {"error": {"message": f"bad key {KEY}"}}
            elif self.path == "/google":
                data = srv.google(body)
            else:
                data = {"choices": [{"message": {"content": srv.ai(body)}, "finish_reason": "stop"}]}
            data = json.dumps(data).encode()
            try:
                self.send_response(status)
                for k, v in {"content-type": "application/json", "content-length": str(len(data)), **headers}.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.requests, srv.times, srv.failures, srv.delay, srv.status = [], [], [], 0, 200
    srv.ai, srv.google = fake_ai, fake_google
    srv.guard, srv.running, srv.peak = threading.Lock(), 0, 0
    base = f"http://127.0.0.1:{srv.server_port}"
    srv.cfg = {**config.DEFAULTS, "method": "llm", "base_url": f"{base}/v1", "model": "fake", "temperature": 0.4}
    srv.gcfg = {**config.DEFAULTS, "method": "gtxFreeAPI", "google_delay_ms": 0}
    monkeypatch.setattr(translator, "GOOGLE_URL", f"{base}/google")
    monkeypatch.setattr(translator, "BACKOFF", 0.01)
    threading.Thread(target=srv.serve_forever, args=(0.02,), daemon=True).start()
    yield srv
    srv.shutdown()


def lines(n):
    return [srt.Cue(i, i * 1000, i * 1000 + 900, f"第{i}句") for i in range(1, n + 1)]


def run(cues, cfg, terms=(), **kw):
    return translator.translate(jobs.Job("t"), cues, cfg, KEY, list(terms), **kw)


def texts(r):
    return [c["text"] for c in r["cues"]]


# ── AI ──
def test_ai_preserves_structure_and_sends_settings(server):
    cues = srt.parse(SRT)
    r = run(cues, server.cfg, [("Jin", "Lý")])
    assert [(c["index"], c["start"], c["end"]) for c in r["cues"]] == [(5, 1000, 2000), (6, 3100, 4200), (9, 5000, 6000)]
    assert texts(r) == ["vi:Lý 来了\n走吧", "", "vi:你好"] and not r["partial"]
    path, headers, body = server.requests[0]
    assert path == "/v1/chat/completions" and headers["authorization"] == f"Bearer {KEY}"
    assert body["model"] == "fake" and body["temperature"] == 0.4
    assert body["messages"][0]["content"] == config.DEFAULT_PROMPT
    assert "Jin = Lý" in body["messages"][1]["content"] and "00:00" not in body["messages"][1]["content"]
    # Lần hai lấy từ cache; đổi map hoặc tắt cache thì gọi lại.
    n = len(server.requests)
    run(cues, server.cfg, [("Jin", "Lý")])
    assert len(server.requests) == n
    run(cues, server.cfg, [("Jin", "Lý")], use_cache=False)
    assert len(server.requests) == n + 1
    run(cues, server.cfg)
    assert len(server.requests) == n + 2
    assert KEY.encode() not in (config.CACHE_DIR / "translate.db").read_bytes()


@pytest.mark.parametrize("n", [1, 3])
def test_ai_concurrency(server, n):
    server.delay = 0.1
    r = run(lines(12), {**server.cfg, "batch_size": 2, "translate_concurrency": n})
    assert texts(r) == [f"vi:第{i}句" for i in range(1, 13)]
    assert server.peak == n and len(server.requests) == 6


def test_ai_missing_and_malformed_tags_are_retried(server):
    def ai(body):
        if len(server.requests) > 1:
            return fake_ai(body)
        return "<think>[TRANSLATE_3]sai[/TRANSLATE_3]</think>[TRANSLATE_1]một[/TRANSLTranslate_1][TRANSLATE_2]hai [TRANSLATE_4]bốn[/TRANSLATE_4]"
    server.ai = ai
    r = run(lines(4), server.cfg)
    assert texts(r) == ["một", "vi:第2句", "vi:第3句", "bốn"] and not r["partial"] and not r["notes"]
    assert len(server.requests) == 2


def test_ai_line_that_always_fails_keeps_source_and_resumes(server):
    server.ai = lambda body: re.sub(r"\[TRANSLATE_\d+\]vi:第3句\[/TRANSLATE_\d+\]", "", fake_ai(body))
    r = run(lines(4), server.cfg)
    assert texts(r) == ["vi:第1句", "vi:第2句", "第3句", "vi:第4句"]
    assert r["partial"] and r["untranslated"] == [2]
    server.ai, before = fake_ai, len(server.requests)
    assert not run(lines(4), server.cfg)["partial"]
    assert TAGS.findall(server.requests[before][2]["messages"][1]["content"]) == [("1", "第3句")]


def test_ai_wrong_name_gets_one_strict_retry(server):
    server.ai = lambda body: fake_ai(body) if "MUST" in body["messages"][1]["content"] else fake_ai(body).replace("Lý", "Kim")
    r = run(srt.parse(SRT), server.cfg, [("Jin", "Lý")])
    assert texts(r)[0] == "vi:Lý 来了\n走吧" and len(server.requests) == 2


def test_ai_garbage_stops_early(server):
    server.ai = lambda body: "[TRANSLATE_1]"
    with pytest.raises(UserError, match="đúng dạng"):
        run(lines(200), server.cfg)
    assert len(server.requests) <= 5


def test_rate_limit_waits_then_succeeds(server):
    server.failures = [(429, {"retry-after": "0.5"}), (503, {})]
    r = run(lines(3), server.cfg)
    assert not r["partial"] and len(server.requests) == 3
    assert server.times[1] - server.times[0] >= 0.45


def test_long_retry_after_means_out_of_quota(server):
    server.failures = [(429, {"retry-after": "77681"})]
    with pytest.raises(UserError, match="429"):
        run(lines(3), server.cfg)
    assert len(server.requests) == 1


def test_bad_key_is_reported_once_without_leaking(server):
    server.status = 401
    with pytest.raises(UserError) as e:
        run(lines(100), server.cfg)
    assert "401" in str(e.value) and KEY not in str(e.value) and len(server.requests) == 1
    with pytest.raises(UserError) as e:
        llm.test(server.cfg, KEY)
    assert "401" in str(e.value) and KEY not in str(e.value)


def test_unreachable_and_slow_server_are_told_apart(server, monkeypatch):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        closed = f"http://127.0.0.1:{s.getsockname()[1]}/v1"
    t = time.monotonic()
    with pytest.raises(UserError, match="Không nối được tới") as e:
        run(lines(100), {**server.cfg, "base_url": closed})
    assert time.monotonic() - t < 3 and "chính máy đang chạy app" in str(e.value)
    assert "Termux" in llm._connect_hint("http://192.168.100.9:8085/v1") and "Termux" not in llm._connect_hint("https://api.openai.com/v1")
    server.delay = 1
    with pytest.raises(UserError, match="chưa có trả lời"):
        run(lines(3), {**server.cfg, "timeout": 0.3})


@pytest.mark.parametrize("which", ["cfg", "gcfg"])
def test_cancel_interrupts_waiting_request(server, which):
    server.delay = 5
    job = jobs.start("t", lambda j: translator.translate(j, lines(3), getattr(server, which), KEY, []))
    deadline = time.time() + 5
    while not server.requests and time.time() < deadline:
        time.sleep(0.02)
    job.cancel()
    t = time.monotonic()
    while job.status == "running" and time.monotonic() - t < 4:
        time.sleep(0.02)
    assert job.status == "cancelled" and time.monotonic() - t < 1


# ── Biên tập lại ──
def refine(server, source, draft, cfg=None, terms=(), **kw):
    return translator.refine(jobs.Job("r"), source, draft, cfg or {**server.cfg, "method": "gtxFreeAPI"}, KEY, list(terms), **kw)


def drafts(cues):
    return [srt.Cue(c.index, c.start, c.end, c.text and f"nháp {c.index}") for c in cues]


def test_refine_sends_source_draft_names_and_context(server):
    cues = [srt.Cue(1, 0, 900, "Jin 来了"), *lines(40)[1:]]
    cfg = {**server.cfg, "method": "gtxFreeAPI", "refine_prompt": "Prompt của tôi", "batch_size": 20}
    server.ai = lambda body: fake_ai(body).replace("nháp 1[", "Lý[")
    r = refine(server, cues, drafts(cues), cfg, [("Jin", "Lý"), ("张", "Trương")])
    assert texts(r) == ["vi:Lý", *(f"vi:nháp {i}" for i in range(2, 41))] and not r["partial"]
    assert [(c["start"], c["end"]) for c in r["cues"]] == [(c.start, c.end) for c in cues]
    system, user = (m["content"] for m in server.requests[0][2]["messages"])
    assert system == "Prompt của tôi" and "Jin = Lý" in user and "张" not in user and "00:00" not in user
    assert "[SOURCE_1]Jin 来了[/SOURCE_1]\n[TRANSLATE_1]nháp 1[/TRANSLATE_1]" in user
    assert "第30句\n=> nháp 30\n[/CONTEXT]" in user and "第31句" not in user
    # Chạy lại lấy từ cache; đổi prompt hoặc bản nháp thì gọi lại.
    n = len(server.requests)
    refine(server, cues, drafts(cues), cfg, [("Jin", "Lý")])
    assert len(server.requests) == n
    refine(server, cues[1:3], drafts(cues[1:3]), {**cfg, "refine_prompt": "Khác"})
    refine(server, cues[1:2], [srt.Cue(2, 0, 1, "nháp khác")], cfg)
    assert len(server.requests) == n + 2


def test_refine_failed_cue_keeps_draft_and_skips_empty(server):
    server.ai = lambda body: re.sub(r"\[TRANSLATE_\d+\]vi:nháp 3\[/TRANSLATE_\d+\]", "", fake_ai(body))
    cues = [*lines(4), srt.Cue(5, 9000, 9900, "")]
    draft = drafts(cues)
    draft[1].text = ""  # người dùng cố ý xóa
    r = refine(server, cues, draft)
    assert texts(r) == ["vi:nháp 1", "", "nháp 3", "vi:nháp 4", ""] and r["partial"] and r["untranslated"] == [2]


def test_refine_never_loses_a_correct_name(server):
    cue = [srt.Cue(1, 0, 1, "Jin 来了")]
    server.ai = lambda body: "[TRANSLATE_1]Kim đến[/TRANSLATE_1]"
    assert texts(refine(server, cue, [srt.Cue(1, 0, 1, "Lý tới")], terms=[("Jin", "Lý")])) == ["Lý tới"]
    assert len(server.requests) == 2 and "MUST" in server.requests[1][2]["messages"][1]["content"]
    assert texts(refine(server, cue, [srt.Cue(1, 0, 1, "Kim tới")], terms=[("Jin", "Lý")])) == ["Kim đến"]


def test_refine_errors(server):
    with pytest.raises(UserError, match="cần AI"):
        refine(server, lines(1), drafts(lines(1)), server.gcfg)
    server.status = 401
    with pytest.raises(UserError, match="Biên tập thất bại") as e:
        refine(server, lines(1), drafts(lines(1)))
    assert "Google" not in str(e.value) and KEY not in str(e.value)


def test_refine_api(server):
    from videosub.api import app
    c = TestClient(app, base_url="http://127.0.0.1:11080")
    config.save_settings({"base_url": server.cfg["base_url"], "model": "fake", "method": "gtxFreeAPI"})

    def call(body):
        job = c.post("/api/refine", json=body).json()["job"]
        while (j := c.get(f"/api/jobs/{job}").json())["status"] == "running":
            time.sleep(0.02)
        return j["result"]
    cues = [x.dict() for x in lines(2)]
    assert [x["text"] for x in call({"source": cues, "cues": cues})["cues"]] == ["vi:第1句", "vi:第2句"]
    assert call({"source_text": "a\n\nb", "text": "x\n\ny"})["plain"] == "vi:x\n\nvi:y"
    r = c.post("/api/refine", json={"source": cues[:1], "cues": cues})
    assert r.status_code >= 400 and "không đối chiếu được" in r.text


# ── Google ──
def test_google_keeps_structure_and_never_gets_the_key(server):
    r = run([*srt.parse(SRT), srt.Cue(10, 7000, 8000, "<i>a < b & c\nd <b>e</b></i>")], server.gcfg)
    assert texts(r) == ["vi:Jin 来了\nvi:走吧", "", "vi:你好", "<i>vi:a < b & c\nvi:d <b>e</b></i>"] and not r["partial"]
    _, headers, body = server.requests[0]
    assert KEY not in json.dumps([headers, body]) and "authorization" not in headers
    assert body[0] == [["Jin 来了", "走吧", "你好", "a &lt; b &amp; c", "d <b>e</b>"], "auto", "vi"]


@pytest.mark.parametrize("line,parts", [
    ("<i>a", ("<i>", "a", "")), ("<b>a</b> c", ("", "<b>a</b> c", "")), ("{\\an8}<i>a</i>", ("{\\an8}<i>", "a", "</i>")),
    ("<i><b>a</b> c</i>", ("<i>", "<b>a</b> c", "</i>")), ("♪", ("", "♪", "")), ("<i></i>", ("<i></i>", "", "")),
])
def test_split_format(line, parts):
    assert srt.split_format(line) == parts


def test_google_chunk_size_and_concurrent_lines(server):
    server.delay = 0.1
    cfg = {**server.gcfg, "google_chunk_size": 30}  # mỗi câu 10 chữ: 3 câu một request
    cues = [srt.Cue(i, i, i + 1, f"{i:010}") for i in range(18)]
    assert not run(cues, {**cfg, "google_concurrent_lines": 7})["partial"]
    assert [len(b[0][0]) for _, _, b in server.requests] == [3] * 6 and server.peak == 2
    server.peak = 0
    run(cues, {**cfg, "google_concurrent_lines": 1}, use_cache=False)
    assert server.peak == 1
    long = run([srt.Cue(1, 0, 1, "x" * 99), srt.Cue(2, 1, 2, "y")], cfg)
    assert texts(long) == ["vi:" + "x" * 99, "vi:y"]


def test_google_delay_between_requests(server):
    run([srt.Cue(i, i, i + 1, f"{i:050}") for i in range(3)],
        {**server.gcfg, "google_chunk_size": 50, "google_concurrent_lines": 1, "google_delay_ms": 200})
    gaps = [b - a for a, b in zip(server.times, server.times[1:])]
    assert len(gaps) == 2 and min(gaps) >= 0.19


def test_google_short_answer_is_split_not_misaligned(server):
    server.google = lambda body: [fake_google(body)[0][:2]]  # luôn thiếu khi gửi quá 2 dòng
    r = run(lines(8), server.gcfg)
    assert texts(r) == [f"vi:第{i}句" for i in range(1, 9)] and not r["partial"]


def test_google_replaces_names_and_fixes_source_language(server):
    terms = [("唐", "Đường"), ("大唐", "Đại Đường"), ("Jin", "Lý")]
    r = run([srt.Cue(1, 0, 1, "大唐的Jin来了")], server.gcfg, terms)
    assert texts(r) == ["vi:Đại Đường的Lý来了"] and server.requests[0][2][0][1] == "zh-CN"
    assert '<span translate="no">Đại Đường</span>的' in server.requests[0][2][0][0][0]
    # Nguồn chữ Latin không đoán được: không thay tên, và nói rõ. Chọn nguồn thì thay, nhưng chỉ nguyên từ.
    cue = [srt.Cue(1, 0, 1, "Jin met Jinx")]
    r = run(cue, server.gcfg, terms)
    assert texts(r) == ["vi:Jin met Jinx"] and "chọn ngôn ngữ" in r["notes"][0]
    r = run(cue, {**server.gcfg, "source_lang": "en"}, terms)
    assert texts(r) == ["vi:Lý met Jinx"] and not r["notes"]


# ── Cài đặt ──
def test_method_defaults_to_google_until_ai_is_configured():
    def method(saved):
        config.CONFIG_FILE.write_text(json.dumps(saved))
        return config.settings()["method"]
    assert method({}) == "gtxFreeAPI" == method({"base_url": config.DEFAULTS["base_url"], "model": ""})
    assert method({"model": "m"}) == "llm" == method({"base_url": "http://localhost:8000/v1"})
    assert method({"model": "m", "method": "gtxFreeAPI"}) == "gtxFreeAPI"


def test_settings_api_round_trip_and_empty_prompt_resets():
    from videosub.api import app
    c = TestClient(app, base_url="http://127.0.0.1:11080")
    s = {k: v for k, v in c.get("/api/settings").json().items() if k in config.DEFAULTS}
    assert c.put("/api/settings", json={**s, "google_chunk_size": 900, "suggest_prompt": "Tìm tên"}).status_code == 200
    s = c.get("/api/settings").json()
    assert (s["method"], s["google_chunk_size"], s["google_concurrent_lines"], s["google_delay_ms"], s["suggest_prompt"]) == ("gtxFreeAPI", 900, 100, 200, "Tìm tên")
    s = {k: v for k, v in s.items() if k in config.DEFAULTS}
    assert c.put("/api/settings", json={**s, "suggest_prompt": " "}).json()["suggest_prompt"] == config.DEFAULT_SUGGEST_PROMPT
    assert c.put("/api/settings", json={**s, "refine_prompt": "Sửa"}).json()["refine_prompt"] == "Sửa"
    assert c.put("/api/settings", json={**s, "refine_prompt": " "}).json()["refine_prompt"] == config.DEFAULT_REFINE_PROMPT
    assert c.put("/api/settings", json={**s, "google_chunk_size": 1}).status_code == 422


# ── Gợi ý name ──
PAIRS = [("李世民到长安了。", "Lý Thế Dân đến Trường An rồi."), ("走吧", "Đi thôi"), ("我们走吧，李世民", "Chúng ta đi thôi, Lý Thế Dân"),
         ("张三！", "Trương Tam!"), ("Dr. Strange met Jin.", "Dr. Strange gặp Jin."), ("皇上驾到", "hoàng thượng giá lâm")]


def suggest(server, reply, cfg=None):
    server.ai = lambda body: reply
    return llm.suggest_names(jobs.Job("s"), PAIRS, cfg or server.cfg, KEY)


def test_suggest_drops_copied_dialogue(server):
    copied = "\n".join(f"{sep.join((a, b))}" for a, b in PAIRS for sep in ("=", " = ")) + "\n" + "\n".join(f"NGƯỜI|{a}|{b}" for a, b in PAIRS)
    r = suggest(server, copied + "\nNGƯỜI|李世民到长安了|Lý Thế Dân đến Trường An rồi\n我们走吧=Chúng ta đi thôi")
    assert r["pairs"] == [] and r["rejected"] > 0


def test_suggest_keeps_only_real_names(server):
    r = suggest(server, """<think>李世民=Sai</think>
- **NGƯỜI|李世民|Lý Thế Dân**
2. ĐỊA DANH|长安|Trường An
Jin=Jin
NGƯỜI|Dr. Strange|Dr. Strange
DANH XƯNG|皇上|Hoàng Thượng
NGƯỜI|走吧|Đi thôi
NGƯỜI|诸葛亮|Gia Cát Lượng
NGƯỜI|长安|Lý
Đây là các tên tôi tìm được.""")
    assert r["pairs"][0] == {"key": "李世民", "value": "Lý Thế Dân"}  # gặp nhiều nhất
    assert {p["key"]: p["value"] for p in r["pairs"]} == {
        "李世民": "Lý Thế Dân", "长安": "Trường An", "Jin": "Jin", "Dr. Strange": "Dr. Strange", "皇上": "hoàng thượng"}


def test_suggest_uses_prompt_from_settings_and_needs_ai(server):
    suggest(server, "", {**server.cfg, "suggest_prompt": "Prompt của tôi"})
    body = server.requests[-1][2]
    assert body["messages"][0]["content"] == "Prompt của tôi" and body["temperature"] == 0
    assert "[1]\nGốc: 李世民到长安了。\nDịch: Lý Thế Dân" in body["messages"][1]["content"]
    with pytest.raises(UserError, match="cần AI"):
        suggest(server, "", server.gcfg)
