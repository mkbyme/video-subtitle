"""Nhận dạng: gom câu, kho model trên server, tách audio. Không cần mạng."""
import hashlib
import json
import re
import subprocess
import threading
import wave
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from videosub import api, jobs, media, srt, stt, translator
from videosub.jobs import Cancelled, Job, UserError


def words(*items):
    return [dict(zip(("text", "start", "end", "join"), i)) for i in items]


def texts(cues):
    return [c.text for c in cues]


# ── Gom câu ──

def test_cues_break_at_sentence_end_and_pause():
    cues = stt.to_cues(words(("Twenty", .1333, .3), ("dan", .3, .5), ("per", .5, .7), ("mu!", .7, .9334), ("Dead", 1.2666, 1.6),
                             ("serious.”", 1.6, 2.3), ("And", 2.4, 2.6), ("then", 4.0, 4.9)))
    assert texts(cues) == ["Twenty dan per mu!", "Dead serious.”", "And", "then"]
    assert srt.dump(cues).startswith("1\n00:00:00,133 --> 00:00:00,933\nTwenty dan per mu!\n\n2\n00:00:01,267 -->")
    assert cues[2].end == 3100  # câu quá ngắn được kéo dài
    assert srt.parse(srt.dump(cues)) == cues


def test_cues_keep_abbreviations_together():
    assert texts(stt.to_cues(words(("Mr.", 0, .2), ("J.", .2, .3), ("Smith", .3, .6), ("left.", .6, 1), ("Bye.", 1, 1.3)))) == ["Mr. J. Smith left.", "Bye."]


def test_cues_join_chinese_and_mixed_text():
    cues = stt.to_cues(words(("你", 0, .1), ("好", .1, .2, True), ("吗？", .2, .4, True), ("我", .5, .6), ("用", .6, .7, True), ("iPhone", .7, 1), ("。", 1, 1.1, True)))
    assert texts(cues) == ["你好吗？", "我用 iPhone。"]


@pytest.mark.parametrize("word,join,limit,comma", [("hello", False, 84, ","), ("字", True, 28, "，")])
def test_long_speech_is_split(word, join, limit, comma):
    cues = stt.to_cues(words(*((word + (comma if i % 9 == 8 else ""), i * .25, i * .25 + .25, join) for i in range(200))))
    assert all(c.end - c.start <= 7000 and len(c.text) <= limit for c in cues)
    assert "".join(texts(cues)).replace(" ", "").replace(comma, "") == word * 200
    assert min(len(c.text) for c in cues) > limit / 6  # không vụn
    assert sum(c.text.endswith(comma) for c in cues) > len(cues) / 2


def test_cues_never_overlap_even_with_bad_times():
    cues = stt.to_cues(words(("aa.", 1, 1), ("bb.", 1, 1), ("cc.", 1.01, 1.5), (" ", 2, 2), ("dd.", 1.2, 1.3)))
    assert len(cues) == 4 and [c.index for c in cues] == [1, 2, 3, 4]
    assert all(c.start < c.end for c in cues) and all(a.end <= b.start for a, b in zip(cues, cues[1:]))
    assert stt.to_cues([]) == []


# ── Danh mục ──

def test_catalog_is_consistent():
    for code, x in stt.LANGS.items():
        assert x["model"] in stt.FILES and re.fullmatch(api.LANG, x["translate"]) and x["translate"] in translator.LANG_NAMES, code
    for f in stt.FILES.values():
        assert len(f["sha256"]) == 64 and f["size"] > 0 and re.search(r"/[0-9a-f]{40}/", f["url"])


# ── Kho model ──

@pytest.fixture
def store(monkeypatch):
    """Server giả thay Hugging Face; đếm số lần bị gọi."""
    body = b"x" * 3_000_000
    state = type("S", (), {"hits": 0, "body": body, "gate": None})()

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            state.hits += 1
            self.send_response(200)
            self.send_header("Content-Length", str(len(state.body)))
            self.end_headers()
            try:
                self.wfile.write(state.body[:1000])
                self.wfile.flush()
                if state.gate:
                    state.gate.wait(5)
                self.wfile.write(state.body[1000:])
            except OSError:
                pass

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    info = {"size": len(body), "sha256": hashlib.sha256(body).hexdigest(), "url": f"http://127.0.0.1:{server.server_port}/m"}
    monkeypatch.setattr(stt, "FILES", {n: info for n in ("m.gz", stt.VAD, stt.WASM, stt.WASM_RELAXED)})
    monkeypatch.setattr(stt, "_locks", {n: threading.Lock() for n in stt.FILES})
    monkeypatch.setattr(stt, "LANGS", {"en": {"code": "en", "model": "m.gz"}})
    monkeypatch.setattr(stt, "_verified", set())
    yield state
    server.shutdown()
    server.server_close()


def leftovers():
    return [p.name for p in stt._path("m.gz").parent.glob("*")]


