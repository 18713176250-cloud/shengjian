FROM python:3.11-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    TF_CPP_MIN_LOG_LEVEL=2 \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000 \
    APP_DATA_DIR=/app/storage \
    APP_MODEL_DIR=/app/storage/models

# 国内构建使用华为云 Debian 镜像，避免 deb.debian.org 跨境过慢
RUN sed -i 's|deb.debian.org|mirrors.huaweicloud.com|g' \
    /etc/apt/sources.list /etc/apt/sources.list.d/*.sources 2>/dev/null || true

# ffmpeg 用于音频提取与视频渲染；libgomp1 供 TensorFlow 使用
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
# 国内构建默认走华为云 PyPI 镜像；可用 --build-arg PIP_INDEX_URL=... 覆盖
ARG PIP_INDEX_URL=https://repo.huaweicloud.com/repository/pypi/simple
RUN pip install --no-cache-dir -i ${PIP_INDEX_URL} -r requirements.txt

COPY app ./app
COPY static ./static
COPY scripts ./scripts
COPY evaluation ./evaluation

# 运行时可写目录（持久化请挂载卷；模型用 scripts/download_yamnet.py 获取）
RUN mkdir -p /app/storage/videos /app/storage/audio /app/storage/renders \
    /app/storage/emotion /app/storage/packages /app/storage/lyrics \
    /app/storage/models/yamnet/v1

EXPOSE 8000

CMD ["python", "-m", "app.main"]