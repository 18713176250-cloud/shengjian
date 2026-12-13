import json
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def env_value(*names: str, default: str = "") -> str:
    for name in names:
        value = os.getenv(name)
        if value is not None and value.strip():
            return value.strip()
    return default


def get_path(env_name: str, default: str) -> Path:
    value = Path(os.getenv(env_name, default))
    return value if value.is_absolute() else BASE_DIR / value


def normalize_endpoint(value: str) -> str:
    return value.replace("https://", "").replace("http://", "").strip().strip("/")


def parse_json_env(name: str) -> dict:
    raw = os.getenv(name, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


DATA_DIR = get_path("APP_DATA_DIR", "storage")
VIDEO_DIR = DATA_DIR / "videos"
AUDIO_DIR = DATA_DIR / "audio"
RENDER_DIR = DATA_DIR / "renders"
EMOTION_DIR = DATA_DIR / "emotion"
PACKAGE_DIR = DATA_DIR / "packages"
LYRICS_DIR = DATA_DIR / "lyrics"
MODEL_DIR = get_path("APP_MODEL_DIR", "storage/models")
DATABASE_PATH = get_path("APP_DATABASE_PATH", "storage/shengjian.db")
STATIC_DIR = BASE_DIR / "static"

MAX_FILE_BYTES = int(os.getenv("APP_MAX_FILE_BYTES", str(100 * 1024 * 1024)))
MAX_DURATION_SECONDS = float(os.getenv("APP_MAX_DURATION_SECONDS", "180"))
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")
FFPROBE_PATH = os.getenv("FFPROBE_PATH", "ffprobe")
APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").rstrip("/")

HUAWEI_AK = env_value("HUAWEICLOUD_ACCESS_KEY", "HUAWEI_AK")
HUAWEI_SK = env_value("HUAWEICLOUD_SECRET_KEY", "HUAWEI_SK")
HUAWEI_PROJECT_ID = env_value("HUAWEICLOUD_PROJECT_ID", "HUAWEI_PROJECT_ID")
HUAWEI_REGION = env_value("HUAWEICLOUD_REGION", "HUAWEI_REGION", default="cn-north-4")
OBS_BUCKET = env_value("OBS_BUCKET", default="")
OBS_ENDPOINT = normalize_endpoint(
    env_value("OBS_ENDPOINT", default="obs.cn-north-4.myhuaweicloud.com")
)
OBS_OBJECT_PREFIX = env_value("OBS_OBJECT_PREFIX", default="shengjian/audio").strip("/")
SIS_MODEL = env_value("SIS_MODEL", "SIS_AUDIO_PROPERTY", default="chinese_16k_media")
SIS_VOCABULARY_ID = env_value("SIS_VOCABULARY_ID", default="")
SIS_TIMEOUT_SECONDS = int(env_value("SIS_TIMEOUT_SECONDS", default="900"))
SIS_POLL_INTERVAL_SECONDS = float(env_value("SIS_POLL_INTERVAL_SECONDS", default="5"))
SIS_MAX_QUERY_FAILURES = int(env_value("SIS_MAX_QUERY_FAILURES", default="5"))

# RDS / DCS Redis（可选；留空则沿用 SQLite 与进程内后台任务）
RDS_ENGINE = env_value("RDS_ENGINE", default="mysql").strip().lower()
RDS_HOST = env_value("RDS_HOST", default="")
RDS_PORT = int(env_value("RDS_PORT", default="3306") or "3306")
RDS_DB = env_value("RDS_DB", default="shengjian")
RDS_USER = env_value("RDS_USER", default="")
RDS_PASSWORD = env_value("RDS_PASSWORD", default="")
RDS_SSL = env_value("RDS_SSL", default="0").strip().lower() in {"1", "true", "yes", "on"}
REDIS_HOST = env_value("REDIS_HOST", default="")
REDIS_PORT = int(env_value("REDIS_PORT", default="6379") or "6379")
REDIS_PASSWORD = env_value("REDIS_PASSWORD", default="")
REDIS_DB = int(env_value("REDIS_DB", default="0") or "0")
REDIS_SSL = env_value("REDIS_SSL", default="0").strip().lower() in {"1", "true", "yes", "on"}
RDS_CONFIGURED = bool(RDS_HOST and RDS_USER and RDS_DB)
REDIS_CONFIGURED = bool(REDIS_HOST)

YAMNET_MODEL_HANDLE = env_value(
    "YAMNET_MODEL_HANDLE", default="https://tfhub.dev/google/yamnet/1"
)
_yamnet_local = env_value("YAMNET_LOCAL_MODEL_DIR")
YAMNET_LOCAL_MODEL_DIR = (
    (Path(_yamnet_local) if Path(_yamnet_local).is_absolute() else BASE_DIR / _yamnet_local)
    if _yamnet_local
    else None
)
YAMNET_SCORE_THRESHOLD = float(env_value("YAMNET_SCORE_THRESHOLD", default="0.35"))
YAMNET_MIN_EVENT_MS = int(env_value("YAMNET_MIN_EVENT_MS", default="600"))
YAMNET_MERGE_GAP_MS = int(env_value("YAMNET_MERGE_GAP_MS", default="500"))
YAMNET_LABEL_THRESHOLDS = {
    str(key): float(value)
    for key, value in parse_json_env("YAMNET_LABEL_THRESHOLDS").items()
}
YAMNET_LABEL_MIN_MS = {
    str(key): int(value)
    for key, value in parse_json_env("YAMNET_LABEL_MIN_MS").items()
}

TRANSCRIPT_SINGING_OVERLAP_RATIO = float(
    env_value("TRANSCRIPT_SINGING_OVERLAP_RATIO", default="0.35")
)
TRANSCRIPT_SINGING_PREFIX = env_value("TRANSCRIPT_SINGING_PREFIX", default="♪ ")
TRANSCRIPT_CORRECTIONS = {
    str(key): str(value)
    for key, value in parse_json_env("TRANSCRIPT_CORRECTIONS").items()
}

# 唱歌段"去伴奏 + 歌声识别"（可选能力，需安装 demucs 与 faster-whisper）
SINGING_LYRICS_ENABLED = env_value(
    "SINGING_LYRICS_ENABLED", default="1"
).strip().lower() not in {"0", "false", "no", "off"}
SINGING_WHISPER_ENABLED = env_value(
    "SINGING_WHISPER_ENABLED", default="0"
).strip().lower() in {"1", "true", "yes", "on"}
SINGING_DEMUCS_MODEL = env_value("SINGING_DEMUCS_MODEL", default="htdemucs")
SINGING_WHISPER_MODEL = env_value("SINGING_WHISPER_MODEL", default="small")
SINGING_WHISPER_LANGUAGE = env_value("SINGING_WHISPER_LANGUAGE", default="zh")
SINGING_MIN_OVERLAP_MS = int(env_value("SINGING_MIN_OVERLAP_MS", default="200"))
SINGING_FALLBACK_TEXT = env_value("SINGING_FALLBACK_TEXT", default="[♪ 歌声 ♪]")

for directory in (DATA_DIR, VIDEO_DIR, AUDIO_DIR, RENDER_DIR, EMOTION_DIR, PACKAGE_DIR, LYRICS_DIR, MODEL_DIR, DATABASE_PATH.parent):
    directory.mkdir(parents=True, exist_ok=True)


def resolve_yamnet_model_dir() -> Path | None:
    if YAMNET_LOCAL_MODEL_DIR is not None:
        return YAMNET_LOCAL_MODEL_DIR
    root = MODEL_DIR / "yamnet"
    if not root.is_dir():
        return None
    candidates = sorted(
        (
            path
            for path in root.iterdir()
            if path.is_dir() and (path / "saved_model.pb").is_file()
        ),
        key=lambda path: path.stat().st_mtime,
        reverse=True,
    )
    return candidates[0] if candidates else None