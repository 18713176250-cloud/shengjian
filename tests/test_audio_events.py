import unittest

import numpy as np

from app.audio_events import EventDetectionError, aggregate_events, read_wav_mono_16k
from app.transcript import (
    build_export_cues,
    build_subtitle_items,
    cues_to_srt,
    event_display_text,
    mark_singing_segments,
    refine_segments,
    refine_text,
    singing_coverage,
)

CLASS_NAMES = [
    "Speech",
    "Child speech, kid speaking",
    "Singing",
    "Knock",
    "Meow",
    "Vehicle horn, car horn, honking",
    "Music",
]


def blank_scores(frames: int) -> np.ndarray:
    return np.zeros((frames, len(CLASS_NAMES)), dtype=float)


class AggregateEventsTests(unittest.TestCase):
    def test_detects_sound_singing_and_merges_frames(self):
        scores = blank_scores(6)
        scores[1, 3] = 0.9
        scores[2, 3] = 0.8
        scores[3, 2] = 0.7
        scores[4, 5] = 0.75
        scores[5, 4] = 0.65

        events = aggregate_events(
            scores, CLASS_NAMES, 4000, merge_gap_ms=300, min_event_ms=200
        )
        labels = [event["label"] for event in events]
        self.assertIn("敲门声", labels)
        self.assertIn("唱歌", labels)
        self.assertIn("汽车喇叭", labels)
        self.assertIn("猫叫", labels)

        knock = next(event for event in events if event["label"] == "敲门声")
        self.assertEqual(knock["start_ms"], 480)
        self.assertEqual(knock["end_ms"], 1920)
        self.assertEqual(knock["kind"], "sound")

    def test_short_events_are_filtered(self):
        scores = blank_scores(2)
        scores[0, 3] = 0.9
        events = aggregate_events(
            scores, CLASS_NAMES, 2000, merge_gap_ms=300, min_event_ms=1000
        )
        self.assertEqual(events, [])

    def test_threshold_override_by_chinese_label(self):
        scores = blank_scores(2)
        scores[0, 3] = 0.3
        events = aggregate_events(
            scores,
            CLASS_NAMES,
            2000,
            overrides={"敲门声": 0.25},
            merge_gap_ms=300,
            min_event_ms=200,
        )
        self.assertEqual([event["label"] for event in events], ["敲门声"])

    def test_speech_and_sound_are_distinguished(self):
        scores = blank_scores(2)
        scores[0, 0] = 0.9
        scores[1, 3] = 0.9
        events = aggregate_events(
            scores, CLASS_NAMES, 2000, merge_gap_ms=300, min_event_ms=200
        )
        kinds = {event["label"]: event["kind"] for event in events}
        self.assertEqual(kinds["说话"], "speech")
        self.assertEqual(kinds["敲门声"], "sound")

    def test_maps_user_reported_sounds_to_labels(self):
        names = [
            "Typing",
            "Camera",
            "Vibration",
            "Tick",
            "Frying (food)",
            "Breathing",
            "Moo",
            "Wind",
        ]
        scores = np.zeros((len(names), len(names)), dtype=float)
        for index in range(len(names)):
            scores[index, index] = 0.9
        events = aggregate_events(
            scores, names, 8000, merge_gap_ms=100, min_event_ms=100
        )
        labels = {event["label"] for event in events}
        for expected in [
            "键盘打字声",
            "拍照声",
            "震动声",
            "时钟滴答声",
            "炒菜声",
            "呼吸声",
            "牛叫声",
            "风声",
        ]:
            self.assertIn(expected, labels)

    def test_all_testable_sound_labels_can_be_detected(self):
        from app.audio_events import TESTABLE_SOUND_LABELS, _label_groups

        groups = {g["label_zh"]: g for g in _label_groups()}
        sound_labels = {l for l, g in groups.items() if g["kind"] == "sound"}
        self.assertEqual(set(TESTABLE_SOUND_LABELS), sound_labels)
        for label in TESTABLE_SOUND_LABELS:
            group = groups[label]
            names = ["Speech"] + list(group["sources"])
            scores = np.zeros((1, len(names)), dtype=float)
            scores[0, names.index(group["sources"][0])] = 0.9
            events = aggregate_events(
                scores, names, 2000, merge_gap_ms=50, min_event_ms=100
            )
            self.assertIn(
                label, [event["label"] for event in events], f"{label} 未识别"
            )

    def test_invalid_score_shape_is_rejected(self):
        with self.assertRaises(ValueError):
            aggregate_events(np.zeros((3, 2)), CLASS_NAMES, 1000)


