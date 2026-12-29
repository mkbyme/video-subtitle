"""Chạy CLI subtitle-translator thật với một endpoint OpenAI-compatible giả."""
import json
import re
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from videosub import config, jobs, llm, srt, translator
from videosub.jobs import UserError

KEY = "sk-test-SECRET-12345"
pytestmark = pytest.mark.skipif(bool(translator.problem()), reason="chưa chạy setup.sh")
SRT = "5\n00:00:01,000 --> 00:00:02,000\nJin 来了\n走吧\n\n6\n00:00:03,100 --> 00:00:04,200\n\n\n9\n00:00:05,000 --> 00:00:06,000\n你好\n"


@pytest.fixture
def server():
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            srv.requests.append((self.path, self.headers.get("authorization"), body))
            with srv.guard:
                srv.running += 1
                srv.peak = max(srv.peak, srv.running)
            time.sleep(srv.delay)
            with srv.guard:
                srv.running -= 1
            prompt = body["messages"][-1]["content"]
            tags = re.findall(r"\[TRANSLATE_(\d+)\](.*?)\[/TRANSLATE_\1\]", prompt, re.S)
            out = "\n".join(f"[TRANSLATE_{n}]vi:{t.replace('Jin', 'Lý')}[/TRANSLATE_{n}]" for n, t in tags) or srv.reply
            data = json.dumps({"choices": [{"message": {"content": out}, "finish_reason": "stop"}]}).encode()
            if srv.status != 200:
                data = json.dumps({"error": {"message": f"bad key {KEY}"}}).encode()
            try:
                self.send_response(srv.status)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except OSError:
                pass

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.requests, srv.delay, srv.status, srv.reply = [], 0, 200, "OK"
    srv.guard, srv.running, srv.peak = threading.Lock(), 0, 0
    srv.cfg = {**config.DEFAULTS, "base_url": f"http://127.0.0.1:{srv.server_port}/v1", "model": "fake", "temperature": 0.4}
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv
    srv.shutdown()


def processes(env=False):
    """Dòng lệnh (và env) của mọi tiến trình đọc được."""
    out = b""
    for p in Path("/proc").glob("[0-9]*"):
        for f in ("cmdline", "environ")[:1 + env]:
            try:
                out += (p / f).read_bytes().replace(b"\0", b" ") + b"\n"
            except OSError:
                pass
    return out.decode("utf-8", "replace")


def leftovers():
    return list(Path(tempfile.gettempdir()).glob("videosub-*"))


def test_translate_preserves_structure_and_sends_settings(server):
    job = jobs.Job("t")
    cues = srt.parse(SRT)
    r = translator.translate(job, cues, server.cfg, KEY, [("Jin", "Lý")])
    assert [(c["index"], c["start"], c["end"]) for c in r["cues"]] == [(5, 1000, 2000), (6, 3100, 4200), (9, 5000, 6000)]
    assert r["cues"][0]["text"] == "vi:Lý 来了\nvi:走吧" and r["cues"][1]["text"] == "" and not r["partial"]
    path, auth, body = server.requests[0]
    assert (path, auth) == ("/v1/chat/completions", f"Bearer {KEY}")
    assert body["model"] == "fake" and body["temperature"] == 0.4
    assert body["messages"][0]["content"] == config.DEFAULT_PROMPT
    assert "Jin" in body["messages"][1]["content"] and "Lý" in body["messages"][1]["content"]
    assert not leftovers()
    # Lần hai lấy từ cache; đổi map hoặc tắt cache thì gọi lại.
    n = len(server.requests)
    translator.translate(job, cues, server.cfg, KEY, [("Jin", "Lý")])
    assert len(server.requests) == n
    translator.translate(job, cues, server.cfg, KEY, [("Jin", "Lý")], use_cache=False)
    assert len(server.requests) > n
    assert KEY not in (config.CACHE_DIR / "translate-cache.json").read_text()


@pytest.mark.parametrize("n", [1, 3])
def test_translate_concurrency(server, n):
    server.delay = 0.3
    cues = [srt.Cue(i, i * 1000, i * 1000 + 900, f"第{i}句") for i in range(1, 13)]
    cfg = {**server.cfg, "batch_size": 2, "translate_concurrency": n}
    r = translator.translate(jobs.Job("t"), cues, cfg, KEY, [])
    assert [c["text"] for c in r["cues"]] == [f"vi:第{i}句" for i in range(1, 13)]
    assert server.peak == n


def test_bad_key_is_reported_without_leaking(server):
    server.status = 401
    with pytest.raises(UserError) as e:
        translator.translate(jobs.Job("t"), srt.parse(SRT), server.cfg, KEY, [])
    assert "401" in str(e.value) or "bad key" in str(e.value)
    assert KEY not in str(e.value)
    with pytest.raises(UserError) as e:
        llm.test(server.cfg, KEY)
    assert "401" in str(e.value) and KEY not in str(e.value)


def test_cancel_stops_cli_and_key_not_in_process_list(server):
    server.delay = 30
    job = jobs.start("t", lambda j: translator.translate(j, srt.parse(SRT), server.cfg, KEY, []))
    deadline = time.time() + 30
    while not server.requests and time.time() < deadline:
        time.sleep(0.1)
    assert f"-i {tempfile.gettempdir()}/videosub-" in processes()
    assert KEY not in processes(env=True)
    job.cancel()
    deadline = time.time() + 10
    while job.status == "running" and time.time() < deadline:
        time.sleep(0.1)
    assert job.status == "cancelled"
    assert not leftovers()
    assert f"-i {tempfile.gettempdir()}/videosub-" not in processes()


def test_suggest_only_returns_names_seen_in_text(server):
    server.reply = "<think>x</think>\n- 李世民=Lý Thế Dân\n张三=Trương Tam\nkhông phải cặp"
    pairs = [("李世民来了", "Lý Thế Dân đến rồi")]
    assert llm.suggest_names(jobs.Job("s"), pairs, server.cfg, KEY) == [{"key": "李世民", "value": "Lý Thế Dân"}]
    assert llm.test({**server.cfg}, KEY)["reply"].startswith("<think>")
