"""ffprobe/ffmpeg: thông tin video, bản xem trước, chuyển định dạng audio."""
from __future__ import annotations

import json
import subprocess
from pathlib import Path

from .jobs import Job, UserError, run_process

AUDIO_CODECS = {
    "wav": ["-c:a", "pcm_s16le"],
    "flac": ["-c:a", "flac"],
    "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
    "m4a": ["-c:a", "aac", "-b:a", "192k"],
}


def probe(path: Path, audio_only: bool = False) -> dict:
    """audio_only: nhận cả file không có hình (vcodec là None)."""
    r = subprocess.run(["ffprobe", "-v", "error", "-of", "json", "-show_format", "-show_streams", "-i", str(path)],
                       capture_output=True, text=True)
    try:
        data = json.loads(r.stdout)
        duration = float(data["format"]["duration"])
    except (ValueError, KeyError):
        raise UserError("Không đọc được file video này (hỏng hoặc không phải video).") from None
    streams = data.get("streams", [])
    video = next((s for s in streams if s["codec_type"] == "video"
                  and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s["codec_type"] == "audio"), None)
    if not video and not (audio_only and audio):
        raise UserError("File không có hình ảnh video.")
    video = video or {"codec_name": None}
    return {"duration": duration, "vcodec": video["codec_name"], "pix_fmt": video.get("pix_fmt", ""),
            "acodec": audio["codec_name"] if audio else None, "format": data["format"]["format_name"],
            "width": video.get("width"), "height": video.get("height")}


def _video_playable(info: dict) -> bool:
    return info["vcodec"] in ("vp8", "vp9", "av1") or (
        info["vcodec"] == "h264" and info["pix_fmt"] in ("yuv420p", "yuvj420p"))


def playable(info: dict) -> bool:
    """Trình duyệt phổ biến phát trực tiếp được không."""
    fmt = info["format"].split(",")
    if "mp4" in fmt:
        return _video_playable(info) and info["acodec"] in (None, "aac", "mp3", "opus", "flac")
    # Matroska chỉ phát được khi là WebM, tức VP8/VP9/AV1 + Vorbis/Opus.
    return "webm" in fmt and info["vcodec"] in ("vp8", "vp9", "av1") and info["acodec"] in (None, "opus", "vorbis")


def ffmpeg(args: list[str], *, job: Job, duration: float, message: str) -> None:
    job.update(0, message)

    def on_output(line: str) -> None:
        if line.startswith("out_time_us=") and line[12:].isdigit():
            job.update(int(line[12:]) / 1e6 / max(duration, 0.1), message)

    code, tail = run_process(["ffmpeg", "-y", "-hide_banner", "-nostats", "-v", "error", "-progress", "pipe:1", *args],
                             job=job, on_output=on_output)
    if code:
        errors = [x for x in tail.splitlines() if "=" not in x.split(" ")[0]]
        raise UserError("ffmpeg lỗi: " + "\n".join(errors[-5:]))


def make_proxy(job: Job, src: Path, info: dict, out: Path) -> None:
    if _video_playable(info) and info["vcodec"] == "h264":
        video = ["-c:v", "copy"]
    else:
        video = ["-vf", "scale=-2:'min(720,ih)'", "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                 "-pix_fmt", "yuv420p"]
    ffmpeg(["-i", str(src), "-map", "0:v:0", "-map", "0:a:0?", *video, "-c:a", "aac", "-ac", "2", "-b:a", "160k",
            "-movflags", "+faststart", str(out)],
           job=job, duration=info["duration"], message="Đang tạo bản xem trước cho trình duyệt…")


def convert_audio(job: Job, src: Path, out: Path, fmt: str, duration: float) -> None:
    ffmpeg(["-i", str(src), *AUDIO_CODECS[fmt], str(out)], job=job, duration=duration, message="Đang xuất audio…")
