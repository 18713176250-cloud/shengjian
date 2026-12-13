import json
import queue
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from app.config import (
    APP_DB_BACKEND,
    DATABASE_PATH,
    MYSQL_DATABASE,
    MYSQL_HOST,
    MYSQL_PASSWORD,
    MYSQL_POOL_SIZE,
    MYSQL_PORT,
    MYSQL_USER,
)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# ---------------------------------------------------------------------------
# 连接层：支持 sqlite（本地开发/测试）与 mysql（函数 + RDS 部署）双后端。
# 所有 SQL 使用 sqlite 风格的 ? 占位符；mysql 后端在执行前统一翻译为 %s。
# ---------------------------------------------------------------------------

class MySQLConnection:
    """暴露与 sqlite3.Connection 相似的 execute 接口，行以 dict 返回。"""

    def __init__(self, raw) -> None:
        self._raw = raw

    def execute(self, sql: str, params: tuple = ()):
        from pymysql.cursors import DictCursor

        cursor = self._raw.cursor(DictCursor)
        cursor.execute(sql.replace("?", "%s"), params)
        return cursor

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()


_mysql_pool: queue.LifoQueue | None = None
_mysql_pool_lock = threading.Lock()


def _create_mysql_connection():
    import pymysql

    return pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DATABASE,
        charset="utf8mb4",
        autocommit=False,
        connect_timeout=10,
        read_timeout=60,
        write_timeout=60,
    )


def _checkout_mysql():
    global _mysql_pool
    if _mysql_pool is None:
        with _mysql_pool_lock:
            if _mysql_pool is None:
                _mysql_pool = queue.LifoQueue(maxsize=MYSQL_POOL_SIZE)
    try:
        raw = _mysql_pool.get_nowait()
    except queue.Empty:
        raw = _create_mysql_connection()
    try:
        raw.ping(reconnect=True)
    except Exception:
        try:
            raw.close()
        except Exception:
            pass
        raw = _create_mysql_connection()
    return raw


def _release_mysql(raw) -> None:
    if _mysql_pool is not None and _mysql_pool.qsize() < MYSQL_POOL_SIZE:
        try:
            _mysql_pool.put_nowait(raw)
            return
        except queue.Full:
            pass
    try:
        raw.close()
    except Exception:
        pass


