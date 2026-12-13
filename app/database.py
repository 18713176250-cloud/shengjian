import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from typing import Any, Iterator

from app.config import DATABASE_PATH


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
                external_id TEXT,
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
        task_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(tasks)")
        }
        if "external_id" not in task_columns:
            connection.execute("ALTER TABLE tasks ADD COLUMN external_id TEXT")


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


def set_task_external_id(task_id: str, external_id: str) -> None:
    with connect() as connection:
        connection.execute(
            "UPDATE tasks SET external_id = ? WHERE id = ?", (external_id, task_id)
        )


def list_resumable_transcriptions() -> list[dict[str, Any]]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT id, project_id, external_id
            FROM tasks
            WHERE task_type = 'transcribe'
              AND status IN ('queued', 'running')
              AND external_id IS NOT NULL
              AND external_id <> ''
            ORDER BY created_at
            """
        ).fetchall()
    return [dict(row) for row in rows]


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
            "SELECT id, project_id, task_type, external_id FROM tasks WHERE status IN ('queued', 'running')"
        ).fetchall()
        resumed = 0
        for task in interrupted:
            task_type = task["task_type"]
            if task_type == "transcribe" and task["external_id"]:
                connection.execute(
                    """
                    UPDATE tasks
                    SET status = 'queued', error_message = NULL, finished_at = NULL
                    WHERE id = ?
                    """,
                    (task["id"],),
                )
                resumed += 1
                continue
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
    return len(interrupted) - resumed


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
