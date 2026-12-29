# syntax=docker/dockerfile:1

# 1. Tải VieNeu-TTS.
FROM --platform=$BUILDPLATFORM debian:bookworm-slim AS modules
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates
WORKDIR /src
COPY modules.txt fetch-modules.sh ./
RUN bash fetch-modules.sh

# 2. FFmpeg tự build. Bản của Debian kéo theo hơn 400 MB (driver GPU, X11, LLVM…).
# Giữ mọi decoder, demuxer và filter để đọc được nhiều loại video; chỉ giữ encoder và muxer mà app dùng.
# App ghi ra thêm định dạng nào thì phải thêm vào đây.
FROM debian:bookworm-slim AS ffmpeg
ARG FFMPEG_VERSION=8.0.4
ARG FFMPEG_SHA256=4ac09a40b68b0d5328c195b264ed92021d821bfc26dfba80c3be25c47aec2e3a
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates curl xz-utils gcc libc6-dev make nasm pkg-config \
      zlib1g-dev libbz2-dev libx264-dev libmp3lame-dev libdav1d-dev
WORKDIR /src
RUN curl -fsSL --retry 3 -o /tmp/ffmpeg.tar.xz "https://ffmpeg.org/releases/ffmpeg-$FFMPEG_VERSION.tar.xz" \
 && echo "$FFMPEG_SHA256  /tmp/ffmpeg.tar.xz" | sha256sum -c - \
 && tar xf /tmp/ffmpeg.tar.xz --strip-components=1
RUN ./configure --prefix=/usr/local --enable-shared --disable-static --disable-debug --disable-doc --disable-ffplay \
      --disable-autodetect --disable-network --disable-devices --enable-indev=lavfi \
      --enable-gpl --enable-zlib --enable-bzlib --enable-libx264 --enable-libmp3lame --enable-libdav1d \
      --disable-encoders --enable-encoder=aac,flac,libmp3lame,libx264,movtext,pcm_f32le,pcm_s16le,srt,subrip \
      --disable-muxers --enable-muxer=flac,ipod,matroska,mp3,mp4,null,pcm_f32le,wav \
 && make -j"$(nproc)" && make install DESTDIR=/out \
 && rm -rf /out/usr/local/include /out/usr/local/share /out/usr/local/lib/pkgconfig \
 && install -Dm644 COPYING.GPLv2 /out/app/licenses/FFmpeg.txt

# 3. Python và thư viện.
FROM python:3.12-slim-bookworm AS python
WORKDIR /src
COPY requirements.txt ./
COPY --from=modules /src/VieNeu-TTS ./VieNeu-TTS
# Bỏ gradio (giao diện riêng của VieNeu) và librosa (chỉ dùng khi clone voice, đã có soundfile + soxr thay thế):
# hai gói này kéo theo pandas, scipy, scikit-learn, numba, LLVM… hơn 500 MB.
RUN python - > deps.txt <<'EOF'
import re, tomllib
deps = tomllib.load(open("VieNeu-TTS/pyproject.toml", "rb"))["project"]["dependencies"]
deps += [line for line in open("requirements.txt").read().splitlines() if line.strip()]
print(*(d for d in deps if re.match(r"[\w-]*", d)[0] not in {"gradio", "librosa", "pytest"}), sep="\n")
EOF
RUN pip install --no-cache-dir -r deps.txt && pip install --no-cache-dir --no-deps ./VieNeu-TTS
# Xóa phần chỉ dùng khi phát triển rồi gom vào /out.
RUN pip uninstall -qy pip \
 && cd /usr/local && rm -rf include share lib/pkgconfig \
 && cd lib/python3.12 && rm -rf config-* ensurepip idlelib tkinter turtledemo lib2to3 \
 && cd site-packages && rm -rf examples onnxruntime/transformers onnxruntime/tools onnxruntime/quantization \
 && find . -type d -name tests -prune -exec rm -rf {} + \
 && install -Dm644 /src/VieNeu-TTS/LICENSE /out/app/licenses/VieNeu-TTS.txt \
 && mkdir -p /out/usr && cp -a /usr/local /out/usr/

# 4. Image chạy app.
FROM debian:bookworm-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates libffi8 libsqlite3-0 libssl3 libx264-164 libmp3lame0 libdav1d6 \
 && rm -rf /var/lib/apt/lists/* /var/cache/* /var/log/* \
 && useradd -u 1000 -m app && install -d -o app -g app /data
COPY --from=ffmpeg /out /
COPY --from=python /out /
RUN ldconfig
WORKDIR /app
COPY licenses ./licenses
COPY app.py ./
COPY videosub ./videosub
COPY static ./static
COPY name ./name
# /data giữ cấu hình, bộ name, model, cache và file xuất ra.
ENV LANG=C.UTF-8 PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOST=0.0.0.0 PORT=11080 VIDEOSUB_CONTAINER=1 \
    VIDEOSUB_DATA=/data HF_HOME=/data/huggingface VIENEU_HOME=/data/vieneu
USER app
VOLUME /data
EXPOSE 11080
HEALTHCHECK --interval=30s --start-period=20s CMD ["python", "-c", "import os,socket; socket.create_connection(('127.0.0.1', int(os.environ['PORT'])), 3)"]
CMD ["python", "app.py"]
