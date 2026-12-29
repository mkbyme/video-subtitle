"""Web tool local: dịch SRT, đọc tiếng Việt khớp video, trộn âm thanh."""
import os

# Phải đặt trước khi import numpy. VieNeu nhân ma trận nhỏ bằng numpy ở từng frame; để mặc định,
# OpenBLAS mở luồng trên mọi core cho các phép này và giành hết CPU của ONNX Runtime.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
