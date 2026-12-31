import io
import threading

import numpy as np
import pytest
import soundfile as sf

from videosub import separate
from videosub.jobs import Cancelled, Job, UserError
from videosub.separate import CHUNK, SR, Stem

TOTAL = round(CHUNK * 2.4)


@pytest.fixture
def source(tmp_path):
    x = np.random.default_rng(1).normal(0, 0.1, (TOTAL, 2)).astype(np.float32)
    sf.write(tmp_path / "a.wav", x, SR, "PCM_16")
    return tmp_path / "a.wav", {"acodec": "pcm", "duration": TOTAL / SR}


@pytest.fixture
def calls(monkeypatch):
    """Model giả coi mọi thứ là âm nền, nên kết quả phải y như âm gốc."""
    seen = []

    def infer(job, x):
        assert x.shape == (2, 1, 512, 1024)
        seen.append(1)
        return np.zeros_like(x), np.ones_like(x)

    monkeypatch.setattr(separate, "infer", infer)
    return seen


def test_all_background_gives_back_the_original(source, calls):
    stem = Stem(*source)
    stem.ensure(Job("s"))
    a, b = sf.read(source[0], dtype="int16")[0], sf.read(stem.background, dtype="int16")[0]
    assert a.shape == b.shape == (TOTAL, 2)
    assert np.abs(a.astype(int) - b).max() <= 1   # kể cả ở chỗ nối khối và hai đầu
    parts = [sf.read(io.BytesIO(stem.chunk(k, 0)), dtype="int16")[0] for k in range(stem.chunks)]
    assert np.array_equal(np.concatenate(parts), b)


def test_only_missing_chunks_are_processed(source, calls):
    stem = Stem(*source)
    stem.ensure(Job("s"), CHUNK / SR + 1, 2)
    assert stem.state()["done"] == "010" and len(calls) == 1
    stem.ensure(Job("s"))
    stem.ensure(Job("s"))
    assert stem.state()["done"] == "111" and len(calls) == 3


def test_whole_video_starts_at_the_playing_position(source, monkeypatch):
    order = []
    monkeypatch.setattr(Stem, "_process", lambda self, job, k: (order.append(k), self.done.__setitem__(k, True)))
    stem = Stem(*source)
    stem.position = CHUNK / SR + 1
    stem.ensure(Job("s"))
    assert order == [1, 2, 0]


def test_keep_leaves_part_of_the_voice(source, monkeypatch):
    monkeypatch.setattr(separate, "infer", lambda job, x: (np.ones_like(x), np.zeros_like(x)))
    stem = Stem(*source)
    stem.ensure(Job("s"))
    voice = sf.read(source[0], dtype="float64")[0][:CHUNK]
    kept = sf.read(io.BytesIO(stem.chunk(0, 0.25)), dtype="float64")[0]
    assert kept.std() / voice.std() == pytest.approx(0.25, abs=0.01)


def test_cancel_and_errors(source, calls, tmp_path):
    job = Job("s")
    job.cancel()
    stem = Stem(*source)
    with pytest.raises(Cancelled):
        stem.ensure(job)
    assert not calls and stem.usable() and separate._users == 0
    with pytest.raises(UserError, match="không có tiếng"):
        Stem(source[0], {"acodec": None, "duration": 1})
    (tmp_path / "bad.mp4").write_text("x")
    bad = Stem(tmp_path / "bad.mp4", {"acodec": "aac", "duration": 1})
    with pytest.raises(UserError):
        bad.ensure(Job("s"))
    assert not bad.usable()


def test_model_is_loaded_once_and_released(source, monkeypatch, tmp_path):
    made = []

    class Session:
        def __init__(self, path, opts, providers):
            made.append(path)

        def run(self, _, feed):
            return [np.ones_like(feed["x"])]

    import onnxruntime
    monkeypatch.setattr(onnxruntime, "InferenceSession", Session)
    monkeypatch.setattr(separate.store, "fetch", lambda job, path, want, name: path)
    stem = Stem(*source)
    threads = [threading.Thread(target=stem.ensure, args=(Job("s"),)) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert stem.done.all() and len(made) == 2 and separate._sessions is None
