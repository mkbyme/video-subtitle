# syntax=docker/dockerfile:1

# 1. Tải VieNeu-TTS.
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS modules
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY modules.txt fetch-modules.sh ./
RUN bash fetch-modules.sh

# 2. Image chạy app.
FROM python:3.12-slim-bookworm
RUN apt-get update && apt-get install -y --no-install-recommends ffmpeg && rm -rf /var/lib/apt/lists/* \
 && useradd -u 1000 -m app && install -d -o app -g app /data
WORKDIR /app
COPY requirements.txt ./
COPY --from=modules /src/VieNeu-TTS /tmp/VieNeu-TTS
RUN pip install --no-cache-dir -r requirements.txt /tmp/VieNeu-TTS \
 && install -D /tmp/VieNeu-TTS/LICENSE licenses/VieNeu-TTS.txt && rm -rf /tmp/VieNeu-TTS
COPY licenses ./licenses
COPY app.py ./
COPY videosub ./videosub
COPY static ./static
COPY name ./name
# /data giữ cấu hình, bộ name, model, cache và file xuất ra.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOST=0.0.0.0 PORT=11080 VIDEOSUB_CONTAINER=1 \
    VIDEOSUB_DATA=/data HF_HOME=/data/huggingface VIENEU_HOME=/data/vieneu NUMBA_CACHE_DIR=/tmp/numba
USER app
VOLUME /data
EXPOSE 11080
HEALTHCHECK --interval=30s --start-period=20s CMD ["python", "-c", "import os,socket; socket.create_connection(('127.0.0.1', int(os.environ['PORT'])), 3)"]
CMD ["python", "app.py"]
