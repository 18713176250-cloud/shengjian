import os
import sqlite3
import tempfile
import unittest
import uuid
import wave
from pathlib import Path
from unittest.mock import AsyncMock, patch

TEST_DIRECTORY = tempfile.TemporaryDirectory()
TEST_ROOT = Path(TEST_DIRECTORY.name)
os.environ["APP_DATA_DIR"] = str(TEST_ROOT / "storage")
os.environ["APP_DATABASE_PATH"] = str(TEST_ROOT / "storage" / "test.db")
os.environ["APP_MODEL_DIR"] = str(TEST_ROOT / "storage" / "models")

from fastapi.testclient import TestClient

from app import database, integrations, main
from app.config import AUDIO_DIR, VIDEO_DIR
from app.media import MediaError, MediaInfo, parse_probe_data
from app.sound_events import build_events
from app.subtitles import (
    build_dialogue_srt,
    build_merged_srt,
    format_srt_timestamp,
    parse_timestamp,
)


def valid_probe_data():
    return {
        "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "12.5"},
        "streams": [
            {"codec_type": "video", "width": 1280, "height": 720},
            {"codec_type": "audio"},
        ],
    }


class MediaParsingTests(unittest.TestCase):
    def test_valid_mp4(self):
        info = parse_probe_data(valid_probe_data())
        self.assertEqual(info, MediaInfo(12.5, 1280, 720))

    def test_rejects_non_mp4(self):
        payload = valid_probe_data()
        payload["format"]["format_name"] = "matroska,webm"
        with self.assertRaisesRegex(MediaError, "真实格式不是 MP4"):
            parse_probe_data(payload)

    def test_rejects_missing_audio(self):
        payload = valid_probe_data()
        payload["streams"] = [payload["streams"][0]]
        with self.assertRaisesRegex(MediaError, "未检测到音轨"):
            parse_probe_data(payload)

    def test_rejects_over_duration(self):
        payload = valid_probe_data()
        payload["format"]["duration"] = "180.01"
        with self.assertRaisesRegex(MediaError, "超过 3 分钟"):
            parse_probe_data(payload)


class TimestampTests(unittest.TestCase):
    def test_formats_srt_timestamp(self):
        self.assertEqual(format_srt_timestamp(1200), "00:00:01,200")
        self.assertEqual(format_srt_timestamp(3_723_004), "01:02:03,004")

    def test_parses_supported_formats(self):
        self.assertEqual(parse_timestamp("00:00:01,200"), 1200)
        self.assertEqual(parse_timestamp("01:02:03.004"), 3_723_004)
        self.assertEqual(parse_timestamp("1500"), 1500)

    def test_rejects_bad_format(self):
        with self.assertRaises(ValueError):
            parse_timestamp("1分20秒")


class MergedSrtTests(unittest.TestCase):
    def test_merges_sound_into_overlapping_dialogue(self):
        subtitles = [{"start_ms": 0, "end_ms": 3000, "text": "大家好"}]
        events = [{"start_ms": 1000, "end_ms": 1500, "label": "掌声"}]
        content = build_merged_srt(subtitles, events)
        self.assertIn("00:00:00,000 --> 00:00:01,000\n大家好", content)
        self.assertIn("00:00:01,000 --> 00:00:01,500\n大家好 ［掌声］", content)
        self.assertIn("00:00:01,500 --> 00:00:03,000\n大家好", content)

    def test_adjacent_same_content_is_merged(self):
        subtitles = [
            {"start_ms": 0, "end_ms": 1000, "text": "第一段"},
            {"start_ms": 1000, "end_ms": 2000, "text": "第一段"},
        ]
        content = build_merged_srt(subtitles, [])
        self.assertIn("00:00:00,000 --> 00:00:02,000", content)
        self.assertEqual(content.count("第一段"), 1)

    def test_dialogue_srt_skips_empty_text(self):
        content = build_dialogue_srt(
            [
                {"start_ms": 0, "end_ms": 1000, "text": "保留"},
                {"start_ms": 1000, "end_ms": 2000, "text": "  "},
            ]
        )
        self.assertIn("保留", content)
        self.assertNotIn("--> 00:00:02,000", content)


