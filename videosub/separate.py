"""Bỏ thoại gốc khỏi âm nền bằng Spleeter 2-stem (ONNX), từng khối một và theo thứ tự bất kỳ."""
from __future__ import annotations

import io
import json
import shutil
import threading
import time
import uuid
import wave
from pathlib import Path

import numpy as np

from . import config, media, store
from .jobs import Job, UserError

MODELS: dict[str, dict] = json.loads((Path(__file__).parent / "separate_models.json").read_text(encoding="utf-8"))
SR = 44_100                       # model được huấn luyện ở tần số này
NFFT, HOP = 4096, 1024
FRAMES, BINS = 512, 1024          # khung và dải tần mỗi lần chạy model (tới ~11 kHz)
CONTEXT = 64                      # khung thừa mỗi bên, để hai khối cạnh nhau khớp nhau ở chỗ nối
CHUNK = (FRAMES - 2 * CONTEXT) * HOP   # số mẫu giữ lại mỗi khối (~8,9 giây)
HEADER, FRAME_BYTES = 44, 4       # WAV PCM 16-bit stereo
THREADS = 2
_WINDOW = np.hanning(NFFT + 1)[:-1].astype(np.float32)

_lock = threading.Lock()          # một lượt chạy model mỗi lúc
_users_lock = threading.Lock()
_users = 0
_sessions = None


def _path(name: str) -> Path:
    return config.CACHE_DIR / "separate" / f"{name}-{MODELS[name]['sha256'][:12]}.onnx"


def _load(job: Job):
    """(thoại, nền), nạp khi cần. Gọi khi đang giữ _lock."""
    global _sessions
    if _sessions is None:
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = THREADS
        _sessions = [ort.InferenceSession(str(store.fetch(job, _path(n), MODELS[n], f"model tách thoại ({n})")), opts,
                                          providers=["CPUExecutionProvider"]) for n in ("vocals", "accompaniment")]
    return _sessions


