"""Job nền: tiến độ, hủy, lỗi; và cách chạy lệnh con hủy được."""
from __future__ import annotations

import asyncio
import atexit
import logging
import os
import signal
import subprocess
import threading
import uuid
from collections import OrderedDict
from typing import Any, Callable, Coroutine

from . import config

log = logging.getLogger("videosub")


class Cancelled(Exception):
    pass


class UserError(Exception):
    """Lỗi có thông báo dành cho người dùng."""


class Job:
    def __init__(self, kind: str):
        self.id, self.kind = uuid.uuid4().hex, kind
        self.status, self.message, self.progress = "running", "", 0.0
        self.result: Any = None
        self.error = ""
        self._cancel = threading.Event()

    def update(self, progress: float | None = None, message: str | None = None) -> None:
        if progress is not None:
            self.progress = max(0.0, min(1.0, progress))
        if message is not None:
            self.message = message

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def check(self) -> None:
        if self.cancelled:
            raise Cancelled

    def public(self) -> dict:
        return {k: getattr(self, k) for k in ("id", "kind", "status", "message", "progress", "result", "error")}


_jobs: "OrderedDict[str, Job]" = OrderedDict()
_procs: set[subprocess.Popen] = set()
_lock = threading.Lock()


def start(kind: str, fn: Callable[[Job], Any]) -> Job:
    job = Job(kind)
    with _lock:
        _jobs[job.id] = job
        done = [k for k, j in _jobs.items() if j.status != "running"]
        for k in done[:-50]:
            del _jobs[k]

    def run() -> None:
        try:
            job.result = fn(job)
            job.progress, job.status = 1.0, "done"
        except Cancelled:
            job.status = "cancelled"
        except UserError as e:
            job.error, job.status = config.redact(str(e)), "error"
        except Exception as e:  # noqa: BLE001 - ranh giới thread: báo lên UI
            log.error("Job %s lỗi: %s", kind, config.redact(f"{type(e).__name__}: {e}"))
            log.debug("traceback", exc_info=True)
            job.error, job.status = config.redact(f"{type(e).__name__}: {e}"), "error"

    threading.Thread(target=run, daemon=True, name=f"job-{kind}").start()
    return job


def run_async(job: Job, main: Coroutine) -> Any:
    """Chạy coroutine trong thread của job; hủy job thì request đang chờ cũng dừng ngay."""
    async def watch() -> Any:
        task = asyncio.ensure_future(main)
        try:
            while not (await asyncio.wait({task}, timeout=0.2))[0]:
                job.check()
            return task.result()
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    return asyncio.run(watch())


def get(job_id: str) -> Job | None:
    return _jobs.get(job_id)


def _signal(proc: subprocess.Popen, sig: int) -> None:
    try:
        os.killpg(proc.pid, sig)
    except (ProcessLookupError, PermissionError):
        pass


def run_process(cmd: list[str], *, job: Job | None = None, on_output: Callable[[str], None] | None = None,
                cwd: str | None = None, env: dict | None = None) -> tuple[int, str]:
    """Chạy lệnh trong process group riêng. on_output nhận từng dòng (tách ở \\n hoặc \\r)
    của stdout+stderr. Trả về (exit code, các dòng cuối). Hủy: SIGINT, 5 giây sau thì SIGKILL."""
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            cwd=cwd, env=env, start_new_session=True)
    _procs.add(proc)
    finished = threading.Event()

    def watch() -> None:
        while not finished.wait(0.2):
            if job is not None and job.cancelled:
                _signal(proc, signal.SIGINT)
                if not finished.wait(5):
                    _signal(proc, signal.SIGKILL)
                return

    threading.Thread(target=watch, daemon=True).start()
    tail: list[str] = []
    buf = b""

    def emit(raw: bytes) -> None:
        line = raw.decode("utf-8", "replace").strip()
        if line:
            tail.append(line)
            del tail[:-80]
            if on_output:
                on_output(line)

    try:
        assert proc.stdout
        while chunk := os.read(proc.stdout.fileno(), 65536):
            buf += chunk
            *lines, buf = buf.replace(b"\r", b"\n").split(b"\n")
            for raw in lines:
                emit(raw)
        emit(buf)
        code = proc.wait()
    finally:
        finished.set()
        if proc.poll() is None:
            _signal(proc, signal.SIGKILL)
            proc.wait()
        proc.stdout.close()
        _procs.discard(proc)
    if job is not None:
        job.check()
    return code, "\n".join(tail)


@atexit.register
def _kill_children() -> None:
    for proc in list(_procs):
        _signal(proc, signal.SIGKILL)
