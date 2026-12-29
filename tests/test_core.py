import numpy as np
import pytest
import soundfile as sf
from fastapi.testclient import TestClient

from videosub import config, llm, names, srt, timeline
from videosub.jobs import UserError
from videosub.srt import Cue

SR = 1000  # 1 mẫu = 1 ms


# ── SRT ──
def test_srt_keeps_index_timing_and_line_breaks():
    text = "\ufeff7\r\n00:00:01,000 --> 00:00:02,500\r\nMột\r\nhai\r\n\r\n9\r\n00:00:03.5 --> 00:00:04,000\r\n<i>Ba</i>\r\n"
    cues = srt.parse(text)
    assert [(c.index, c.start, c.end, c.text) for c in cues] == [(7, 1000, 2500, "Một\nhai"), (9, 3500, 4000, "<i>Ba</i>")]
    assert srt.parse(srt.dump(cues)) == cues
    assert srt.spoken("<i>Ba</i>\n{\\an8}bốn ♪") == "Ba bốn"


def test_srt_numeric_text_and_empty_cue():
    cues = srt.parse("1\n00:00:01,000 --> 00:00:02,000\n2024\n\n2\n00:00:02,000 --> 00:00:03,000\n\n3\n00:00:03,000 --> 00:00:04,000\nx\n")
    assert [c.text for c in cues] == ["2024", "", "x"]


def test_plain_round_trip_keeps_blank_lines():
    text = "a\n\n  b\nc"
    assert srt.to_plain(srt.from_plain(text), text) == "a\n\nb\nc"


# ── Name map ──
def test_names_crud_and_validation():
    names.save("vi", "lich_su", "# ghi chú\nJin=Lý\nA=B=C\n")
    assert names.parse(names.read("vi", "lich_su")) == ([("Jin", "Lý"), ("A", "B=C")], [])
    assert "# ghi chú" in names.read("vi", "lich_su")
    with pytest.raises(UserError, match="đã tồn tại"):
        names.save("vi", "lich_su", "", create=True)
    with pytest.raises(UserError, match="dòng 1.*dòng 2.*dòng 4"):
        names.save("vi", "lich_su", "sai\n=x\nJin=1\nJin=2")
    assert "Jin=Lý" in names.read("vi", "lich_su")  # lưu lỗi không làm hỏng file cũ
    names.rename("vi", "lich_su", "cổ trang")
    assert names.list_all() == {"vi": ["cổ trang"]}
    names.delete("vi", "cổ trang")
    assert names.list_all() == {"vi": []}


@pytest.mark.parametrize("lang,domain", [("..", "x"), ("vi", "../x"), ("vi", "a/b"), ("vi", ""), ("vi", ".hidden"), ("vi/..", "x")])
def test_names_rejects_traversal(lang, domain):
    with pytest.raises(UserError):
        names.save(lang, domain, "a=b")


# ── Cấu hình / key ──
def test_key_masked_redacted_and_private(monkeypatch):
    config.save_settings({"model": "m"}, "sk-verysecretkey1234")
    pub = config.public_settings()
    assert pub["has_key"] and "secret" not in str(pub)
    assert config.CONFIG_FILE.stat().st_mode & 0o777 == 0o600
    assert config.redact("lỗi sk-verysecretkey1234") == "lỗi ***"
    config.save_settings({"model": "m2"})
    assert config.api_key()[0] == "sk-verysecretkey1234"
    config.save_settings({}, "")
    assert config.api_key() == ("", "")
    monkeypatch.setenv("OPENAI_API_KEY", "env-key")
    assert config.api_key() == ("env-key", "OPENAI_API_KEY")


@pytest.mark.parametrize("url,want", [
    ("http://localhost:11434", "http://localhost:11434/v1/chat/completions"),
    ("https://openrouter.ai/api/v1/", "https://openrouter.ai/api/v1/chat/completions"),
    ("https://x.y/v1/chat/completions", "https://x.y/v1/chat/completions"),
])
def test_endpoint(url, want):
    assert llm.endpoint(url) == want


def test_api_only_accepts_localhost():
    from videosub.api import app
    c = TestClient(app, base_url="http://127.0.0.1:11080")
    assert c.get("/api/settings").status_code == 200
    assert c.get("/api/settings", headers={"host": "evil.com"}).status_code == 403
    assert c.post("/api/llm/test", headers={"origin": "http://evil.com"}).status_code == 403
    assert c.get("/api/file/..%2f..%2fetc%2fpasswd").status_code == 404