@contextmanager
def connect() -> Iterator[Any]:
    if APP_DB_BACKEND == "mysql":
        raw = _checkout_mysql()
        try:
            yield MySQLConnection(raw)
            raw.commit()
        except Exception:
            raw.rollback()
            raise
        finally:
            _release_mysql(raw)
        return

    connection = sqlite3.connect(DATABASE_PATH, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


MYSQL_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS projects (
        id VARCHAR(36) PRIMARY KEY,
        original_filename VARCHAR(255) NOT NULL,
        video_filename VARCHAR(64) NOT NULL UNIQUE,
        audio_filename VARCHAR(64) UNIQUE,
        duration_seconds DOUBLE NOT NULL,
        width INT NOT NULL,
        height INT NOT NULL,
        file_size BIGINT NOT NULL,
        status VARCHAR(32) NOT NULL,
        error_message TEXT,
        created_at VARCHAR(40) NOT NULL,
        updated_at VARCHAR(40) NOT NULL
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS tasks (
        id VARCHAR(36) PRIMARY KEY,
        project_id VARCHAR(36) NOT NULL,
        task_type VARCHAR(32) NOT NULL,
        status VARCHAR(16) NOT NULL,
        error_message TEXT,
        created_at VARCHAR(40) NOT NULL,
        started_at VARCHAR(40),
        finished_at VARCHAR(40),
        INDEX idx_tasks_project_created (project_id, created_at),
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
    """
    CREATE TABLE IF NOT EXISTS segments (
        id VARCHAR(36) PRIMARY KEY,
        project_id VARCHAR(36) NOT NULL,
        seq INT NOT NULL,
        start_ms BIGINT NOT NULL,
        end_ms BIGINT NOT NULL,
        text TEXT NOT NULL,
        created_at VARCHAR(40) NOT NULL,
        updated_at VARCHAR(40) NOT NULL,
        INDEX idx_segments_project_seq (project_id, seq),
        FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
    """,
)


def init_db() -> None:
    if APP_DB_BACKEND == "mysql":
        with connect() as connection:
            for statement in MYSQL_SCHEMA:
                connection.execute(statement)
        return

    with connect() as connection:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS projects (
                id TEXT PRIMARY KEY,
                original_filename TEXT NOT NULL,
                video_filename TEXT NOT NULL UNIQUE,
                audio_filename TEXT UNIQUE,
                duration_seconds REAL NOT NULL,
                width INTEGER NOT NULL,
                height INTEGER NOT NULL,
                file_size INTEGER NOT NULL,
                status TEXT NOT NULL,
                error_message TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS tasks (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                task_type TEXT NOT NULL,
                status TEXT NOT NULL,
                error_message TEXT,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_tasks_project_created
            ON tasks(project_id, created_at DESC);

            CREATE TABLE IF NOT EXISTS segments (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_segments_project_seq
            ON segments(project_id, seq);

            CREATE TABLE IF NOT EXISTS audio_events (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                label TEXT NOT NULL,
                kind TEXT NOT NULL,
                score REAL NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_audio_events_project_seq
            ON audio_events(project_id, seq);

            CREATE TABLE IF NOT EXISTS subtitle_projects (
                project_id TEXT PRIMARY KEY,
                data TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS sound_lexicon (
                id TEXT PRIMARY KEY,
                label TEXT NOT NULL UNIQUE,
                replacement TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        project_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(projects)")
        }
        if "fps" not in project_columns:
            connection.execute("ALTER TABLE projects ADD COLUMN fps REAL DEFAULT 30")
        event_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(audio_events)")
        }
        if "text" not in event_columns:
            connection.execute("ALTER TABLE audio_events ADD COLUMN text TEXT")


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def create_project(
    original_filename: str,
    video_filename: str,
    duration_seconds: float,
    width: int,
    height: int,
    file_size: int,
    fps: float = 30.0,
) -> dict[str, Any]:
    project_id = str(uuid.uuid4())
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO projects (
                id, original_filename, video_filename, duration_seconds,
                width, height, file_size, status, fps, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?, ?)
            """,
            (
                project_id,
                original_filename,
                video_filename,
                duration_seconds,
                width,
                height,
                file_size,
                fps,
                timestamp,
                timestamp,
            ),
        )
    return get_project(project_id)


def get_project(project_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM projects WHERE id = ?", (project_id,)
        ).fetchone()
    return row_to_dict(row)


def list_projects() -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM projects ORDER BY created_at DESC"
        ).fetchall()
    return [dict(row) for row in rows]


def create_task(project_id: str, task_type: str) -> dict[str, Any]:
    task_id = str(uuid.uuid4())
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO tasks (id, project_id, task_type, status, created_at)
            VALUES (?, ?, ?, 'queued', ?)
            """,
            (task_id, project_id, task_type, utc_now()),
        )
    return get_task(task_id)


def get_task(task_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return row_to_dict(row)


def get_latest_task(project_id: str, task_type: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute(
            """
            SELECT * FROM tasks
            WHERE project_id = ? AND task_type = ?
            ORDER BY created_at DESC LIMIT 1
            """,
            (project_id, task_type),
        ).fetchone()
    return row_to_dict(row)


def set_project_processing(project_id: str) -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE projects
            SET status = 'extracting', error_message = NULL, updated_at = ?
            WHERE id = ?
            """,
            (utc_now(), project_id),
        )


def set_task_running(task_id: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'running', started_at = ?, error_message = NULL
            WHERE id = ?
            """,
            (timestamp, task_id),
        )


def complete_audio_task(task_id: str, project_id: str, audio_filename: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'succeeded', finished_at = ?, error_message = NULL
            WHERE id = ?
            """,
            (timestamp, task_id),
        )
        connection.execute(
            """
            UPDATE projects
            SET status = 'audio_ready', audio_filename = ?, error_message = NULL,
                updated_at = ?
            WHERE id = ?
            """,
            (audio_filename, timestamp, project_id),
        )


def fail_task(task_id: str, project_id: str, message: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'failed', error_message = ?, finished_at = ?
            WHERE id = ?
            """,
            (message, timestamp, task_id),
        )
        connection.execute(
            """
            UPDATE projects
            SET status = 'failed', error_message = ?, updated_at = ?
            WHERE id = ?
            """,
            (message, timestamp, project_id),
        )


def set_project_transcribing(project_id: str) -> None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE projects
            SET status = 'transcribing', error_message = NULL, updated_at = ?
            WHERE id = ?
            """,
            (utc_now(), project_id),
        )


def complete_transcription(task_id: str, project_id: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'succeeded', finished_at = ?, error_message = NULL
            WHERE id = ?
            """,
            (timestamp, task_id),
        )
        connection.execute(
            """
            UPDATE projects
            SET status = 'transcribed', error_message = NULL, updated_at = ?
            WHERE id = ?
            """,
            (timestamp, project_id),
        )


def fail_transcription(task_id: str, project_id: str, message: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'failed', error_message = ?, finished_at = ?
            WHERE id = ?
            """,
            (message, timestamp, task_id),
        )
        connection.execute(
            """
            UPDATE projects
            SET status = 'audio_ready', error_message = NULL, updated_at = ?
            WHERE id = ?
            """,
            (timestamp, project_id),
        )


def replace_segments(project_id: str, segments: list[dict[str, Any]]) -> int:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute("DELETE FROM segments WHERE project_id = ?", (project_id,))
        for index, segment in enumerate(segments):
            connection.execute(
                """
                INSERT INTO segments (
                    id, project_id, seq, start_ms, end_ms, text, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    project_id,
                    index,
                    int(segment["start_ms"]),
                    int(segment["end_ms"]),
                    str(segment["text"]),
                    timestamp,
                    timestamp,
                ),
            )
    return len(segments)


def list_segments(project_id: str) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM segments WHERE project_id = ? ORDER BY seq",
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def replace_events(project_id: str, events: list[dict[str, Any]]) -> int:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            "DELETE FROM audio_events WHERE project_id = ?", (project_id,)
        )
        for index, event in enumerate(events):
            connection.execute(
                """
                INSERT INTO audio_events (
                    id, project_id, seq, start_ms, end_ms, label, kind, score, created_at, text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    project_id,
                    index,
                    int(event["start_ms"]),
                    int(event["end_ms"]),
                    str(event["label"]),
                    str(event["kind"]),
                    float(event["score"]),
                    timestamp,
                    event.get("text"),
                ),
            )
    return len(events)


def list_events(project_id: str) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM audio_events WHERE project_id = ? ORDER BY seq",
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def complete_event_task(task_id: str, project_id: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'succeeded', finished_at = ?, error_message = NULL
            WHERE id = ?
            """,
            (timestamp, task_id),
        )
        connection.execute(
            "UPDATE projects SET updated_at = ? WHERE id = ?",
            (timestamp, project_id),
        )


def fail_event_task(task_id: str, project_id: str, message: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'failed', error_message = ?, finished_at = ?
            WHERE id = ?
            """,
            (message, timestamp, task_id),
        )
        connection.execute(
            "UPDATE projects SET updated_at = ? WHERE id = ?",
            (timestamp, project_id),
        )


def get_event(project_id: str, event_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM audio_events WHERE project_id = ? AND id = ?",
            (project_id, event_id),
        ).fetchone()
    return row_to_dict(row)


def update_event_text(
    project_id: str, event_id: str, text: str
) -> dict[str, Any] | None:
    with connect() as connection:
        connection.execute(
            "UPDATE audio_events SET text = ? WHERE project_id = ? AND id = ?",
            (text, project_id, event_id),
        )
    return get_event(project_id, event_id)


def complete_render_task(task_id: str, project_id: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'succeeded', finished_at = ?, error_message = NULL
            WHERE id = ?
            """,
            (timestamp, task_id),
        )
        connection.execute(
            "UPDATE projects SET updated_at = ? WHERE id = ?",
            (timestamp, project_id),
        )


def fail_render_task(task_id: str, project_id: str, message: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'failed', error_message = ?, finished_at = ?
            WHERE id = ?
            """,
            (message, timestamp, task_id),
        )
        connection.execute(
            "UPDATE projects SET updated_at = ? WHERE id = ?",
            (timestamp, project_id),
        )


def get_segment(project_id: str, segment_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT * FROM segments WHERE project_id = ? AND id = ?",
            (project_id, segment_id),
        ).fetchone()
    return row_to_dict(row)


def update_segment(
    project_id: str,
    segment_id: str,
    text: str,
    start_ms: int,
    end_ms: int,
) -> dict[str, Any] | None:
    with connect() as connection:
        connection.execute(
            """
            UPDATE segments
            SET text = ?, start_ms = ?, end_ms = ?, updated_at = ?
            WHERE project_id = ? AND id = ?
            """,
            (text, start_ms, end_ms, utc_now(), project_id, segment_id),
        )
    return get_segment(project_id, segment_id)


def recover_interrupted_tasks() -> int:
    timestamp = utc_now()
    messages = {
        "extract_audio": "服务重启导致提取任务中断，请重新提取音频。",
        "transcribe": "服务重启导致转写任务中断，请重新转写。",
        "detect_events": "服务重启导致声音事件识别任务中断，请重新识别。",
        "render_video": "服务重启导致字幕视频导出中断，请重新导出。",
        "render_cinema": "服务重启导致影院版导出中断，请重新导出。",
        "render_vertical": "服务重启导致竖屏版导出中断，请重新导出。",
        "render_subtitle_only": "服务重启导致纯字幕版导出中断，请重新导出。",
        "export_package": "服务重启导致放映包生成中断，请重新生成。",
    }
    with connect() as connection:
        interrupted = connection.execute(
            "SELECT id, project_id, task_type FROM tasks WHERE status IN ('queued', 'running')"
        ).fetchall()
        for task in interrupted:
            task_type = task["task_type"]
            message = messages.get(task_type, "服务重启导致任务中断，请重新执行。")
            connection.execute(
                """
                UPDATE tasks
                SET status = 'failed', error_message = ?, finished_at = ?
                WHERE id = ?
                """,
                (message, timestamp, task["id"]),
            )
            if task_type == "transcribe":
                connection.execute(
                    """
                    UPDATE projects
                    SET status = 'audio_ready', error_message = NULL, updated_at = ?
                    WHERE id = ?
                    """,
                    (timestamp, task["project_id"]),
                )
            elif task_type == "extract_audio":
                connection.execute(
                    """
                    UPDATE projects
                    SET status = 'failed', error_message = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (message, timestamp, task["project_id"]),
                )
    return len(interrupted)


def get_subtitle_project(project_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT data FROM subtitle_projects WHERE project_id = ?",
            (project_id,),
        ).fetchone()
    if row is None:
        return None
    try:
        return json.loads(row["data"])
    except json.JSONDecodeError:
        return None


def save_subtitle_project(project_id: str, data: dict[str, Any]) -> dict[str, Any]:
    payload = json.dumps(data, ensure_ascii=False)
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO subtitle_projects (project_id, data, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(project_id) DO UPDATE SET
                data = excluded.data, updated_at = excluded.updated_at
            """,
            (project_id, payload, utc_now()),
        )
    return data


def delete_subtitle_project(project_id: str) -> None:
    with connect() as connection:
        connection.execute(
            "DELETE FROM subtitle_projects WHERE project_id = ?", (project_id,)
        )


def list_lexicon() -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            "SELECT * FROM sound_lexicon ORDER BY label"
        ).fetchall()
    return [dict(row) for row in rows]


def upsert_lexicon(label: str, replacement: str) -> dict[str, Any]:
    timestamp = utc_now()
    with connect() as connection:
        existing = connection.execute(
            "SELECT id FROM sound_lexicon WHERE label = ?", (label,)
        ).fetchone()
        if existing:
            connection.execute(
                "UPDATE sound_lexicon SET replacement = ? WHERE label = ?",
                (replacement, label),
            )
            lexicon_id = existing["id"]
        else:
            lexicon_id = str(uuid.uuid4())
            connection.execute(
                """
                INSERT INTO sound_lexicon (id, label, replacement, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (lexicon_id, label, replacement, timestamp),
            )
    return {"id": lexicon_id, "label": label, "replacement": replacement}


def delete_lexicon(lexicon_id: str) -> None:
    with connect() as connection:
        connection.execute("DELETE FROM sound_lexicon WHERE id = ?", (lexicon_id,))
