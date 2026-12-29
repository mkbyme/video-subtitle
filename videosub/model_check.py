"""Kiểm tra/tải model TTS. Dùng bởi setup.sh và run.sh:
    python -m videosub.model_check [--download] v3turbo|v3nano
"""
from __future__ import annotations

import sys

MODELS = ("v3turbo", "v3nano")


def required(model: str) -> list[tuple[str, str]]:
    if model == "v3nano":
        from vieneu.v3nano import _GRAPH_FILES, _NANO_REPO
        return [(_NANO_REPO, f) for f in _GRAPH_FILES]
    from vieneu._v3_turbo_engine import onnx_runtime_lite as e
    return ([(e._V3_REPO, f"onnx_update/{f}") for f in e._GRAPH_FILES if not f.endswith(".json")]
            + [(e._CODEC_REPO, f) for f in e._CODEC_FILES if not f.endswith(".json")])


def available(model: str) -> bool:
    from huggingface_hub import try_to_load_from_cache
    return all(isinstance(try_to_load_from_cache(repo, f), str) for repo, f in required(model))


def main() -> int:
    model = next((a for a in sys.argv[1:] if a in MODELS), "v3turbo")
    if "--download" in sys.argv and not available(model):
        from vieneu import Vieneu
        Vieneu(mode=model).close()  # để thư viện tự tải đúng những file nó cần
    ok = available(model)
    print(f"Model {model}: {'sẵn sàng' if ok else 'chưa có'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
