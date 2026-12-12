import unittest

from app import subtitle_project


class SubtitleProjectTests(unittest.TestCase):
    def setUp(self):
        self.project = {
            "original_filename": "demo.mp4",
            "duration_seconds": 10,
            "width": 1920,
            "height": 1080,
            "fps": 30,
        }
        self.segments = [
            {"id": "s1", "start_ms": 0, "end_ms": 2000, "text": "你好"},
            {"id": "s2", "start_ms": 3000, "end_ms": 5000, "text": "♪这是一段歌声♪"},
        ]
        self.events = [
            {"id": "e1", "start_ms": 1200, "end_ms": 1800, "label": "敲门声", "kind": "sound", "score": 0.8},
            {"id": "e2", "start_ms": 6000, "end_ms": 8000, "label": "背景音乐", "kind": "music", "score": 0.7},
        ]

    def test_build_project_creates_cues_with_lexicon_and_kinds(self):
        data = subtitle_project.build_subtitle_project(
            self.project, self.segments, self.events, [{"label": "敲门声", "replacement": "邻居敲门"}]
        )
        self.assertEqual(data["canvas"]["width"], 1920)
        kinds = [cue["kind"] for cue in data["cues"]]
        self.assertEqual(kinds, ["speech", "sound", "singing", "music"])
        self.assertIn("（邻居敲门）", [cue["text"] for cue in data["cues"]])
        self.assertIn("[♪背景音乐♪]", [cue["text"] for cue in data["cues"]])

    def test_generate_ass_contains_style_and_position(self):
        data = subtitle_project.build_subtitle_project(self.project, self.segments, self.events)
        data["cues"][0]["style"] = {"x": 0.5, "y": 0.8, "color": "#FFF3C4"}
        content = subtitle_project.generate_ass(data)
        self.assertIn("PlayResX: 1920", content)
        self.assertIn("PlayResY: 1080", content)
        self.assertIn("\\pos(960,864)", content)
        self.assertIn("你好", content)

    def test_vertical_canvas_scales_font(self):
        data = subtitle_project.build_subtitle_project(self.project, self.segments, self.events)
        content = subtitle_project.generate_ass(data, width=1080, height=1920, font_scale=1.35)
        self.assertIn("PlayResX: 1080", content)
        self.assertIn("PlayResY: 1920", content)

    def test_subtitle_only_filters_music_events(self):
        data = subtitle_project.build_subtitle_project(self.project, self.segments, self.events)
        content = subtitle_project.generate_ass(
            data, include_kinds={"speech", "singing", "sound"}
        )
        self.assertIn("（敲门声）", content)
        self.assertNotIn("[♪背景音乐♪]", content)

    def test_chapters_from_cues(self):
        data = subtitle_project.build_subtitle_project(self.project, self.segments, self.events)
        chapters = subtitle_project.build_chapters(data, 10000)
        titles = [chapter["title"] for chapter in chapters]
        self.assertEqual(titles[0], "开场")
        self.assertIn("唱歌段", titles)
        self.assertIn("背景音乐", titles)

    def test_long_speech_is_split_into_8_to_12_char_cues(self):
        segments = [
            {
                "id": "s3",
                "start_ms": 0,
                "end_ms": 6000,
                "text": "这是一个很长的句子，需要拆分成多屏显示才能看清",
            }
        ]
        data = subtitle_project.build_subtitle_project(self.project, segments, [])
        speech = [cue for cue in data["cues"] if cue["type"] == "speech"]
        self.assertGreater(len(speech), 1)
        self.assertTrue(all(len(cue["text"]) <= 12 for cue in speech))
        self.assertEqual(data["version"], 2)
        for previous, current in zip(speech, speech[1:]):
            self.assertLessEqual(previous["end_ms"], current["start_ms"])

    def test_display_text_is_at_most_two_lines(self):
        lines = subtitle_project.wrap_two_lines("这是一个十二个字的字幕").splitlines()
        self.assertLessEqual(len(lines), 2)
        self.assertEqual(subtitle_project.wrap_two_lines("你好"), "你好")

    def test_short_event_shows_full_duration(self):
        cue = {
            "type": "event",
            "kind": "sound",
            "start_ms": 1000,
            "end_ms": 9000,
            "text": "（敲门声）",
        }
        # 声音事件按完整持续时间显示，与对白并存，不再被下一条对白截断
        windows = subtitle_project.cue_display_windows(cue, [0, 2000])
        self.assertEqual(windows, [(1000, 9000)])

    def test_long_music_shows_full_duration(self):
        cue = {
            "type": "event",
            "kind": "music",
            "start_ms": 5000,
            "end_ms": 20000,
            "text": "[♪背景音乐♪]",
        }
        windows = subtitle_project.cue_display_windows(cue, [0])
        self.assertEqual(windows, [(5000, 20000)])

    def test_ass_music_uses_flowing_notes(self):
        segments = [{"id": "s1", "start_ms": 0, "end_ms": 4000, "text": "你好"}]
        events = [
            {
                "id": "e1",
                "start_ms": 5000,
                "end_ms": 20000,
                "label": "背景音乐",
                "kind": "music",
                "score": 0.7,
            }
        ]
        data = subtitle_project.build_subtitle_project(self.project, segments, events)
        content = subtitle_project.generate_ass(data)
        # 背景音乐不再输出“背景音乐”文字，而是用专业音符符号流动呈现
        self.assertNotIn("[♪背景音乐♪]", content)
        self.assertIn("Segoe UI Symbol", content)
        self.assertGreater(content.count("\\move("), 5)
        self.assertTrue(any(note in content for note in "♩♪♫♬"))

    def test_srt_shows_full_event_duration(self):
        segments = [{"id": "s1", "start_ms": 0, "end_ms": 4000, "text": "你好"}]
        events = [
            {
                "id": "e1",
                "start_ms": 5000,
                "end_ms": 20000,
                "label": "背景音乐",
                "kind": "music",
                "score": 0.7,
            }
        ]
        data = subtitle_project.build_subtitle_project(self.project, segments, events)
        content = subtitle_project.build_srt_from_cues(data)
        self.assertEqual(content.count("[♪背景音乐♪]"), 1)
        self.assertIn("00:00:05,000 --> 00:00:20,000", content)

    def test_upgrade_v1_splits_existing_long_cues(self):
        old = {
            "version": 1,
            "cues": [
                {
                    "id": "seg-a",
                    "source_id": "a",
                    "type": "speech",
                    "kind": "speech",
                    "text": "这是一个很长的旧字幕需要拆分成多屏显示",
                    "start_ms": 0,
                    "end_ms": 4000,
                    "visible": True,
                    "style": {"color": "#FFFFFF"},
                }
            ],
        }
        upgraded = subtitle_project.upgrade_subtitle_project(old)
        self.assertEqual(upgraded["version"], 2)
        self.assertGreater(len(upgraded["cues"]), 1)
        self.assertTrue(all(len(cue["text"]) <= 12 for cue in upgraded["cues"]))
        self.assertEqual(upgraded["cues"][0]["style"]["color"], "#FFFFFF")


if __name__ == "__main__":
    unittest.main()