class SoundEventTests(unittest.TestCase):
    CLASS_NAMES = ["Speech", "Applause", "Knock", "Music"]

    def test_threshold_and_adjacent_windows_merge(self):
        scores = [
            [0.0, 0.10, 0.0, 0.0],
            [0.0, 0.50, 0.0, 0.0],
            [0.0, 0.60, 0.0, 0.0],
            [0.0, 0.10, 0.0, 0.0],
            [0.0, 0.10, 0.0, 0.0],
        ]
        events = build_events(scores, self.CLASS_NAMES, total_ms=3000)
        applause = [event for event in events if event["label"] == "掌声"]
        self.assertEqual(len(applause), 1)
        self.assertEqual(applause[0]["start_ms"], 480)
        self.assertEqual(applause[0]["end_ms"], 1920)
        self.assertAlmostEqual(applause[0]["score"], 0.6)

    def test_below_threshold_creates_nothing(self):
        scores = [[0.0, 0.2, 0.0, 0.0]] * 5
        self.assertEqual(build_events(scores, self.CLASS_NAMES, total_ms=3000), [])

    def test_short_knock_is_kept_with_per_label_duration(self):
        scores = [
            [0.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, 0.45, 0.0],
            [0.0, 0.0, 0.0, 0.0],
            [0.0, 0.0, 0.0, 0.0],
        ]
        events = build_events(
            scores,
            self.CLASS_NAMES,
            total_ms=3000,
            min_durations_ms={"敲门声": 150},
        )
        self.assertEqual([event["label"] for event in events], ["敲门声"])
        self.assertEqual(events[0]["end_ms"] - events[0]["start_ms"], 960)

    def test_events_are_clipped_to_total_duration(self):
        scores = [[0.0, 0.9, 0.0, 0.0]] * 3
        events = build_events(scores, self.CLASS_NAMES, total_ms=1000)
        self.assertTrue(all(event["end_ms"] <= 1000 for event in events))


class MigrationTests(unittest.TestCase):
    def test_old_database_is_upgraded_in_place(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "old.db"
            connection = sqlite3.connect(path)
            connection.executescript(
                """
                CREATE TABLE projects (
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
                CREATE TABLE tasks (
                    id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT
                );
                INSERT INTO projects VALUES (
                    'p1', '旧项目.mp4', 'v.mp4', NULL, 12.5, 1280, 720, 100,
                    'audio_ready', NULL, 'now', 'now'
                );
                INSERT INTO tasks VALUES (
                    't1', 'p1', 'extract_audio', 'succeeded', NULL, 'now', 'now', 'now'
                );
                """
            )
            connection.close()
            with patch.object(database, "DATABASE_PATH", path):
                database.init_db()
                with database.connect() as upgraded:
                    columns = {
                        row["name"]
                        for row in upgraded.execute("PRAGMA table_info(tasks)").fetchall()
                    }
                    tables = {
                        row["name"]
                        for row in upgraded.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        ).fetchall()
                    }
                    project = upgraded.execute(
                        "SELECT * FROM projects WHERE id = 'p1'"
                    ).fetchone()
            self.assertIn("cloud_task_id", columns)
            self.assertIn("attempts", columns)
            self.assertIn("subtitles", tables)
            self.assertIn("sound_events", tables)
            self.assertEqual(project["original_filename"], "旧项目.mp4")

    def test_recovery_resumes_transcription_with_cloud_id(self):
        project = database.create_project(
            "resume.mp4", f"{uuid.uuid4()}.mp4", 10, 640, 360, 100
        )
        task = database.create_task(
            project["id"], database.TASK_TRANSCRIBE, cloud_task_id="job-9", attempts=1
        )
        database.set_task_running(task["id"])
        recovery = database.recover_interrupted_tasks()
        self.assertEqual([item["id"] for item in recovery["resume"]], [task["id"]])
        self.assertEqual(database.get_task(task["id"])["status"], "queued")