def test_password_opens_lan_access(monkeypatch):
    from videosub import api
    monkeypatch.setattr(api, "PASSWORD", "mật khẩu")
    c = TestClient(api.app, base_url="http://192.168.1.5:11080")
    assert c.get("/").status_code == 401
    assert c.get("/api/settings", auth=("x", "sai")).status_code == 401
    assert c.get("/api/settings", headers={"authorization": "Basic !"}).status_code == 401
    ok = ("x", "mật khẩu".encode())
    assert c.get("/api/settings", auth=ok).status_code == 200
    assert c.get("/api/settings", auth=ok, headers={"origin": "http://evil.com"}).status_code == 403


# ── Timeline ──
def cue(a, b):
    return Cue(1, a, b, "x")


def check(placed, total):
    pos = 0
    for p in placed:
        assert p.at >= pos and p.at + p.length <= total
        pos = p.at + p.length


def test_fits_without_speedup_using_gap():
    p, _ = timeline.plan([cue(0, 500), cue(1000, 1500)], [900, 100], SR, 2000, "speed_push")
    assert (p.speed, p.length, p.flags) == (1.0, 900, [])


def test_speed_push_speeds_then_shifts():
    a, b = timeline.plan([cue(0, 1000), cue(1000, 3000)], [1800, 500], SR, 4000, "speed_push", 1.5)
    assert (a.speed, a.length) == (1.5, 1200)
    assert (b.at, b.shift) == (1200, 0.2) and "shifted" in b.flags


def test_speed_cut_never_shifts():
    a, b = timeline.plan([cue(0, 1000), cue(1000, 3000)], [1800, 500], SR, 4000, "speed_cut", 1.5)
    assert (a.length, round(a.cut, 2)) == (1000, 0.2) and "cut" in a.flags
    assert (b.at, b.shift) == (1000, 0)


def test_push_keeps_natural_speed():
    a, b = timeline.plan([cue(0, 1000), cue(1000, 3000)], [1800, 500], SR, 4000, "push")
    assert (a.speed, a.length, b.at) == (1.0, 1800, 1800)


def test_auto_fits_cue_window_beyond_max_speed():
    a, b = timeline.plan([cue(0, 1000), cue(2000, 3000)], [2000, 500], SR, 4000, "auto", 1.1)
    assert (a.speed, a.length) == (2.0, 1000)  # khớp end của phụ đề, không tràn vào khoảng lặng
    assert (b.speed, b.shift) == (1.0, 0)
    c, d = timeline.plan([cue(0, 1000), cue(1000, 2000)], [6000, 100], SR, 4000, "auto")
    assert (c.speed, c.length, d.at) == (3.0, 2000, 2000)


@pytest.mark.parametrize("mode", timeline.MODES)
def test_all_modes_stay_ordered_and_inside_video(mode):
    rng = np.random.default_rng(1)
    for _ in range(200):
        starts = np.sort(rng.integers(0, 9000, 12))
        cues = [cue(int(s), int(s + rng.integers(1, 1500))) for s in starts]
        rng.shuffle(cues)
        total = 8000
        placed = timeline.plan(cues, [int(x) for x in rng.integers(0, 2500, 12)], SR, total, mode)
        check(placed, total)
        if mode == "speed_cut":
            assert all(p.shift <= 0 for p in placed)


def test_same_start_cues_are_both_heard():
    placed = timeline.plan([cue(0, 2000), cue(0, 2000)], [600, 600], SR, 5000, "speed_cut")
    assert [p.length for p in placed] == [600, 600]


def test_cue_past_end_of_video():
    a, b = timeline.plan([cue(900, 2000), cue(5000, 6000)], [500, 500], SR, 1000, "push")
    assert a.length == 100 and "cut" in a.flags
    assert b.length == 0 and b.flags == ["outside"]


@pytest.mark.parametrize("mode", timeline.MODES)
def test_written_track_has_exact_length(tmp_path, mode):
    sr, total = 48000, 48000 * 7 + 1234
    tone = (0.3 * np.sin(np.arange(sr * 2) / 20)).astype(np.float32)
    cues = [cue(0, 700), cue(1000, 1500), cue(6500, 7000)]
    placed = timeline.plan(cues, [len(tone)] * 3, sr, total, mode)
    timeline.write_track(tmp_path / "t.wav", placed, lambda i: tone, sr, total)
    assert sf.info(tmp_path / "t.wav").frames == total


def test_stretch_beyond_2x():
    x = np.sin(np.arange(48000) / 20).astype(np.float32)
    assert abs(len(timeline.stretch(x, 48000, 2.8)) - 48000 / 2.8) < 1500
