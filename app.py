"""Chạy web app: python app.py [--port 7870]. Thường gọi qua run.sh."""
import argparse
import logging

import uvicorn

from videosub import config

if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=7870)
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    for name in ("httpx", "httpx2"):
        logging.getLogger(name).setLevel(logging.WARNING)
    config.ensure_dirs()
    from videosub.api import app, clean_work_dir

    clean_work_dir()
    print(f"\n  Mở trình duyệt tại: http://127.0.0.1:{args.port}\n  Dừng: Ctrl+C\n", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="warning", timeout_graceful_shutdown=2)
