"""检查华为云 RDS / DCS Redis 连通性（只打印结果，不打印密码）。

用法：
    .venv\\Scripts\\python.exe scripts\\check_cloud_services.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config


def _print(message: str) -> None:
    print(message, flush=True)


def check_redis() -> bool:
    if not config.REDIS_CONFIGURED:
        _print("Redis：未配置（.env 里 REDIS_HOST 为空）")
        return False
    try:
        import redis
    except Exception as error:  # pragma: no cover
        _print(f"Redis：缺少 redis 依赖（{error}）")
        return False
    started = time.monotonic()
    try:
        client = redis.Redis(
            host=config.REDIS_HOST,
            port=config.REDIS_PORT,
            password=config.REDIS_PASSWORD or None,
            db=config.REDIS_DB,
            ssl=config.REDIS_SSL,
            socket_connect_timeout=5,
            socket_timeout=5,
        )
        client.ping()
        elapsed = int((time.monotonic() - started) * 1000)
        _print(
            f"Redis：OK  {config.REDIS_HOST}:{config.REDIS_PORT}"
            f"  db={config.REDIS_DB}  ssl={config.REDIS_SSL}  延迟={elapsed}ms"
        )
        return True
    except Exception as error:
        _print(f"Redis：失败 {config.REDIS_HOST}:{config.REDIS_PORT} -> {error}")
        return False


def check_rds() -> bool:
    if not config.RDS_CONFIGURED:
        _print("RDS：未配置（.env 里 RDS_HOST/RDS_USER/RDS_DB 有空项）")
        return False
    started = time.monotonic()
    engine = config.RDS_ENGINE
    try:
        if engine in {"mysql", "mariadb"}:
            import pymysql

            connection = pymysql.connect(
                host=config.RDS_HOST,
                port=config.RDS_PORT,
                user=config.RDS_USER,
                password=config.RDS_PASSWORD,
                database=config.RDS_DB,
                connect_timeout=5,
                charset="utf8mb4",
                ssl={"ssl": {}} if config.RDS_SSL else None,
            )
        elif engine in {"postgresql", "postgres", "pg"}:
            import psycopg2

            connection = psycopg2.connect(
                host=config.RDS_HOST,
                port=config.RDS_PORT,
                dbname=config.RDS_DB,
                user=config.RDS_USER,
                password=config.RDS_PASSWORD,
                connect_timeout=5,
                sslmode="require" if config.RDS_SSL else "prefer",
            )
        else:
            _print(f"RDS：未知引擎 {engine}（支持 mysql / postgresql）")
            return False
        cursor = connection.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        cursor.close()
        connection.close()
        elapsed = int((time.monotonic() - started) * 1000)
        _print(
            f"RDS：OK  {engine} {config.RDS_HOST}:{config.RDS_PORT}"
            f" db={config.RDS_DB} ssl={config.RDS_SSL} 延迟={elapsed}ms"
        )
        return True
    except Exception as error:
        _print(f"RDS：失败 {engine} {config.RDS_HOST}:{config.RDS_PORT} -> {error}")
        return False


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    redis_ok = check_redis()
    rds_ok = check_rds()
    return 0 if redis_ok and rds_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())