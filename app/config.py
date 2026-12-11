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
DATABASE_PATH = get_path("APP_DATABASE_PATH", "storage/shengjian.db")
STATIC_DIR = BASE_DIR / "static"

MAX_FILE_BYTES = int(os.getenv("APP_MAX_FILE_BYTES", str(100 * 1024 * 1024)))
MAX_DURATION_SECONDS = float(os.getenv("APP_MAX_DURATION_SECONDS", "180"))
FFMPEG_PATH = os.getenv("FFMPEG_PATH", "ffmpeg")
FFPROBE_PATH = os.getenv("FFPROBE_PATH", "ffprobe")
APP_HOST = os.getenv("APP_HOST", "127.0.0.1")
APP_PORT = int(os.getenv("APP_PORT", "8000"))
APP_ENV = os.getenv("APP_ENV", "development").lower()
APP_DEMO_USERNAME = os.getenv("APP_DEMO_USERNAME", "")
APP_DEMO_PASSWORD = os.getenv("APP_DEMO_PASSWORD", "")

# 数据库后端：sqlite（本地开发/测试）或 mysql（函数/RDS 部署）
APP_DB_BACKEND = os.getenv("APP_DB_BACKEND", "sqlite").lower()
MYSQL_HOST = os.getenv("MYSQL_HOST", "")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "")
MYSQL_POOL_SIZE = int(os.getenv("MYSQL_POOL_SIZE", "5"))

# 媒体存储模式：local（本机磁盘）或 obs（视频/WAV 存 OBS，供函数部署）
APP_STORAGE_MODE = os.getenv("APP_STORAGE_MODE", "local").lower()
OBS_VIDEO_PREFIX = os.getenv("OBS_VIDEO_PREFIX", "videos")
OBS_AUDIO_PREFIX = os.getenv("OBS_AUDIO_PREFIX", "audio")
OBS_PRESIGN_EXPIRE_SECONDS = int(os.getenv("OBS_PRESIGN_EXPIRE_SECONDS", "900"))

HUAWEI_AK = os.getenv("HUAWEI_AK", "")
HUAWEI_SK = os.getenv("HUAWEI_SK", "")
HUAWEI_PROJECT_ID = os.getenv("HUAWEI_PROJECT_ID", "")
HUAWEI_REGION = os.getenv("HUAWEI_REGION", "cn-north-4")
OBS_BUCKET = os.getenv("OBS_BUCKET", "")
OBS_ENDPOINT = os.getenv("OBS_ENDPOINT", "obs.cn-north-4.myhuaweicloud.com")
SIS_MODEL = os.getenv("SIS_MODEL", "chinese_16k_media")
SIS_TIMEOUT_SECONDS = int(os.getenv("SIS_TIMEOUT_SECONDS", "180"))
SIS_POLL_INTERVAL_SECONDS = float(os.getenv("SIS_POLL_INTERVAL_SECONDS", "3"))

for directory in (DATA_DIR, VIDEO_DIR, AUDIO_DIR, DATABASE_PATH.parent):
    directory.mkdir(parents=True, exist_ok=True)
