"""Kho file model: tải một lần, kiểm size và SHA-256, hủy được."""
from __future__ import annotations

import hashlib
import threading
import time
from collections import defaultdict
from pathlib import Path

import httpx

from .jobs import Job, UserError

_locks: defaultdict[Path, threading.Lock] = defaultdict(threading.Lock)
_guard = threading.Lock()
_verified: set[Path] = set()   # file đã kiểm sha256 trong lần chạy này


def cached(path: Path, want: dict) -> Path | None:
    """File đã tải đủ và đúng nội dung, không thì None."""
    try:
        if path.stat().st_size != want["size"]:
            return None
        if path not in _verified:
            if hashlib.sha256(path.read_bytes()).hexdigest() != want["sha256"]:
                return None
            _verified.add(path)
        return path
    except OSError:
        return None


def ready(path: Path, want: dict) -> bool:
    """Bản nhanh của cached() cho danh sách trên giao diện: chỉ xem size."""
    try:
        return path.stat().st_size == want["size"]
    except OSError:
        return False


def acquire(lock: threading.Lock, job: Job, message: str) -> None:
    while not lock.acquire(timeout=0.3):
        job.update(message=message)
        job.check()


def _download(job: Job, path: Path, want: dict, name: str) -> Path:
    label = f"Server đang tải {name}"
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    digest, got = hashlib.sha256(), 0
    try:
        with httpx.stream("GET", want["url"], follow_redirects=True, timeout=httpx.Timeout(60, connect=10),
                          headers={"Accept-Encoding": "identity"}) as r, part.open("wb") as f:
            r.raise_for_status()
            for chunk in r.iter_raw(1 << 18):
                job.check()
                f.write(chunk)
                digest.update(chunk)
                got += len(chunk)
                job.update(got / want["size"], f"{label}: {got / 1e6:.0f}/{want['size'] / 1e6:.0f} MB")
        if got != want["size"] or digest.hexdigest() != want["sha256"]:
            raise UserError(f"File {name} tải về không đúng nội dung. Hãy thử lại.")
        part.replace(path)
        _verified.add(path)
        return path
    finally:
        part.unlink(missing_ok=True)


def fetch(job: Job, path: Path, want: dict, name: str) -> Path:
    """Đường dẫn file; thiếu mới tải từ want["url"]. Nhiều việc cùng cần một file thì chỉ tải một lần."""
    with _guard:
        lock = _locks[path]
    acquire(lock, job, "Đang chờ model tải xong…")
    try:
        if cached(path, want):
            return path
        for attempt in range(3):
            try:
                return _download(job, path, want, name)
            except httpx.HTTPError as e:
                if attempt == 2:
                    raise UserError(f"Server không tải được {name} ({type(e).__name__}). Kiểm tra mạng rồi thử lại.") from None
                for _ in range(10 * (attempt + 1)):
                    job.check()
                    time.sleep(0.2)
        raise AssertionError
    finally:
        lock.release()