def infer(job: Job, magnitude: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Phổ biên độ (2, 1, FRAMES, BINS) -> phổ (thoại, nền) cùng cỡ."""
    vocals, background = _load(job)
    return vocals.run(None, {"x": magnitude})[0], background.run(None, {"x": magnitude})[0]


def remove_voice(job: Job, x: np.ndarray) -> np.ndarray:
    """x: (CHUNK + ngữ cảnh, 2) trong [-1, 1]; trả về CHUNK mẫu ở giữa, đã bỏ thoại."""
    frames = np.lib.stride_tricks.sliding_window_view(x, NFFT, axis=0)[::HOP].transpose(1, 0, 2)  # (2, FRAMES, NFFT)
    spec = np.fft.rfft(frames * _WINDOW, axis=-1).astype(np.complex64)
    vocals, background = infer(job, np.abs(spec[:, None, :, :BINS]).astype(np.float32))
    vocals, background = vocals[:, 0] ** 2, background[:, 0] ** 2
    mask = (background + 5e-11) / (vocals + background + 1e-10)
    spec[..., :BINS] *= mask
    # Model không nhìn thấy phần trên 11 kHz: dùng mức của dải ngay bên dưới, để không mất âm cao.
    spec[..., BINS:] *= mask[..., BINS * 3 // 4:].mean(axis=-1, keepdims=True)
    parts = np.fft.irfft(spec, NFFT, axis=-1).astype(np.float32) * _WINDOW
    out = np.zeros((2, x.shape[0]), dtype=np.float32)
    for i in range(FRAMES):
        out[:, i * HOP:i * HOP + NFFT] += parts[:, i]
    keep = CONTEXT * HOP
    return out[:, keep:keep + CHUNK].T / 1.5   # tổng bình phương cửa sổ Hann ở bước nhảy 1/4


def _wav(x: bytes) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as f:
        f.setnchannels(2)
        f.setsampwidth(2)
        f.setframerate(SR)
        f.writeframes(x)
    return buf.getvalue()


class Stem:
    """Âm gốc và âm nền (đã bỏ thoại) của một video, là hai WAV cùng độ dài. Khối nào xong thì dùng được ngay."""

    def __init__(self, src: Path, info: dict):
        if not info["acodec"]:
            raise UserError("Video không có tiếng nên không có thoại để bỏ.")
        self.src, self.info = src, info
        self.total = round(info["duration"] * SR)
        self.chunks = -(-self.total // CHUNK)
        need = 2 * self.total * FRAME_BYTES
        if need > 0xFFFFFFFF * 2 - 1000:
            raise UserError("Video quá dài (trên 6 giờ) nên không bỏ thoại được.")
        if shutil.disk_usage(config.WORK_DIR).free < need + 500_000_000:
            raise UserError(f"Ổ đĩa không đủ chỗ để bỏ thoại, cần khoảng {need / 1e9 + 0.5:.1f} GB trống.")
        name = uuid.uuid4().hex
        self.original = config.WORK_DIR / f"{name}.orig.wav"
        self.background = config.WORK_DIR / f"{name}.background.wav"
        self.done = np.zeros(self.chunks, dtype=bool)
        self.position = 0.0       # giây đang xem: lượt xử lý cả video làm từ đây trước
        self.job: Job | None = None   # lượt xử lý cả video đang chạy
        self._error = ""
        self._extracted = threading.Event()
        with self.background.open("wb") as f:
            # wave tự sửa độ dài theo số mẫu đã ghi, nên lấy header mẫu rồi điền độ dài thật.
            head = bytearray(_wav(b""))
            size = self.total * FRAME_BYTES
            head[4:8], head[40:44] = (size + 36).to_bytes(4, "little"), size.to_bytes(4, "little")
            f.write(head)
            f.truncate(HEADER + size)
        threading.Thread(target=self._extract, daemon=True, name="stem-extract").start()

    def _extract(self) -> None:
        """Chạy riêng, không theo job nào: hủy một lượt nghe thử không được làm hỏng lượt khác."""
        try:
            media.ffmpeg(["-i", str(self.src), "-map", "0:a:0", "-af",
                          f"aresample={SR}:async=1:first_pts=0,aformat=channel_layouts=stereo,"
                          f"atrim=end_sample={self.total},apad=whole_len={self.total}",
                          "-c:a", "pcm_s16le", "-map_metadata", "-1", "-fflags", "+bitexact", "-flags:a", "+bitexact",
                          str(self.original)], job=Job("extract"), duration=self.info["duration"], message="")
        except Exception as e:  # noqa: BLE001 - báo lại cho job đang chờ
            self._error = str(e)
        self._extracted.set()

    def usable(self) -> bool:
        """False khi tách âm thanh lỗi hoặc file tạm đã bị xóa: phải tạo lại."""
        return not self._error and self.background.exists() and (not self._extracted.is_set() or self.original.exists())

    def _available(self, end: int) -> bool:
        if self._extracted.is_set():
            if self._error:
                raise UserError(self._error)
            return True
        try:
            return self.original.stat().st_size >= HEADER + end * FRAME_BYTES
        except OSError:
            return False

    def _read(self, path: Path, a: int, b: int) -> np.ndarray:
        """Mẫu [a, b) dạng int16; ngoài video là 0."""
        out = np.zeros((b - a, 2), dtype=np.int16)
        lo, hi = max(a, 0), min(b, self.total)
        if hi > lo:
            with path.open("rb") as f:
                f.seek(HEADER + lo * FRAME_BYTES)
                x = np.frombuffer(f.read((hi - lo) * FRAME_BYTES), dtype="<i2").reshape(-1, 2)
            out[lo - a:lo - a + len(x)] = x
        return out

    def _window(self, k: int) -> tuple[int, int]:
        a = (k * (FRAMES - 2 * CONTEXT) - CONTEXT) * HOP
        return a, a + (FRAMES - 1) * HOP + NFFT

    def _process(self, job: Job, k: int) -> None:
        x = self._read(self.original, *self._window(k)).astype(np.float32) / 32768
        y = remove_voice(job, x)[:self.total - k * CHUNK]
        with self.background.open("r+b") as f:
            f.seek(HEADER + k * CHUNK * FRAME_BYTES)
            f.write(np.clip(np.round(y * 32768), -32768, 32767).astype("<i2").tobytes())
        self.done[k] = True

    def ensure(self, job: Job, start: float = 0.0, length: float | None = None) -> None:
        """Xử lý các khối còn thiếu trong đoạn. Không có length: cả video, từ self.position trước rồi vòng lại."""
        global _users, _sessions
        whole = length is None
        first = 0 if whole else min(int(start * SR) // CHUNK, self.chunks - 1)
        last = self.chunks if whole else min(int((start + length) * SR) // CHUNK + 1, self.chunks)
        message = "Đang bỏ thoại gốc…"
        with _users_lock:
            _users += 1
        try:
            while True:
                job.check()
                todo = np.flatnonzero(~self.done[first:last]) + first
                if not todo.size:
                    return
                job.update(1 - todo.size / (last - first), message)
                ahead = todo[todo >= int(self.position * SR) // CHUNK] if whole else todo
                k = int(ahead[0] if ahead.size else todo[0])
                if not self._available(min(self._window(k)[1], self.total)):
                    time.sleep(0.1)   # chưa tách tới đó; xem lại từ đầu vì vị trí xem có thể đã đổi
                    continue
                store.acquire(_lock, job, message)
                try:
                    if not self.done[k]:
                        self._process(job, k)
                finally:
                    _lock.release()
        finally:
            with _users_lock:
                _users -= 1
                if not _users:
                    _sessions = None   # trả lại vài trăm MB RAM

    def chunk(self, k: int, keep: float) -> bytes:
        """WAV của một khối, còn giữ lại `keep` (0..1) phần thoại."""
        a, b = k * CHUNK, min((k + 1) * CHUNK, self.total)
        y = self._read(self.background, a, b)
        if keep > 0:
            y = np.round(y * (1 - keep) + self._read(self.original, a, b) * keep).astype(np.int16)
        return _wav(y.astype("<i2").tobytes())

    def state(self) -> dict:
        return {"chunk": CHUNK / SR, "done": "".join("1" if d else "0" for d in self.done)}
