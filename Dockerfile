FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    TF_CPP_MIN_LOG_LEVEL=2 \
    APP_HOST=0.0.0.0 \
    APP_PORT=8000 \
    APP_DATA_DIR=/app/storage \
    APP_MODEL_DIR=/app/storage/models

# ffmpeg 用于音频提取与视频渲染；libgomp1 供 TensorFlow 使用；ca-certificates 用于 OBS/SIS HTTPS
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates ffmpeg libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN python -m pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static
COPY scripts ./scripts

# 构建时下载 YAMNet 模型（不依赖本地 storage/models，.gitignore 已忽略 storage/）
RUN mkdir -p /app/storage/videos /app/storage/audio /app/storage/renders \
    /app/storage/emotion /app/storage/packages /app/storage/models \
    && python scripts/download_yamnet.py

# 非 root 运行用户（tiff 安全实践）
RUN groupadd --system --gid 10001 shengjian \
    && useradd --system --uid 10001 --gid shengjian --home-dir /app shengjian \
    && chown -R shengjian:shengjian /app

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/health')" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
