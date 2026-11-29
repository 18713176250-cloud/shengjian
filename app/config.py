import json
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def get_path(env_name: str, default: str) -> Path:
    value = Path(os.getenv(env_name, default))
    return value if value.is_absolute() else BASE_DIR / value


DATA_DIR = get_path("APP_DATA_DIR", "storage")
VIDEO_DIR = DATA_DIR / "videos"
AUDIO_DIR = DATA_DIR / "audio"
MODEL_DIR = get_path("APP_MODEL_DIR", "storage/models")
DATABASE_PATH = get_path("APP_DATABASE_PATH", "storage/shengjian.db")
STATIC_DIR = BASE_DIR / "static"

MAX_FILE_BYTES = int(os.getenv("APP_MAX_FILE_BYTES", str(100 * 1024 * 1024)))
MAX_DURATION_SECONDS = float(os.getenv("APP_MAX_DURATION_SECONDS", "180"))
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")
FFPROBE_PATH = os.getenv("FFPROBE_PATH", "ffprobe")
APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))

HUAWEICLOUD_ACCESS_KEY = os.getenv("HUAWEICLOUD_ACCESS_KEY", "").strip()
HUAWEICLOUD_SECRET_KEY = os.getenv("HUAWEICLOUD_SECRET_KEY", "").strip()
HUAWEICLOUD_PROJECT_ID = os.getenv("HUAWEICLOUD_PROJECT_ID", "").strip()
HUAWEICLOUD_REGION = os.getenv("HUAWEICLOUD_REGION", "cn-north-4").strip()

OBS_BUCKET = os.getenv("OBS_BUCKET", "").strip()
OBS_ENDPOINT = os.getenv(
    "OBS_ENDPOINT", f"https://obs.{HUAWEICLOUD_REGION}.myhuaweicloud.com"
).strip()
OBS_OBJECT_PREFIX = os.getenv("OBS_OBJECT_PREFIX", "shengjian/audio").strip("/")
SIS_ENDPOINT = os.getenv(
    "SIS_ENDPOINT", f"https://sis.{HUAWEICLOUD_REGION}.myhuaweicloud.com"
).strip()
SIS_AUDIO_PROPERTY = os.getenv("SIS_AUDIO_PROPERTY", "chinese_16k_general").strip()
SIS_POLL_INTERVAL_SECONDS = float(os.getenv("SIS_POLL_INTERVAL_SECONDS", "5"))
SIS_TIMEOUT_SECONDS = float(os.getenv("SIS_TIMEOUT_SECONDS", "900"))
SIS_MAX_QUERY_FAILURES = int(os.getenv("SIS_MAX_QUERY_FAILURES", "5"))

YAMNET_MODEL_HANDLE = os.getenv(
    "YAMNET_MODEL_HANDLE", "https://tfhub.dev/google/yamnet/1"
).strip()
YAMNET_LOCAL_MODEL_DIR = os.getenv("YAMNET_LOCAL_MODEL_DIR", "").strip()
def optional_float(name: str) -> float | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def optional_int(name: str) -> int | None:
    value = optional_float(name)
    return int(value) if value is not None else None


def load_label_overrides(name: str, cast: type) -> dict[str, float]:
    raw = os.getenv(name, "").strip()
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return {}
    return {
        str(key): cast(value)
        for key, value in parsed.items()
        if isinstance(value, (int, float))
    }


# 留空时使用 sound_events 中按类别设定的默认阈值与最短时长
YAMNET_SCORE_THRESHOLD = optional_float("YAMNET_SCORE_THRESHOLD")
YAMNET_MIN_EVENT_MS = optional_int("YAMNET_MIN_EVENT_MS")
YAMNET_MERGE_GAP_MS = int(os.getenv("YAMNET_MERGE_GAP_MS", "500"))
YAMNET_LABEL_THRESHOLDS = load_label_overrides("YAMNET_LABEL_THRESHOLDS", float)
YAMNET_LABEL_MIN_MS = load_label_overrides("YAMNET_LABEL_MIN_MS", int)


for directory in (DATA_DIR, VIDEO_DIR, AUDIO_DIR, MODEL_DIR, DATABASE_PATH.parent):
    directory.mkdir(parents=True, exist_ok=True)