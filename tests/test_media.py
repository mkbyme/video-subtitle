"""Mixer và media với ffmpeg thật, trên clip ngắn tự tạo."""
import subprocess

import numpy as np
import pytest
import soundfile as sf

from videosub import jobs, media, mixer
from videosub.jobs import UserError

OPTS = {"denoise": 10, "highpass": 80, "background_db": 0, "voice_db": 0, "duck_db": 10}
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
