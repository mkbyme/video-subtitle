import os
import threading
import time

import numpy as np
import pytest

from videosub import api, config, tts
from videosub.jobs import Cancelled, Job, UserError


class FakeEngine:
    _lock = threading.RLock()


class FakeTTS:
    """Mỗi câu "đọc" ra số mẫu bằng độ dài câu, nên nhận ra được clip thuộc câu nào."""
    sample_rate = 48_000
    delay = 0.05

    def __init__(self, mode="v3turbo", threads=0, backend="onnx"):
        self.mode, self.threads, self.backend, self.engine = mode, threads, backend, FakeEngine()
        self.calls, self.running, self.peak, self.closed = [], 0, 0, False
        self.guard = threading.Lock()

    def get_preset_voice(self, voice):
        if voice != "v":
            raise ValueError(voice)
        return {"speaker_emb": [1.0]}

    def infer(self, text, voice, **kw):
        with self.guard:
            self.calls.append(text)
            self.running += 1
            self.peak = max(self.peak, self.running)
        time.sleep(self.delay)
        assert not self.closed
        with self.guard:
            self.running -= 1
        if "hỏng" in text:
            raise RuntimeError("bể")
        return np.zeros(len(text) * 100, dtype=np.float32)

    def close(self):
        assert not self.running
        self.closed = True


@pytest.fixture
def fake(monkeypatch):
    import sys
    import types
    made = []
    opts = {}

    def make(mode, threads):
        made.append(FakeTTS(mode, threads, **opts))
        return made[-1]

    monkeypatch.setitem(sys.modules, "vieneu", types.SimpleNamespace(Vieneu=make))
    monkeypatch.setattr(tts, "available", lambda kind: True)
    monkeypatch.setattr(tts, "_tts", None)
    monkeypatch.setattr(tts, "_kind", "")
    monkeypatch.setattr(config, "tts_plan", lambda: (4, 1))
    made_opts = types.SimpleNamespace(made=made, opts=opts)
    yield made_opts
    assert tts._active == 0


def read(texts, job=None, **kw):
    cues = [{"index": i + 1, "start": i * 1000, "end": i * 1000 + 900, "text": t} for i, t in enumerate(texts)]
    body = api.RenderIn(cues=cues, voice="v", **kw)
    return api._read_cues(job or Job("render"), body, [c.cue() for c in body.cues])


def test_reads_in_parallel_and_keeps_order(fake):
    texts = ["a" * n for n in (9, 3, 7, 1, 5, 8, 2, 6)]
    clips = read(texts)
    assert [api.sf.info(p).frames for p in clips] == [len(t) * 100 for t in texts]
    assert 1 < fake.made[0].peak <= 4
    assert not list(config.TTS_CACHE_DIR.glob("*.part"))


def test_same_text_is_read_once(fake):
    clips = read(["Đi thôi", "…", "<i>Đi  thôi</i>", "Đi thôi"])
    assert fake.made[0].calls == ["Đi thôi"]
    assert clips[1] is None and clips[0] == clips[2] == clips[3]


def test_error_names_the_cue(fake):
    with pytest.raises(UserError, match="câu 2: bể"):
        read(["một", "hỏng rồi", "ba"])


def test_cancel_drops_pending_cues(fake):
    job = Job("render")
    threading.Timer(0.12, job.cancel).start()
    with pytest.raises(Cancelled):
        read([f"câu số {i}" for i in range(200)], job)
    assert len(fake.made[0].calls) < 50


def test_backend_without_parallel_support_runs_one_at_a_time(fake):
    fake.opts["backend"] = "pytorch"
    read([f"câu {i}" for i in range(5)])
    assert fake.made[0].peak == 1


def test_switching_model_waits_for_running_clips(fake, monkeypatch):
    monkeypatch.setattr(FakeTTS, "delay", 0.4)
    job = Job("a")
    t = threading.Thread(target=tts.clip, args=(job, "v3turbo", "v", "đang đọc", {"temperature": 0.8}),
                         kwargs={"preview": False})
    t.start()
    time.sleep(0.1)
    assert tts.clip(Job("b"), "v3nano", "v", "câu khác", {}, preview=True)
    t.join()
    first, second = fake.made
    assert first.closed and second.mode == "v3nano" and first.calls == ["đang đọc"]


@pytest.mark.parametrize("env, plan", [
    ({}, (4, 1)),
    ({"VIDEOSUB_TTS_CORES": "8"}, (8, 1)),
    ({"VIDEOSUB_TTS_WORKERS": "2"}, (2, 3)),
    ({"VIDEOSUB_TTS_CORES": "4", "VIDEOSUB_TTS_WORKERS": "9"}, (4, 1)),
    ({"VIDEOSUB_TTS_CORES": "abc", "VIDEOSUB_TTS_WORKERS": "-1"}, (4, 1)),
])
def test_tts_plan(monkeypatch, env, plan):
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(16)), raising=False)
    for k in ("VIDEOSUB_TTS_CORES", "VIDEOSUB_TTS_WORKERS"):
        monkeypatch.delenv(k, raising=False)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    assert config.tts_plan() == plan


@pytest.mark.parametrize("saved, plan", [
    ({"tts_cores": 8}, (8, 1)),
    ({"tts_cores": 6, "tts_workers": 2}, (2, 5)),
    ({"tts_workers": 9}, (3, 1)),            # không vượt số core
    ({"tts_cores": 99, "tts_workers": 1}, (1, 16)),
])
def test_saved_settings_win_over_env(monkeypatch, saved, plan):
    monkeypatch.setattr(os, "sched_getaffinity", lambda pid: set(range(16)), raising=False)
    monkeypatch.setenv("VIDEOSUB_TTS_CORES", "3")
    monkeypatch.delenv("VIDEOSUB_TTS_WORKERS", raising=False)
    config.save_settings(saved)
    assert config.tts_plan() == plan
    assert config.public_settings()["tts_plan"] == {"workers": plan[0], "cores": sum(plan) - 1}


def test_new_thread_count_reloads_model_only_when_idle(fake, monkeypatch):
    read(["một"])
    monkeypatch.setattr(config, "tts_plan", lambda: (2, 3))
    with tts._use("v3turbo", Job("a")), tts._use("v3turbo", Job("b")):
        assert len(fake.made) == 2  # lượt đầu nạp lại, lượt sau dùng chung
        monkeypatch.setattr(config, "tts_plan", lambda: (4, 1))
        with tts._use("v3turbo", Job("c")):
            assert len(fake.made) == 2
    read(["hai"])
    assert [t.threads for t in fake.made] == [1, 3, 1] and fake.made[1].closed


def test_openblas_is_limited_before_numpy_loads():
    assert os.environ.get("OPENBLAS_NUM_THREADS")
