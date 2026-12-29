import sys
import tempfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from videosub import config  # noqa: E402


@pytest.fixture(autouse=True)
def sandbox(tmp_path, monkeypatch):
    """Mọi dữ liệu ghi ra đều vào thư mục tạm, không đụng cấu hình/map thật."""
    for name, sub in {"NAME_DIR": "name", "CACHE_DIR": "cache", "WORK_DIR": "cache/work", "TTS_CACHE_DIR": "cache/tts",
                      "PREVIEW_DIR": "preview", "OUTPUT_DIR": "output"}.items():
        monkeypatch.setattr(config, name, tmp_path / sub)
    monkeypatch.setattr(config, "DATA", config.ROOT)
    monkeypatch.setattr(config, "CONFIG_FILE", tmp_path / "config.local.json")
    for k in config.ENV_KEYS:
        monkeypatch.delenv(k, raising=False)
    config.ensure_dirs()
    (tmp_path / "tmp").mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "tmp"))
    return tmp_path