class FakePipeline:
    def __init__(self, segments=None, failure=None):
        self.segments = segments or [
            {"start_ms": 1000, "end_ms": 2500, "text": "请大家注意安全。"},
            {"start_ms": 3000, "end_ms": 4200, "text": "下一站到站。"},
        ]
        self.failure = failure

    def submit(self, audio_path, project_id):
        if self.failure:
            raise self.failure
        return "job-test-001"

    def collect(self, job_id):
        if self.failure:
            raise self.failure
        return {"status": "finished", "segments": self.segments, "audio_duration_ms": 12500}


class FakeDetector:
    def detect(self, audio_path):
        return [
            {"start_ms": 500, "end_ms": 1500, "label": "掌声", "score": 0.82},
            {"start_ms": 6000, "end_ms": 6800, "label": "敲门声", "score": 0.41},
        ]


class ApiFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_context = TestClient(main.app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)

    def setUp(self):
        with database.connect() as connection:
            connection.execute("DELETE FROM sound_events")
            connection.execute("DELETE FROM subtitles")
            connection.execute("DELETE FROM tasks")
            connection.execute("DELETE FROM projects")
        for directory in (VIDEO_DIR, AUDIO_DIR):
            for path in directory.iterdir():
                if path.is_file():
                    path.unlink()

    def create_audio_project(self, duration=12.5):
        project = database.create_project(
            "示例.mp4", f"{uuid.uuid4()}.mp4", duration, 1280, 720, 1024
        )
        audio_name = f"{uuid.uuid4()}.wav"
        with wave.open(str(AUDIO_DIR / audio_name), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\x00\x00" * 16000)
        with database.connect() as connection:
            connection.execute(
                "UPDATE projects SET audio_filename = ?, status = 'audio_ready' WHERE id = ?",
                (audio_name, project["id"]),
            )
        return database.get_project(project["id"])

    @patch("app.main.probe_media", new_callable=AsyncMock)
    def test_upload_extract_play_download_and_persist(self, probe_mock):
        probe_mock.return_value = MediaInfo(12.5, 1280, 720)
        response = self.client.post(
            "/api/projects",
            files={"file": ("我的示例.mp4", b"fake-mp4-content", "video/mp4")},
        )
        self.assertEqual(response.status_code, 201, response.text)
        project = response.json()
        self.assertEqual(project["original_filename"], "我的示例.mp4")
        self.assertNotIn("我的示例", project["video_filename"])
        self.assertEqual(project["status"], "ready")
        self.assertFalse(project["has_subtitles"])
        self.assertTrue((VIDEO_DIR / project["video_filename"]).is_file())

        async def write_test_audio(_, audio_path):
            with wave.open(str(audio_path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(b"\x00\x00" * 160)

        with patch("app.main.extract_audio", new_callable=AsyncMock) as extract_mock:
            extract_mock.side_effect = write_test_audio
            extraction = self.client.post(f"/api/projects/{project['id']}/extract-audio")
            self.assertEqual(extraction.status_code, 202, extraction.text)

        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertEqual(detail["status"], "audio_ready")
        self.assertEqual(detail["latest_audio_task"]["status"], "succeeded")
        self.assertTrue(detail["has_audio"])
        audio_path = AUDIO_DIR / detail["audio_filename"]
        with wave.open(str(audio_path), "rb") as audio_file:
            self.assertEqual(audio_file.getnchannels(), 1)
            self.assertEqual(audio_file.getsampwidth(), 2)
            self.assertEqual(audio_file.getframerate(), 16000)

        audio_response = self.client.get(detail["audio_url"])
        self.assertEqual(audio_response.status_code, 200)
        self.assertEqual(audio_response.headers["content-type"], "audio/wav")
        download_response = self.client.get(detail["audio_download_url"])
        self.assertEqual(download_response.status_code, 200)
        self.assertIn("attachment", download_response.headers["content-disposition"])

        with TestClient(main.app) as restarted_client:
            history = restarted_client.get("/api/projects")
            self.assertEqual(history.status_code, 200)
            self.assertEqual(len(history.json()["items"]), 1)
            self.assertEqual(history.json()["items"][0]["id"], project["id"])

    def test_rejects_wrong_extension(self):
        response = self.client.post(
            "/api/projects",
            files={"file": ("example.avi", b"not-a-video", "video/avi")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("仅支持 MP4", response.json()["detail"])
        self.assertEqual(list(VIDEO_DIR.iterdir()), [])

    @patch("app.main.probe_media", new_callable=AsyncMock)
    def test_failed_upload_does_not_leave_file(self, probe_mock):
        probe_mock.side_effect = MediaError("未检测到音轨，无法提取音频。请上传包含声音的视频。")
        response = self.client.post(
            "/api/projects",
            files={"file": ("silent.mp4", b"fake-mp4-content", "video/mp4")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("未检测到音轨", response.json()["detail"])
        self.assertEqual(list(VIDEO_DIR.iterdir()), [])
        self.assertEqual(database.list_projects(), [])

    @patch("app.main.probe_media", new_callable=AsyncMock)
    def test_rejects_over_size_and_cleans_file(self, probe_mock):
        with patch("app.main.MAX_FILE_BYTES", 4):
            response = self.client.post(
                "/api/projects",
                files={"file": ("large.mp4", b"too-large", "video/mp4")},
            )
        self.assertEqual(response.status_code, 413)
        self.assertIn("超过 100 MB", response.json()["detail"])
        probe_mock.assert_not_awaited()
        self.assertEqual(list(VIDEO_DIR.iterdir()), [])

    @patch("app.main.probe_media", new_callable=AsyncMock)
    def test_extraction_failure_is_visible_and_retryable(self, probe_mock):
        probe_mock.return_value = MediaInfo(12.5, 1280, 720)
        project = self.client.post(
            "/api/projects",
            files={"file": ("demo.mp4", b"fake-mp4-content", "video/mp4")},
        ).json()
        with patch("app.main.extract_audio", new_callable=AsyncMock) as extract_mock:
            extract_mock.side_effect = MediaError("未检测到 FFmpeg，请先安装 FFmpeg 并加入系统 PATH。", 503)
            response = self.client.post(f"/api/projects/{project['id']}/extract-audio")
            self.assertEqual(response.status_code, 202)
        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertEqual(detail["status"], "failed")
        self.assertEqual(detail["latest_audio_task"]["status"], "failed")
        self.assertIn("未检测到 FFmpeg", detail["error_message"])

    def test_restart_marks_unfinished_task_as_failed(self):
        project = database.create_project("demo.mp4", f"{uuid.uuid4()}.mp4", 10, 640, 360, 100)
        task = database.create_task(project["id"], database.TASK_AUDIO)
        database.set_project_processing(project["id"])
        database.set_task_running(task["id"])
        with TestClient(main.app):
            detail = self.client.get(f"/api/projects/{project['id']}").json()
            self.assertEqual(detail["status"], "failed")
            self.assertEqual(detail["latest_audio_task"]["status"], "failed")
            self.assertIn("服务重启", detail["error_message"])

    def test_unknown_project_has_chinese_404(self):
        response = self.client.get(f"/api/projects/{uuid.uuid4()}")
        self.assertEqual(response.status_code, 404)
        self.assertIn("未找到该项目", response.json()["detail"])

    def test_transcribe_requires_audio(self):
        project = database.create_project(
            "no-audio.mp4", f"{uuid.uuid4()}.mp4", 10, 640, 360, 100
        )
        with patch.object(integrations, "transcribe_available", return_value=True):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 409)
        self.assertIn("请先提取音频", response.json()["detail"])

    def test_transcribe_without_cloud_config_returns_503(self):
        project = self.create_audio_project()
        with (
            patch.object(integrations, "transcribe_available", return_value=False),
            patch.object(
                integrations,
                "cloud_config_missing",
                return_value=["HUAWEICLOUD_ACCESS_KEY", "OBS_BUCKET"],
            ),
        ):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 503)
        self.assertIn("尚未配置华为云", response.json()["detail"])
        self.assertIn("HUAWEICLOUD_ACCESS_KEY", response.json()["detail"])

    def test_transcribe_saves_segments_and_downloads_srt(self):
        project = self.create_audio_project()
        with (
            patch.object(integrations, "transcribe_available", return_value=True),
            patch.object(
                integrations,
                "create_transcription_pipeline",
                return_value=FakePipeline(),
            ),
        ):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
            self.assertEqual(response.status_code, 202, response.text)

        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertTrue(detail["has_subtitles"])
        self.assertEqual(detail["latest_transcribe_task"]["status"], "succeeded")
        self.assertTrue(detail["latest_transcribe_task"]["cloud_task_id"])

        payload = self.client.get(f"/api/projects/{project['id']}/subtitles").json()
        self.assertEqual(len(payload["items"]), 2)
        self.assertEqual(payload["items"][0]["start_ms"], 1000)
        self.assertEqual(payload["items"][0]["source"], "sis")

        srt = self.client.get(f"/api/projects/{project['id']}/subtitles.srt")
        self.assertEqual(srt.status_code, 200)
        self.assertIn("00:00:01,000 --> 00:00:02,500", srt.text)
        self.assertIn("请大家注意安全。", srt.text)
        self.assertIn("charset=utf-8", srt.headers["content-type"].lower())

    def test_transcribe_failure_is_visible_and_retryable(self):
        project = self.create_audio_project()
        failure = integrations.IntegrationError("华为云鉴权失败（HTTP 401）。")
        with (
            patch.object(integrations, "transcribe_available", return_value=True),
            patch.object(
                integrations,
                "create_transcription_pipeline",
                return_value=FakePipeline(failure=failure),
            ),
        ):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
            self.assertEqual(response.status_code, 202)

        detail = self.client.get(f"/api/projects/{project['id']}").json()
        task = detail["latest_transcribe_task"]
        self.assertEqual(task["status"], "failed")
        self.assertIn("鉴权失败", task["error_message"])
        self.assertEqual(detail["status"], "audio_ready")
        self.assertFalse(detail["has_subtitles"])

    def test_repeat_transcribe_request_is_rejected(self):
        project = self.create_audio_project()
        database.create_task(project["id"], database.TASK_TRANSCRIBE)
        with patch.object(integrations, "transcribe_available", return_value=True):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 409)
        self.assertIn("正在进行", response.json()["detail"])

    def test_subtitle_edit_is_validated_and_persisted(self):
        project = self.create_audio_project()
        project_id = project["id"]
        valid = {
            "items": [
                {"start_ms": 0, "end_ms": 1200, "text": "第一句"},
                {"start_ms": 1500, "end_ms": 3000, "text": "第二句"},
            ]
        }
        response = self.client.put(f"/api/projects/{project_id}/subtitles", json=valid)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(len(response.json()["items"]), 2)

        detail = self.client.get(f"/api/projects/{project_id}").json()
        self.assertTrue(detail["has_subtitles"])
        reloaded = self.client.get(f"/api/projects/{project_id}/subtitles").json()
        self.assertEqual(reloaded["items"][1]["text"], "第二句")

        bad_time = {"items": [{"start_ms": 2000, "end_ms": 2000, "text": "错误"}]}
        response = self.client.put(f"/api/projects/{project_id}/subtitles", json=bad_time)
        self.assertEqual(response.status_code, 400)
        self.assertIn("结束时间必须晚于开始时间", response.json()["detail"])

        too_long = {
            "items": [{"start_ms": 0, "end_ms": int(12.5 * 1000) + 1, "text": "超出"}]
        }
        response = self.client.put(f"/api/projects/{project_id}/subtitles", json=too_long)
        self.assertEqual(response.status_code, 400)
        self.assertIn("超出视频时长", response.json()["detail"])

        empty_text = {"items": [{"start_ms": 0, "end_ms": 1000, "text": "   "}]}
        response = self.client.put(f"/api/projects/{project_id}/subtitles", json=empty_text)
        self.assertEqual(response.status_code, 400)
        self.assertIn("不能为空", response.json()["detail"])

    def test_sound_detection_unavailable_returns_503(self):
        project = self.create_audio_project()
        with patch.object(
            integrations,
            "sound_detection_available",
            return_value=(False, "缺少依赖：tensorflow"),
        ):
            response = self.client.post(
                f"/api/projects/{project['id']}/detect-sound-events"
            )
        self.assertEqual(response.status_code, 503)
        self.assertIn("缺少依赖", response.json()["detail"])

    def test_detect_events_save_edit_delete_and_merged_srt(self):
        project = self.create_audio_project()
        project_id = project["id"]
        with (
            patch.object(
                integrations, "sound_detection_available", return_value=(True, "")
            ),
            patch.object(
                integrations, "create_sound_detector", return_value=FakeDetector()
            ),
        ):
            response = self.client.post(
                f"/api/projects/{project_id}/detect-sound-events"
            )
            self.assertEqual(response.status_code, 202, response.text)

        detail = self.client.get(f"/api/projects/{project_id}").json()
        self.assertTrue(detail["has_sound_events"])
        self.assertEqual(detail["latest_sound_task"]["status"], "succeeded")

        events = self.client.get(f"/api/projects/{project_id}/sound-events").json()
        self.assertEqual([item["label"] for item in events["items"]], ["掌声", "敲门声"])
        self.assertAlmostEqual(events["items"][0]["score"], 0.82)

        self.client.put(
            f"/api/projects/{project_id}/subtitles",
            json={"items": [{"start_ms": 0, "end_ms": 3000, "text": "大家好"}]},
        )
        merged = self.client.get(f"/api/projects/{project_id}/merged.srt")
        self.assertEqual(merged.status_code, 200)
        self.assertIn("大家好 ［掌声］", merged.text)

        sound_srt = self.client.get(f"/api/projects/{project_id}/sound-events.srt")
        self.assertIn("00:00:00,500 --> 00:00:01,500", sound_srt.text)
        self.assertIn("［掌声］", sound_srt.text)

        edited = {
            "items": [
                {"start_ms": 500, "end_ms": 1400, "label": "掌声"},
                {"start_ms": 6000, "end_ms": 6800, "label": "敲门声"},
            ]
        }
        saved = self.client.put(f"/api/projects/{project_id}/sound-events", json=edited)
        self.assertEqual(saved.status_code, 200)
        self.assertEqual(saved.json()["items"][0]["end_ms"], 1400)

        first_id = saved.json()["items"][0]["id"]
        removed = self.client.delete(
            f"/api/projects/{project_id}/sound-events/{first_id}"
        )
        self.assertEqual(removed.status_code, 200)
        self.assertEqual(len(removed.json()["items"]), 1)

    def test_health_reports_second_phase_capabilities(self):
        with patch.object(
            integrations, "sound_detection_available", return_value=(True, "")
        ), patch.object(integrations, "transcribe_available", return_value=False):
            payload = self.client.get("/api/health").json()
        self.assertIn("transcription_configured", payload)
        self.assertIn("sound_detection_available", payload)
        self.assertFalse(payload["transcription_configured"])


if __name__ == "__main__":
    unittest.main()