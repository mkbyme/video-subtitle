"""Chạy web app (UI và API chung một cổng). Cổng lấy từ --port, rồi biến PORT, mặc định 11080.
HOST khác localhost thì bắt buộc có VIDEOSUB_PASSWORD."""
import argparse
import logging
import os
import socket
import sys

import uvicorn

from videosub import config

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=os.environ.get("PORT") or 11080)
    args = ap.parse_args()
    if not 1 <= args.port <= 65535:
        ap.error("cổng phải từ 1 đến 65535")
    host = os.environ.get("HOST") or "127.0.0.1"
    local = host in ("127.0.0.1", "localhost")
    if not local and not os.environ.get("VIDEOSUB_PASSWORD") and not os.environ.get("VIDEOSUB_CONTAINER"):
        sys.exit("✖ Mở app cho máy khác cần có mật khẩu.\n  → HOST=0.0.0.0 VIDEOSUB_PASSWORD=mat-khau bash run.sh")
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind((host, args.port))
        except (OSError, UnicodeError) as e:
            sys.exit(f"✖ Không mở được cổng {args.port}: {e}\n  → Chọn cổng khác, ví dụ: PORT=11081 bash run.sh")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    config.ensure_dirs()
    from videosub.api import app, clean_work_dir

    clean_work_dir()
    print(f"\n  Mở trình duyệt tại: http://127.0.0.1:{args.port}\n  Dừng: Ctrl+C\n", flush=True)
    uvicorn.run(app, host=host, port=args.port, log_level="warning", timeout_graceful_shutdown=2)
