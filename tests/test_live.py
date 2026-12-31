"""Lồng tiếng trong khi xem: thứ tự đọc, xếp dần và API."""
import io
import random
import time

import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from videosub import api, config, jobs, live, separate, timeline
from videosub.srt import Cue
from test_tts import FakeTTS, fake  # noqa: F401

SR = 1000


def make(starts, length=900):
    return [Cue(i + 1, s, s + length, f"câu {i}") for i, s in enumerate(starts)]


def feed(cues, lengths, total, order, mode="speed_push"):
    """Đưa độ dài từng câu theo `order`, xếp dần như phiên live."""
    known, idx = [None] * len(cues), sorted(range(len(cues)), key=lambda i: cues[i].start)
    begin, cursor, placed = 0, 0, []
    for i in order:
        known[i] = lengths[i]
        new, begin = timeline.plan_ready(cues, known, idx, begin, cursor, SR, total, mode)
        if new:
            cursor = new[-1].at + new[-1].length
        placed += new
    return placed


@pytest.mark.parametrize("mode", timeline.MODES)
def test_incremental_placement_matches_full_plan(mode):
    rng = random.Random(5)
    for _ in range(60):
        # Có câu cùng mốc, câu không tiếng, câu quá dài và câu nằm sau khi video hết.
        cues = make([rng.choice([0, 30, 60, 200, 1500, 3000, 6000]) + 1000 * rng.randrange(8) for _ in range(12)])
        lengths = [rng.choice([0, 300, 900, 2500]) for _ in cues]
        order = list(range(len(cues)))
        rng.shuffle(order)
        # Câu không tiếng được biết trước ngay từ đầu.
        order.sort(key=lambda i: lengths[i] > 0)
        assert feed(cues, lengths, 9000, order, mode) == timeline.plan(cues, lengths, SR, 9000, mode)


def test_placement_waits_for_the_next_unread_cue_and_same_start_group():
    cues = make([0, 1000, 2000, 2050, 4000])
    idx = list(range(5))
    placed, begin = timeline.plan_ready(cues, [500, None, 500, 500, 500], idx, 0, 0, SR, 9000, "push")
    assert [p.cue for p in placed] == [0] and begin == 1
    placed, begin = timeline.plan_ready(cues, [500, 500, 500, None, 500], idx, 1, 500, SR, 9000, "push")
    assert [p.cue for p in placed] == [1] and begin == 2


def test_picker_reads_from_the_playing_position():
    p = live.Picker(make([0, 1000, 2000, 3000, 4000]), 2.0)
    assert [p.take(), p.take()] == ["câu 2", "câu 3"]
    p.seek(1.0)
    assert [p.take(), p.take(), p.take(), p.take()] == ["câu 1", "câu 4", "câu 0", None]


@pytest.fixture
def client(fake, tmp_path):  # noqa: F811
    api._media["m"] = {"path": tmp_path / "v.mp4", "name": "v", "info": {"duration": 12.0, "acodec": None}}
    yield TestClient(api.app, base_url="http://localhost")
    for s in api._lives.values():
        s.job.cancel()
        while s.job.status == "running":
            time.sleep(0.01)
    api._lives.clear()
    api._media.clear()


def start(client, n=10, position=0):
    cues = [{"index": i + 1, "start": i * 1000, "end": i * 1000 + 900, "text": f"câu số {i}"} for i in range(n)]
    r = client.post("/api/live", json={"cues": cues, "media": "m", "voice": "v", "position": position})
    assert r.status_code == 200, r.text
    return r.json()["job"]


def wait_for(check):
    for _ in range(300):
        if value := check():
            return value
        time.sleep(0.02)
    raise AssertionError("quá lâu")


def loud(monkeypatch):
    import numpy as np
    monkeypatch.setattr(FakeTTS, "infer", lambda self, text, voice, **kw: (
        time.sleep(self.delay), np.full(24_000, 0.3, dtype=np.float32))[1])


def test_listens_while_rendering_then_gives_full_track(client, monkeypatch):
    loud(monkeypatch)
    monkeypatch.setattr(config, "tts_plan", lambda: (1, 1))
    monkeypatch.setattr(FakeTTS, "delay", 0.15)
    job = start(client)
    get = lambda gen=-1, after=0: client.get(f"/api/live/{job}?gen={gen}&after={after}").json()  # noqa: E731
    first = wait_for(lambda: (s := get())["clips"] and s)
    assert client.get(f"/api/jobs/{job}").json()["status"] == "running" and 0 < first["ready"] < 12
    x, sr = sf.read(io.BytesIO(client.get(f"/api/live/{job}/clip/0/0").content))
    assert sr == 48_000 and len(x) / sr == pytest.approx(first["clips"][0]["length"])
    done = wait_for(lambda: (j := client.get(f"/api/jobs/{job}").json())["status"] == "done" and j)
    assert done["result"]["duration"] == 12 and done["result"]["track"] in api._tracks
    assert get()["ready"] == 12 and len(get(0, 4)["clips"]) == 6
    assert get(7, 4)["after"] == 0   # lượt lạ: gửi lại từ đầu


def test_seek_reorders_and_drops_old_clips(client, monkeypatch):
    loud(monkeypatch)
    monkeypatch.setattr(config, "tts_plan", lambda: (1, 1))
    monkeypatch.setattr(FakeTTS, "delay", 0.1)
    job = start(client, 12)
    s = client.post(f"/api/live/{job}/seek", json={"position": 8.0}).json()
    assert s["gen"] == 1 and s["ready"] == 8
    s = wait_for(lambda: (s := client.get(f"/api/live/{job}").json())["clips"] and s)
    assert s["clips"][0]["at"] == 8
    assert client.get(f"/api/live/{job}/clip/0/0").status_code == 404


def test_new_session_cancels_the_old_one(client, monkeypatch):
    monkeypatch.setattr(FakeTTS, "delay", 0.1)
    old = start(client, 40)
    new = start(client, 3)
    assert list(api._lives) == [new] and jobs.get(old).cancelled
    assert client.get(f"/api/live/{old}").status_code == 400
    wait_for(lambda: jobs.get(old).status != "running")


def test_separate_api(client, monkeypatch, tmp_path):
    import numpy as np
    monkeypatch.setattr(separate, "infer", lambda job, x: (np.zeros_like(x), np.ones_like(x)))
    assert client.post("/api/media/m/separate", json={}).status_code == 400   # video không tiếng
    sf.write(tmp_path / "a.wav", np.full((separate.SR * 12, 2), 0.1), separate.SR)
    api._media["m"].update(path=tmp_path / "a.wav", info={"duration": 12.0, "acodec": "pcm"})
    assert client.get("/api/media/m/stem").status_code == 400
    job = client.post("/api/media/m/separate", json={"position": 10}).json()["job"]
    done = wait_for(lambda: (j := client.get(f"/api/jobs/{job}").json())["status"] == "done" and j)
    assert done["result"]["done"] == "11"
    assert client.get("/api/media/m/stem").json()["done"] == "11"
    x, sr = sf.read(io.BytesIO(client.get("/api/media/m/stem/1?strip_db=12").content))
    assert sr == separate.SR and len(x) == 12 * sr - separate.CHUNK
    assert client.get("/api/media/m/stem/2").status_code == 404
