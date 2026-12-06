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


if __name__ == "__main__":
    unittest.main()