def test_asset_downloads_once(store):
    path = stt.asset(Job("t"), "m.gz")
    assert path.read_bytes() == store.body
    stt._verified.clear()  # như vừa khởi động lại app
    assert stt.asset(Job("t"), "m.gz") == path and store.hits == 1


def test_parallel_requests_share_one_download(store):
    store.gate = threading.Event()
    threads = [threading.Thread(target=stt.asset, args=(Job("t"), "m.gz")) for _ in range(4)]
    [t.start() for t in threads]
    threading.Timer(.5, store.gate.set).start()
    [t.join() for t in threads]
    assert store.hits == 1 and stt.cached("m.gz")


def test_bad_content_is_not_kept(store):
    store.body = b"y" * len(store.body)
    with pytest.raises(UserError, match="không đúng nội dung"):
        stt.asset(Job("t"), "m.gz")
    assert leftovers() == []


def test_corrupted_cache_is_downloaded_again(store):
    path = stt.asset(Job("t"), "m.gz")
    path.write_bytes(b"z" * len(store.body))
    stt._verified.clear()
    assert stt.asset(Job("t"), "m.gz").read_bytes() == store.body and store.hits == 2


def test_cancel_leaves_no_partial_file(store):
    store.gate, job = threading.Event(), Job("t")
    threading.Timer(.3, lambda: (job.cancel(), store.gate.set())).start()
    with pytest.raises(Cancelled):
        stt.asset(job, "m.gz")
    assert leftovers() == []


def test_asset_route(store):
    c = TestClient(api.app, base_url="http://localhost")
    assert c.get("/api/stt/asset/m.gz").status_code == 404  # chưa tải: không tự tải
    assert c.get("/api/stt/asset/..%2F..%2Fconfig.local.json").status_code == 404
    stt.asset(Job("t"), "m.gz")
    r = c.get("/api/stt/asset/m.gz")
    assert r.content == store.body and "immutable" in r.headers["cache-control"]
    assert c.get("/api/state").headers["cache-control"] == "no-cache"
    assert c.post("/api/stt/download", json={"lang": "xx"}).status_code == 400
    assert store.hits == 1


# ── Audio ──

def ff(*args):
    subprocess.run(["ffmpeg", "-v", "error", *map(str, args)], check=True)


def test_extract_keeps_timeline(tmp_path):
    late = tmp_path / "late.mkv"  # tiếng bắt đầu sau hình 1 giây
    ff("-f", "lavfi", "-i", "color=s=64x64:r=25:d=4", "-itsoffset", "1", "-f", "lavfi", "-i", "sine=f=400:d=2:r=44100", "-map", "0", "-map", "1",
       "-c:v", "libx264", "-c:a", "aac", late)
    out = tmp_path / "a.wav"
    stt.extract(Job("t"), late, media.probe(late), out)
    assert out.read_bytes()[36:40] == b"data"  # stt-worker.js dựa vào header 44 byte
    with wave.open(str(out)) as w:
        assert (w.getnchannels(), w.getframerate(), w.getsampwidth()) == (1, 16000, 2)
        assert w.getnframes() / 16000 == pytest.approx(3, abs=.1)
        assert max(w.readframes(14000)) == 0  # giây đầu im lặng


def test_audio_only_and_silent_files(tmp_path):
    mp3, mute = tmp_path / "a.mp3", tmp_path / "v.mp4"
    ff("-f", "lavfi", "-i", "sine=d=1", mp3)
    ff("-f", "lavfi", "-i", "color=s=64x64:r=25:d=1", "-c:v", "libx264", mute)
    with pytest.raises(UserError):
        media.probe(mp3)
    assert media.probe(mp3, audio_only=True)["vcodec"] is None
    with pytest.raises(UserError, match="không có tiếng"):
        stt.extract(Job("t"), mute, media.probe(mute), tmp_path / "x.wav")


def test_open_for_stt_then_view(tmp_path):
    video, mp3 = tmp_path / "v.mkv", tmp_path / "a.mp3"
    ff("-f", "lavfi", "-i", "color=s=64x64:r=25:d=1", "-c:v", "libx264", "-pix_fmt", "yuv420p", video)
    ff("-f", "lavfi", "-i", "sine=d=1", mp3)
    c = TestClient(api.app, base_url="http://localhost")

    def run(url, body=None):
        r = c.post(url, json=body)
        assert r.status_code == 200, r.text
        job = jobs.get(r.json()["job"])
        for _ in range(200):
            if job.status != "running":
                break
            threading.Event().wait(.05)
        assert job.status == "done", job.error
        return json.loads(json.dumps(job.result))

    m = run("/api/media/open", {"path": str(video), "stt": True})
    assert "url" not in m
    assert run(f"/api/media/{m['id']}/view")["proxy"] is True
    a = run("/api/media/open", {"path": str(mp3), "stt": True})
    assert c.post(f"/api/media/{a['id']}/view").status_code == 400
    r = c.post("/api/stt/cues", json=[{"text": "Hi.", "start": 0, "end": 1}])
    assert r.json()["cues"] == [{"index": 1, "start": 0, "end": 1000, "text": "Hi."}]
