"""Trộn track gốc (khử noise, ducking) với track TTS bằng một filter graph ffmpeg."""
from __future__ import annotations

from pathlib import Path

from .jobs import Job
from .media import AUDIO_CODECS, ffmpeg

SR = 48_000
_MP4_VIDEO = {"h264", "hevc", "av1", "mpeg4", "vp9"}


def graph(opts: dict, samples: int, has_audio: bool) -> str:
    fit = f"atrim=end_sample={samples},apad=whole_len={samples}"
    voice = (f"[1:a:0]aresample={SR},pan=stereo|c0=c0|c1=c0,volume={opts['voice_db']}dB,{fit}")
    limit = f"alimiter=limit=0.95:level=0,{fit}[mix]"
    if not has_audio:
        return f"{voice},{limit}"
    clean = []
    if opts["highpass"] > 0:
        clean.append(f"highpass=f={opts['highpass']}")
    if opts["denoise"] > 0:
        clean.append(f"afftdn=nr={opts['denoise']}:nf=-40:tn=1")
    background = ",".join([f"[0:a:0]aresample={SR}:async=1:first_pts=0", "aformat=channel_layouts=stereo", *clean,
                           f"volume={opts['background_db']}dB", fit])
    if opts["duck_db"] <= 0:
        return f"{background}[bg];{voice}[v];[bg][v]amix=inputs=2:normalize=0,{limit}"
    # Bộ nén chạy mạnh, rồi `mix` pha với tín hiệu khô để mức hạ xấp xỉ duck_db.
    mix = min(1.0, (1 - 10 ** (-opts["duck_db"] / 20)) / 0.96)
    return (f"{background}[bg];{voice},asplit[v][sc];"
            f"[bg][sc]sidechaincompress=threshold=0.008:ratio=20:attack=15:release=350:mix={mix:.4f}[duck];"
            f"[duck][v]amix=inputs=2:normalize=0,{limit}")


def _inputs(video: Path, track: Path, start: float, length: float | None) -> list[str]:
    seek = ["-ss", f"{start:.3f}"] if start else []
    span = ["-t", f"{length:.3f}"] if length else []
    return [*seek, *span, "-i", str(video), *seek, *span, "-i", str(track)]


def mix_audio(job: Job, video: Path, info: dict, track: Path, opts: dict, out: Path, fmt: str,
              start: float = 0.0, length: float | None = None) -> None:
    span = length or info["duration"]
    ffmpeg([*_inputs(video, track, start, length), "-filter_complex", graph(opts, round(span * SR), bool(info["acodec"])),
            "-map", "[mix]", *AUDIO_CODECS[fmt], str(out)],
           job=job, duration=span, message="Đang trộn âm thanh…")


def video_ext(info: dict) -> str:
    return "mp4" if info["vcodec"] in _MP4_VIDEO else "mkv"


def mix_video(job: Job, video: Path, info: dict, track: Path, opts: dict, out: Path, subtitles: Path | None) -> None:
    ext = out.suffix[1:]
    subs_in = ["-i", str(subtitles)] if subtitles else []
    subs_out = ["-map", "2:s:0", "-c:s", "mov_text" if ext == "mp4" else "srt", "-metadata:s:s:0", "language=vie"] \
        if subtitles else []
    tag = ["-tag:v", "hvc1"] if ext == "mp4" and info["vcodec"] == "hevc" else []
    ffmpeg([*_inputs(video, track, 0, None), *subs_in,
            "-filter_complex", graph(opts, round(info["duration"] * SR), bool(info["acodec"])),
            "-map", "0:v:0", "-map", "[mix]", *subs_out, "-c:v", "copy", *tag, "-c:a", "aac", "-b:a", "192k",
            "-metadata:s:a:0", "language=vie", *(["-movflags", "+faststart"] if ext == "mp4" else []), str(out)],
           job=job, duration=info["duration"], message="Đang xuất video…")
