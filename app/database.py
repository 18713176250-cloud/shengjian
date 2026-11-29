import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterable, Iterator

from app.config import DATABASE_PATH

TASK_AUDIO = "extract_audio"
TASK_TRANSCRIBE = "transcribe"
TASK_SOUND = "detect_sound_events"

ACTIVE_STATUSES = ("queued", "running")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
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


def ensure_column(
    connection: sqlite3.Connection, table: str, column: str, definition: str
) -> None:
    existing = {
        row["name"]
        for row in connection.execute(f"PRAGMA table_info({table})").fetchall()
    }
    if column not in existing:
        connection.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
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

            CREATE TABLE IF NOT EXISTS subtitles (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                text TEXT NOT NULL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_subtitles_project_start
            ON subtitles(project_id, start_ms);

            CREATE TABLE IF NOT EXISTS sound_events (
                id TEXT PRIMARY KEY,
                project_id TEXT NOT NULL,
                start_ms INTEGER NOT NULL,
                end_ms INTEGER NOT NULL,
                label TEXT NOT NULL,
                score REAL,
                source TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (project_id) REFERENCES projects(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_sound_events_project_start
            ON sound_events(project_id, start_ms);
            """
        )
        ensure_column(connection, "tasks", "cloud_task_id", "TEXT")
        ensure_column(connection, "tasks", "attempts", "INTEGER NOT NULL DEFAULT 0")
        ensure_column(connection, "tasks", "updated_at", "TEXT")


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def create_project(
    original_filename: str,
    video_filename: str,
    duration_seconds: float,
    width: int,
    height: int,
    file_size: int,
) -> dict[str, Any]:
    project_id = str(uuid.uuid4())
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO projects (
                id, original_filename, video_filename, duration_seconds,
                width, height, file_size, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ready', ?, ?)
            """,
            (
                project_id,
                original_filename,
                video_filename,
                duration_seconds,
                width,
                height,
                file_size,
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


def create_task(
    project_id: str,
    task_type: str,
    cloud_task_id: str | None = None,
    attempts: int = 0,
) -> dict[str, Any]:
    task_id = str(uuid.uuid4())
    with connect() as connection:
        connection.execute(
            """
            INSERT INTO tasks (
                id, project_id, task_type, status, cloud_task_id, attempts,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?)
            """,
            (
                task_id,
                project_id,
                task_type,
                cloud_task_id,
                attempts,
                utc_now(),
                utc_now(),
            ),
        )
    return get_task(task_id)


def get_task(task_id: str) -> dict[str, Any] | None:
    with connect() as connection:
        row = connection.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
    return row_to_dict(row)


def get_latest_task(
    project_id: str, task_type: str | None = None
) -> dict[str, Any] | None:
    with connect() as connection:
        if task_type is None:
            row = connection.execute(
                """
                SELECT * FROM tasks WHERE project_id = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (project_id,),
            ).fetchone()
        else:
            row = connection.execute(
                """
                SELECT * FROM tasks
                WHERE project_id = ? AND task_type = ?
                ORDER BY created_at DESC LIMIT 1
                """,
                (project_id, task_type),
            ).fetchone()
    return row_to_dict(row)


def count_active_tasks(project_id: str, task_type: str) -> int:
    with connect() as connection:
        row = connection.execute(
            """
            SELECT COUNT(*) AS total FROM tasks
            WHERE project_id = ? AND task_type = ?
              AND status IN ('queued', 'running')
            """,
            (project_id, task_type),
        ).fetchone()
    return int(row["total"])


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
            SET status = 'running', started_at = ?, updated_at = ?,
                error_message = NULL
            WHERE id = ?
            """,
            (timestamp, timestamp, task_id),
        )


def set_task_cloud_id(
    task_id: str, cloud_task_id: str, attempts: int | None = None
) -> None:
    with connect() as connection:
        if attempts is None:
            connection.execute(
                """
                UPDATE tasks SET cloud_task_id = ?, updated_at = ? WHERE id = ?
                """,
                (cloud_task_id, utc_now(), task_id),
            )
        else:
            connection.execute(
                """
                UPDATE tasks
                SET cloud_task_id = ?, attempts = ?, updated_at = ?
                WHERE id = ?
                """,
                (cloud_task_id, attempts, utc_now(), task_id),
            )


def complete_audio_task(task_id: str, project_id: str, audio_filename: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'succeeded', finished_at = ?, updated_at = ?,
                error_message = NULL
            WHERE id = ?
            """,
            (timestamp, timestamp, task_id),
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


def complete_task(task_id: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'succeeded', finished_at = ?, updated_at = ?,
                error_message = NULL
            WHERE id = ?
            """,
            (timestamp, timestamp, task_id),
        )


def fail_task(task_id: str, project_id: str, message: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'failed', error_message = ?, finished_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (message, timestamp, timestamp, task_id),
        )
        connection.execute(
            """
            UPDATE projects
            SET status = 'failed', error_message = ?, updated_at = ?
            WHERE id = ?
            """,
            (message, timestamp, project_id),
        )


def fail_background_task(task_id: str, message: str) -> None:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute(
            """
            UPDATE tasks
            SET status = 'failed', error_message = ?, finished_at = ?,
                updated_at = ?
            WHERE id = ?
            """,
            (message, timestamp, timestamp, task_id),
        )


def recover_interrupted_tasks() -> dict[str, Any]:
    timestamp = utc_now()
    failed = 0
    resume: list[dict[str, Any]] = []
    with connect() as connection:
        interrupted = connection.execute(
            """
            SELECT id, project_id, task_type, cloud_task_id FROM tasks
            WHERE status IN ('queued', 'running')
            """
        ).fetchall()
        for task in interrupted:
            if task["task_type"] == TASK_TRANSCRIBE and task["cloud_task_id"]:
                connection.execute(
                    """
                    UPDATE tasks SET status = 'queued', started_at = NULL,
                        updated_at = ? WHERE id = ?
                    """,
                    (timestamp, task["id"]),
                )
                resume.append(dict(task))
                continue
            message = (
                "服务重启导致提取任务中断，请重新提取音频。"
                if task["task_type"] == TASK_AUDIO
                else "服务重启导致任务中断，请重新发起。"
            )
            connection.execute(
                """
                UPDATE tasks
                SET status = 'failed', error_message = ?, finished_at = ?,
                    updated_at = ?
                WHERE id = ?
                """,
                (message, timestamp, timestamp, task["id"]),
            )
            if task["task_type"] == TASK_AUDIO:
                connection.execute(
                    """
                    UPDATE projects
                    SET status = 'failed', error_message = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (message, timestamp, task["project_id"]),
                )
            failed += 1
    return {"failed": failed, "resume": resume}


def list_subtitles(project_id: str) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT * FROM subtitles WHERE project_id = ?
            ORDER BY start_ms, seq
            """,
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def replace_subtitles(project_id: str, items: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    timestamp = utc_now()
    with connect() as connection:
        existing = {
            row["id"]: row
            for row in connection.execute(
                "SELECT id, source, created_at FROM subtitles WHERE project_id = ?",
                (project_id,),
            ).fetchall()
        }
        connection.execute("DELETE FROM subtitles WHERE project_id = ?", (project_id,))
        for index, item in enumerate(items):
            previous = existing.get(str(item.get("id") or ""))
            connection.execute(
                """
                INSERT INTO subtitles (
                    id, project_id, seq, start_ms, end_ms, text, source,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    project_id,
                    index,
                    int(item["start_ms"]),
                    int(item["end_ms"]),
                    str(item["text"]),
                    str(item.get("source") or (previous["source"] if previous else "manual")),
                    previous["created_at"] if previous else timestamp,
                    timestamp,
                ),
            )
    return list_subtitles(project_id)


def has_subtitles(project_id: str) -> bool:
    with connect() as connection:
        row = connection.execute(
            "SELECT 1 FROM subtitles WHERE project_id = ? LIMIT 1", (project_id,)
        ).fetchone()
    return row is not None


def list_sound_events(project_id: str) -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT * FROM sound_events WHERE project_id = ?
            ORDER BY start_ms
            """,
            (project_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def replace_sound_events(
    project_id: str, items: Iterable[dict[str, Any]], source: str = "manual"
) -> list[dict[str, Any]]:
    timestamp = utc_now()
    with connect() as connection:
        connection.execute("DELETE FROM sound_events WHERE project_id = ?", (project_id,))
        for item in items:
            connection.execute(
                """
                INSERT INTO sound_events (
                    id, project_id, start_ms, end_ms, label, score, source,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(uuid.uuid4()),
                    project_id,
                    int(item["start_ms"]),
                    int(item["end_ms"]),
                    str(item["label"]),
                    float(item["score"]) if item.get("score") is not None else None,
                    str(item.get("source") or source),
                    timestamp,
                    timestamp,
                ),
            )
    return list_sound_events(project_id)


def delete_sound_event(project_id: str, event_id: str) -> bool:
    with connect() as connection:
        cursor = connection.execute(
            "DELETE FROM sound_events WHERE id = ? AND project_id = ?",
            (event_id, project_id),
        )
    return cursor.rowcount > 0


def has_sound_events(project_id: str) -> bool:
    with connect() as connection:
        row = connection.execute(
            "SELECT 1 FROM sound_events WHERE project_id = ? LIMIT 1", (project_id,)
        ).fetchone()
    return row is not None