class TranscriptRefineTests(unittest.TestCase):
    def test_corrects_common_typos_and_punctuation(self):
        self.assertEqual(refine_text("因该 这样，，"), "应该这样")
        self.assertEqual(refine_text("的的 内容！！"), "的内容！")

    def test_normalizes_full_width_spaces_and_repeated_words(self):
        self.assertEqual(refine_text("你好\u3000世界"), "你好世界")
        self.assertEqual(refine_text("嗯嗯 好的"), "嗯好的")

    def test_marks_singing_segment_and_keeps_others(self):
        events = [
            {"start_ms": 0, "end_ms": 2000, "label": "唱歌", "kind": "singing", "score": 0.8}
        ]
        segments = [
            {"start_ms": 0, "end_ms": 1500, "text": "啦啦啦"},
            {"start_ms": 2500, "end_ms": 3500, "text": "普通说话"},
        ]
        refined = refine_segments(segments, events)
        self.assertEqual(refined[0]["text"], "♪啦啦啦♪")
        self.assertEqual(refined[1]["text"], "普通说话")

    def test_no_mark_when_singing_coverage_is_low(self):
        events = [
            {"start_ms": 0, "end_ms": 1000, "label": "唱歌", "kind": "singing", "score": 0.8}
        ]
        self.assertLess(singing_coverage(800, 3000, events), 0.35)
        marked = mark_singing_segments(
            [{"start_ms": 800, "end_ms": 3000, "text": "只是说话"}], events
        )
        self.assertEqual(marked[0]["text"], "只是说话")

    def test_does_not_duplicate_music_note(self):
        events = [
            {"start_ms": 0, "end_ms": 2000, "label": "唱歌", "kind": "singing", "score": 0.8}
        ]
        marked = mark_singing_segments(
            [{"start_ms": 0, "end_ms": 2000, "text": "♪ 啦啦啦"}], events
        )
        self.assertEqual(marked[0]["text"], "♪啦啦啦♪")

    def test_custom_corrections_are_applied(self):
        self.assertEqual(
            refine_text("声见很好用", {"声见": "声见呀"}), "声见呀很好用"
        )


class WavReadingTests(unittest.TestCase):
    def test_rejects_missing_file(self):
        from pathlib import Path

        with self.assertRaises(EventDetectionError):
            read_wav_mono_16k(Path("does-not-exist.wav"))


class SubtitleItemTests(unittest.TestCase):
    def setUp(self):
        self.segments = [
            {"id": "s1", "start_ms": 0, "end_ms": 2000, "text": "你好"},
            {"id": "s2", "start_ms": 3000, "end_ms": 5000, "text": "再见"},
        ]
        self.events = [
            {"id": "e1", "start_ms": 1200, "end_ms": 1800, "label": "敲门声", "kind": "sound", "score": 0.8, "text": None},
            {"id": "e2", "start_ms": 6000, "end_ms": 7000, "label": "猫叫", "kind": "sound", "score": 0.9, "text": "（远处猫叫）"},
            {"id": "e3", "start_ms": 0, "end_ms": 1000, "label": "说话", "kind": "speech", "score": 0.9, "text": None},
            {"id": "e4", "start_ms": 0, "end_ms": 2000, "label": "唱歌", "kind": "singing", "score": 0.7, "text": None},
        ]

    def test_subtitle_items_include_speech_and_sound_events(self):
        items = build_subtitle_items(self.segments, self.events)
        types = [(item["type"], item["id"]) for item in items]
        self.assertIn(("speech", "s1"), types)
        self.assertIn(("event", "e1"), types)
        self.assertIn(("event", "e2"), types)
        self.assertNotIn(("event", "e3"), types)
        self.assertNotIn(("event", "e4"), types)
        cat = next(item for item in items if item["id"] == "e2")
        self.assertEqual(cat["text"], "（远处猫叫）")

    def test_event_display_text_defaults_to_label(self):
        self.assertEqual(event_display_text(self.events[0]), "（敲门声）")

    def test_music_event_uses_bracket_note(self):
        music = {"label": "背景音乐", "kind": "music", "text": None}
        self.assertEqual(event_display_text(music), "[♪背景音乐♪]")

    def test_export_cues_merge_overlapping_events_and_keep_standalone(self):
        cues = build_export_cues(self.segments, self.events)
        self.assertEqual(cues[0]["text"], "你好 （敲门声）")
        self.assertEqual(cues[1]["text"], "再见")
        self.assertEqual(cues[2]["text"], "（远处猫叫）")
        self.assertEqual(cues[2]["start_ms"], 6000)

    def test_cues_to_srt(self):
        content = cues_to_srt(build_export_cues(self.segments, self.events))
        self.assertIn("00:00:00,000 --> 00:00:02,000", content)
        self.assertIn("你好 （敲门声）", content)
        self.assertIn("00:00:06,000 --> 00:00:07,000", content)
        self.assertIn("（远处猫叫）", content)


if __name__ == "__main__":
    unittest.main()