FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    TF_CPP_MIN_LOG_LEVEL=2 \
    APP_HOST=0.0.0.0 \
    APP_PORT=7860 \
    APP_DATA_DIR=/app/storage \
    APP_MODEL_DIR=/app/storage/models

# ffmpeg 用于音频提取与视频渲染；libgomp1 供 TensorFlow 使用
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static
COPY scripts ./scripts

# 构建时下载 YAMNet 模型（不依赖本地 storage/models，.gitignore 已忽略 storage/）
RUN python scripts/download_yamnet.py

# 运行时可写的存储目录（容器内为临时盘；持久化请接华为云 OBS 或挂载卷）
RUN mkdir -p /app/storage/videos /app/storage/audio /app/storage/renders \
    /app/storage/emotion /app/storage/packages

EXPOSE 7860

HEALTHCHECK --interval=30s --timeout=5s --start-period=40s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:7860/api/health')" || exit 1

CMD ["python", "-m", "app.main"]