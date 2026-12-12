import unittest
from unittest.mock import patch

from app import singing


class EnrichSegmentsTests(unittest.TestCase):
    def setUp(self):
        self.segments = [{"start_ms": 0, "end_ms": 3000, "text": "音近错字"}]
        self.events = [
            {"start_ms": 500, "end_ms": 2500, "label": "唱歌", "kind": "singing", "score": 0.8}
        ]

    def test_replaces_matching_segment_with_lyrics(self):
        result = singing.enrich_segments(
            "audio.wav",
            self.segments,
            self.events,
            recognizer=lambda audio, start, end: "你好世界",
            min_overlap_ms=200,
        )
        self.assertEqual(result[0]["text"], "♪你好世界♪")

    def test_no_singing_event_keeps_segments(self):
        result = singing.enrich_segments(
            "audio.wav",
            self.segments,
            [{"kind": "speech"}],
            recognizer=lambda audio, start, end: "x",
        )
        self.assertEqual(result, self.segments)

    def test_disabled_keeps_segments(self):
        with patch.object(singing.config, "SINGING_LYRICS_ENABLED", False):
            result = singing.enrich_segments(
                "audio.wav",
                self.segments,
                self.events,
                recognizer=lambda audio, start, end: "歌词",
            )
        self.assertEqual(result, self.segments)

    def test_empty_lyrics_uses_fallback(self):
        result = singing.enrich_segments(
            "audio.wav",
            self.segments,
            self.events,
            recognizer=lambda audio, start, end: "   ",
            min_overlap_ms=200,
        )
        self.assertEqual(result[0]["text"], singing.config.SINGING_FALLBACK_TEXT)

    def test_recognizer_error_uses_fallback(self):
        def boom(audio, start, end):
            raise RuntimeError("推理失败")

        result = singing.enrich_segments(
            "audio.wav", self.segments, self.events, recognizer=boom, min_overlap_ms=200
        )
        self.assertEqual(result[0]["text"], singing.config.SINGING_FALLBACK_TEXT)

    def test_adds_new_segment_when_no_overlap(self):
        segments = [{"start_ms": 9000, "end_ms": 9500, "text": "其他"}]
        result = singing.enrich_segments(
            "audio.wav",
            segments,
            self.events,
            recognizer=lambda audio, start, end: "啦啦啦",
            min_overlap_ms=200,
        )
        self.assertEqual(len(result), 2)
        self.assertIn("♪啦啦啦♪", [item["text"] for item in result])

    def test_cleans_whitespace_in_lyrics(self):
        result = singing.enrich_segments(
            "audio.wav",
            self.segments,
            self.events,
            recognizer=lambda audio, start, end: "  你 好\n世界 ",
            min_overlap_ms=200,
        )
        self.assertEqual(result[0]["text"], "♪你 好 世界♪")


class CleanLyricsTests(unittest.TestCase):
    def test_collapses_whitespace(self):
        self.assertEqual(singing._clean_lyrics("a  b\n c"), "a b c")
        self.assertEqual(singing._clean_lyrics("   "), "")


if __name__ == "__main__":
    unittest.main()
