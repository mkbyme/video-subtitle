"""Mixer và media với ffmpeg thật, trên clip ngắn tự tạo."""
import subprocess

import numpy as np
import pytest
import soundfile as sf

from videosub import jobs, media, mixer, separate
from videosub.jobs import UserError

OPTS = {"denoise": 10, "highpass": 80, "background_db": 0, "voice_db": 0, "duck_db": 10, "strip_db": 40}
SR = 48000


@pytest.fixture(params=[True, False], ids=["co-tieng", "khong-tieng"])
def clip(request, tmp_path):
    out = tmp_path / "v.mp4"
    audio = ["-f", "lavfi", "-i", "sine=f=300:d=3.2", "-c:a", "aac"] if request.param else []
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=64x64:r=25:d=4", *audio,
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(out)], check=True)
    info = media.probe(out)
    x = np.zeros(round(info["duration"] * SR), dtype=np.float32)
    x[SR:2 * SR] = 0.4 * np.sin(np.arange(SR) * 2 * np.pi * 1000 / SR)
    sf.write(tmp_path / "t.wav", x, SR)
    return out, info, tmp_path


def test_mix_has_exact_video_length(clip):
    video, info, tmp = clip
    assert media.playable(info)
    mixer.mix_audio(jobs.Job("m"), video, info, tmp / "t.wav", OPTS, tmp / "m.wav", "wav")
    assert sf.info(tmp / "m.wav").frames == round(info["duration"] * SR)  # audio gốc ngắn hơn vẫn được pad
    mixer.mix_audio(jobs.Job("m"), video, info, tmp / "t.wav", OPTS, tmp / "p.wav", "wav", 1.0, 2.0)
    assert sf.info(tmp / "p.wav").frames == 2 * SR
    subs = tmp / "s.srt"
    subs.write_text("1\n00:00:00,500 --> 00:00:01,500\nxin chào\n")
    mixer.mix_video(jobs.Job("m"), video, info, tmp / "t.wav", OPTS, tmp / "o.mp4", subs)
    out = media.probe(tmp / "o.mp4")
    assert out["vcodec"] == "h264" and out["acodec"] == "aac" and abs(out["duration"] - info["duration"]) < 0.03


@pytest.mark.parametrize("clip", [True], indirect=True)
@pytest.mark.parametrize("db", [5, 10, 19])
def test_duck_depth_matches_setting(clip, db):
    video, info, tmp = clip
    g = mixer.graph({**OPTS, "denoise": 0, "duck_db": db}, 3 * SR, True)
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(video), "-i", str(tmp / "t.wav"), "-filter_complex", g,
                        "-map", "[mix]", "-f", "f32le", "-ac", "1", "pipe:1"], capture_output=True, check=True)
    x = np.frombuffer(r.stdout, "<f4")
    amp = lambda a: abs(np.dot(x[a:a + SR // 2], np.exp(-2j * np.pi * 300 * np.arange(SR // 2) / SR)))  # noqa: E731
    assert 20 * np.log10(amp(SR // 4) / amp(SR * 5 // 4)) == pytest.approx(db, abs=1.5)


def test_probe_rejects_non_video(tmp_path):
    (tmp_path / "x.mp4").write_text("không phải video")
    with pytest.raises(UserError):
        media.probe(tmp_path / "x.mp4")


@pytest.mark.parametrize("clip", [True], indirect=True)
@pytest.mark.parametrize("strip_db", [40, 12])
def test_mix_uses_background_without_voice(clip, strip_db, monkeypatch):
    video, info, tmp = clip
    monkeypatch.setattr(separate, "infer", lambda job, x: (np.ones_like(x), np.zeros_like(x)))   # mọi thứ đều là thoại
    stem = separate.Stem(video, info)
    stem.ensure(jobs.Job("s"))
    opts = {**OPTS, "denoise": 0, "duck_db": 0, "strip_db": strip_db}
    level = {}
    for name, s in {"có thoại": None, "bỏ thoại": stem}.items():
        mixer.mix_audio(jobs.Job("m"), video, info, tmp / "t.wav", opts, tmp / "m.wav", "wav", 0, None, s)
        x = sf.read(tmp / "m.wav")[0]
        assert len(x) == round(info["duration"] * SR)
        level[name] = x[SR // 4:SR * 3 // 4].std()
    if strip_db == 40:
        assert level["bỏ thoại"] < 1e-4
    else:
        assert 20 * np.log10(level["có thoại"] / level["bỏ thoại"]) == pytest.approx(strip_db, abs=0.3)
    subs = tmp / "s.srt"
    subs.write_text("1\n00:00:00,500 --> 00:00:01,500\nxin chào\n")
    mixer.mix_video(jobs.Job("m"), video, info, tmp / "t.wav", opts, tmp / "o.mp4", subs, stem)
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0", str(tmp / "o.mp4")],
                       capture_output=True, text=True, check=True)
    assert r.stdout.split() == ["h264", "aac", "mov_text"]
