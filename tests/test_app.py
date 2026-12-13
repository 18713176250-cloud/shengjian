import os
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

from fastapi.testclient import TestClient

from app import cloud, database, main
from app.config import AUDIO_DIR, VIDEO_DIR
from app.media import MediaError, MediaInfo, parse_probe_data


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


class ApiFlowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client_context = TestClient(main.app)
        cls.client = cls.client_context.__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.client_context.__exit__(None, None, None)
        TEST_DIRECTORY.cleanup()

    def setUp(self):
        with database.connect() as connection:
            connection.execute("DELETE FROM tasks")
            connection.execute("DELETE FROM projects")
        for directory in (VIDEO_DIR, AUDIO_DIR):
            for path in directory.iterdir():
                if path.is_file():
                    path.unlink()

    def test_demo_auth_protects_app_and_allows_configured_credentials(self):
        with patch("app.main.APP_DEMO_USERNAME", "judge"), patch(
            "app.main.APP_DEMO_PASSWORD", "demo-pass"
        ):
            unauthorized = self.client.get("/")
            self.assertEqual(unauthorized.status_code, 401)
            self.assertIn("Basic", unauthorized.headers["www-authenticate"])

            authorized = self.client.get("/", auth=("judge", "demo-pass"))
            self.assertEqual(authorized.status_code, 200)

            health = self.client.get("/api/health")
            self.assertEqual(health.status_code, 200)

    def test_production_rejects_missing_or_short_demo_password(self):
        with patch("app.main.APP_ENV", "production"), patch(
            "app.main.APP_DEMO_USERNAME", "judge"
        ), patch("app.main.APP_DEMO_PASSWORD", "short"):
            with self.assertRaisesRegex(RuntimeError, "至少需要 16 个字符"):
                with TestClient(main.app):
                    pass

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
        task = database.create_task(project["id"], "extract_audio")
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

    def test_app_config_reports_local_upload_mode(self):
        response = self.client.get("/api/config")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["upload_mode"], "local")
        self.assertEqual(response.json()["max_duration_seconds"], 180)

    def test_presign_rejected_when_obs_mode_disabled(self):
        response = self.client.post(
            "/api/uploads/presign", json={"filename": "demo.mp4"}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("未启用", response.json()["detail"])

    def test_confirm_rejected_when_obs_mode_disabled(self):
        response = self.client.post(
            "/api/uploads/confirm",
            json={"object_key": "videos/1b0f6f1e-8fb1-4d2e-9db4-6b0d3e2f9d11.mp4", "original_filename": "demo.mp4"},
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("未启用", response.json()["detail"])

    def create_audio_ready_project(self):
        project = database.create_project(
            "带音频.mp4", f"{uuid.uuid4()}.mp4", 10, 640, 360, 100
        )
        audio_filename = f"{uuid.uuid4()}.wav"
        with wave.open(str(AUDIO_DIR / audio_filename), "wb") as output:
            output.setnchannels(1)
            output.setsampwidth(2)
            output.setframerate(16000)
            output.writeframes(b"\x00\x00" * 160)
        task = database.create_task(project["id"], "extract_audio")
        database.complete_audio_task(task["id"], project["id"], audio_filename)
        return database.get_project(project["id"])

    def test_transcribe_requires_audio(self):
        project = database.create_project(
            "无音频.mp4", f"{uuid.uuid4()}.mp4", 10, 640, 360, 100
        )
        response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 409)
        self.assertIn("先提取音频", response.json()["detail"])

    @patch("app.main.cloud.is_cloud_configured", return_value=False)
    def test_transcribe_requires_cloud_config(self, _configured_mock):
        project = self.create_audio_ready_project()
        response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 503)
        self.assertIn("未配置", response.json()["detail"])

    @patch("app.main.cloud.transcribe_wav")
    @patch("app.main.cloud.is_cloud_configured", return_value=True)
    def test_transcribe_creates_segments_edits_and_exports_srt(
        self, _configured_mock, transcribe_mock
    ):
        transcribe_mock.return_value = [
            {"start_ms": 0, "end_ms": 1500, "text": "你好"},
            {"start_ms": 1500, "end_ms": 3000, "text": "世界"},
        ]
        project = self.create_audio_ready_project()

        with patch("app.main.audio_events.detect_events", return_value=[]):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 202, response.text)

        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertEqual(detail["status"], "transcribed")
        self.assertEqual(detail["segment_count"], 2)
        self.assertTrue(detail["has_segments"])
        self.assertEqual(detail["latest_transcription_task"]["status"], "succeeded")

        segments = self.client.get(
            f"/api/projects/{project['id']}/segments"
        ).json()["items"]
        self.assertEqual([item["text"] for item in segments], ["你好", "世界"])

        srt = self.client.get(f"/api/projects/{project['id']}/subtitles.srt")
        self.assertEqual(srt.status_code, 200)
        self.assertIn("00:00:00,000 --> 00:00:01,500", srt.text)
        self.assertIn("你好", srt.text)

        segment_id = segments[0]["id"]
        edited = self.client.patch(
            f"/api/projects/{project['id']}/segments/{segment_id}",
            json={"text": "你好呀"},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["text"], "你好呀")
        self.assertIn(
            "你好呀",
            self.client.get(f"/api/projects/{project['id']}/subtitles.srt").text,
        )

        invalid = self.client.patch(
            f"/api/projects/{project['id']}/segments/{segment_id}",
            json={"text": "   "},
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("不能为空", invalid.json()["detail"])

    @patch(
        "app.main.cloud.transcribe_wav",
        side_effect=cloud.CloudError("SIS 识别失败", 502),
    )
    @patch("app.main.cloud.is_cloud_configured", return_value=True)
    def test_transcribe_failure_keeps_audio_and_records_error(
        self, _configured_mock, _transcribe_mock
    ):
        project = self.create_audio_ready_project()
        with patch("app.main.audio_events.detect_events", return_value=[]):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 202)

        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertEqual(detail["status"], "audio_ready")
        self.assertTrue(detail["has_audio"])
        self.assertEqual(detail["latest_transcription_task"]["status"], "failed")
        self.assertIn("识别失败", detail["latest_transcription_task"]["error_message"])

    def test_detect_events_requires_audio(self):
        project = database.create_project(
            "无音频.mp4", f"{uuid.uuid4()}.mp4", 10, 640, 360, 100
        )
        response = self.client.post(f"/api/projects/{project['id']}/detect-events")
        self.assertEqual(response.status_code, 409)
        self.assertIn("先提取音频", response.json()["detail"])

    def test_detect_events_saves_and_lists_events(self):
        project = self.create_audio_ready_project()
        detected = [
            {"start_ms": 0, "end_ms": 900, "label": "敲门声", "kind": "sound", "score": 0.82},
            {"start_ms": 1200, "end_ms": 2400, "label": "唱歌", "kind": "singing", "score": 0.64},
        ]
        with patch("app.main.audio_events.detect_events", return_value=detected):
            response = self.client.post(f"/api/projects/{project['id']}/detect-events")
        self.assertEqual(response.status_code, 202, response.text)

        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertEqual(detail["event_count"], 2)
        self.assertTrue(detail["has_events"])
        self.assertEqual(detail["latest_event_task"]["status"], "succeeded")

        events = self.client.get(
            f"/api/projects/{project['id']}/events"
        ).json()["items"]
        self.assertEqual([event["label"] for event in events], ["敲门声", "唱歌"])
        self.assertEqual(events[0]["kind"], "sound")

    @patch("app.main.cloud.transcribe_wav")
    @patch("app.main.cloud.is_cloud_configured", return_value=True)
    def test_transcribe_marks_singing_and_refines_text(
        self, _configured_mock, transcribe_mock
    ):
        transcribe_mock.return_value = [
            {"start_ms": 0, "end_ms": 1500, "text": "因该 这样，，"}
        ]
        project = self.create_audio_ready_project()
        detected = [
            {"start_ms": 0, "end_ms": 2000, "label": "唱歌", "kind": "singing", "score": 0.8}
        ]
        with patch("app.main.audio_events.detect_events", return_value=detected), patch(
            "app.main.singing.enrich_segments",
            side_effect=lambda audio, segments, events: segments,
        ):
            response = self.client.post(f"/api/projects/{project['id']}/transcribe")
        self.assertEqual(response.status_code, 202, response.text)

        segments = self.client.get(
            f"/api/projects/{project['id']}/segments"
        ).json()["items"]
        self.assertEqual(segments[0]["text"], "♪应该这样♪")

    def test_subtitle_items_include_events_and_can_edit_event_text(self):
        project = self.create_audio_ready_project()
        database.replace_segments(
            project["id"],
            [{"start_ms": 0, "end_ms": 2000, "text": "你好"}],
        )
        database.replace_events(
            project["id"],
            [
                {"start_ms": 1200, "end_ms": 1800, "label": "敲门声", "kind": "sound", "score": 0.82},
                {"start_ms": 6000, "end_ms": 7000, "label": "猫叫", "kind": "sound", "score": 0.9},
            ],
        )

        items = self.client.get(
            f"/api/projects/{project['id']}/subtitle-items"
        ).json()["items"]
        types = [(item["type"], item["text"]) for item in items]
        self.assertIn(("speech", "你好"), types)
        self.assertIn(("event", "（敲门声）"), types)
        self.assertIn(("event", "（猫叫）"), types)

        event_id = next(item["id"] for item in items if item["text"] == "（敲门声）")
        edited = self.client.patch(
            f"/api/projects/{project['id']}/events/{event_id}",
            json={"text": "（门外传来敲门声）"},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["text"], "（门外传来敲门声）")

        srt = self.client.get(f"/api/projects/{project['id']}/subtitles.srt").text
        self.assertIn("你好 （门外传来敲门声）", srt)
        self.assertIn("（猫叫）", srt)

    def test_render_video_requires_subtitles(self):
        project = self.create_audio_ready_project()
        response = self.client.post(f"/api/projects/{project['id']}/render-video")
        self.assertEqual(response.status_code, 409)

    def test_render_video_task_is_queued(self):
        project = self.create_audio_ready_project()
        (VIDEO_DIR / project["video_filename"]).write_bytes(b"fake-video")
        database.replace_segments(
            project["id"],
            [{"start_ms": 0, "end_ms": 1500, "text": "你好"}],
        )
        with patch("app.main.run_render_video") as render_mock:
            response = self.client.post(f"/api/projects/{project['id']}/render-video")
        self.assertEqual(response.status_code, 202, response.text)
        render_mock.assert_called_once()
        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertEqual(detail["latest_render_task"]["task_type"], "render_video")

    @patch("app.main.singing.enrich_segments")
    @patch("app.main.audio_events.detect_events", return_value=[])
    @patch("app.main.cloud.transcribe_wav")
    @patch("app.main.cloud.is_cloud_configured", return_value=True)
    def test_start_pipeline_extracts_then_transcribes(
        self, _configured_mock, transcribe_mock, _events_mock, singing_mock
    ):
        transcribe_mock.return_value = [
            {"start_ms": 0, "end_ms": 1500, "text": "你好"},
            {"start_ms": 1500, "end_ms": 3000, "text": "世界"},
        ]
        singing_mock.side_effect = lambda audio, segments, events: segments
        project = database.create_project(
            "一键流程.mp4", f"{uuid.uuid4()}.mp4", 10, 640, 360, 100
        )

        async def write_test_audio(_, audio_path):
            with wave.open(str(audio_path), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16000)
                output.writeframes(b"\x00\x00" * 160)

        with patch("app.main.extract_audio", new_callable=AsyncMock) as extract_mock:
            extract_mock.side_effect = write_test_audio
            response = self.client.post(f"/api/projects/{project['id']}/start")
        self.assertEqual(response.status_code, 202, response.text)

        detail = self.client.get(f"/api/projects/{project['id']}").json()
        self.assertEqual(detail["status"], "transcribed")
        self.assertTrue(detail["has_audio"])
        self.assertEqual(detail["segment_count"], 2)
        self.assertEqual(detail["latest_audio_task"]["status"], "succeeded")
        self.assertEqual(detail["latest_transcription_task"]["status"], "succeeded")

    def test_project_page_redirects_transcribed_project_to_editor(self):
        project = self.create_audio_ready_project()
        database.replace_segments(
            project["id"], [{"start_ms": 0, "end_ms": 1000, "text": "你好"}]
        )
        response = self.client.get(
            f"/projects/{project['id']}", follow_redirects=False
        )
        self.assertEqual(response.status_code, 307)
        self.assertTrue(response.headers["location"].endswith("/editor"))

    def test_start_returns_existing_transcription_without_new_task(self):
        project = self.create_audio_ready_project()
        database.replace_segments(
            project["id"], [{"start_ms": 0, "end_ms": 1000, "text": "你好"}]
        )
        with patch("app.main.database.create_task") as create_mock:
            response = self.client.post(f"/api/projects/{project['id']}/start")
        self.assertEqual(response.status_code, 202)
        create_mock.assert_not_called()

    def test_restart_marks_unfinished_transcription_and_restores_audio(self):
        project = self.create_audio_ready_project()
        task = database.create_task(project["id"], "transcribe")
        database.set_project_transcribing(project["id"])
        database.set_task_running(task["id"])

        with TestClient(main.app):
            detail = self.client.get(f"/api/projects/{project['id']}").json()
            self.assertEqual(detail["status"], "audio_ready")
            self.assertTrue(detail["has_audio"])
            self.assertEqual(detail["latest_transcription_task"]["status"], "failed")
            self.assertIn("转写", detail["latest_transcription_task"]["error_message"])


if __name__ == "__main__":
    unittest.main()
