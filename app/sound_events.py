from __future__ import annotations

import math
from typing import Any, Iterable, Sequence

YAMNET_FRAME_STEP_MS = 480
YAMNET_FRAME_WINDOW_MS = 960

LABEL_MAP: dict[str, str] = {
    "Applause": "掌声",
    "Clapping": "掌声",
    "Laughter": "笑声",
    "Knock": "敲门声",
    "Alarm": "警报声",
    "Alarm clock": "警报声",
    "Siren": "警报声",
    "Music": "音乐",
    "Background music": "音乐",
    "Soundtrack music": "音乐",
    "Electronic music": "音乐",
    "Classical music": "音乐",
    "Pop music": "音乐",
    "Rock music": "音乐",
    "Hip hop music": "音乐",
}

DEFAULT_THRESHOLDS: dict[str, float] = {
    "掌声": 0.35,
    "笑声": 0.35,
    "敲门声": 0.30,
    "警报声": 0.35,
    "音乐": 0.30,
}

DEFAULT_MIN_DURATIONS_MS: dict[str, int] = {
    "掌声": 300,
    "笑声": 300,
    "敲门声": 150,
    "警报声": 500,
    "音乐": 1_000,
}


def pick_target_classes(class_names: Sequence[str]) -> dict[str, list[int]]:
    targets: dict[str, list[int]] = {}
    for index, name in enumerate(class_names):
        chinese = LABEL_MAP.get(str(name).strip())
        if chinese:
            targets.setdefault(chinese, []).append(index)
    return targets


def _resolve(value: float | None, default: float) -> float:
    return float(value) if value is not None else default


def build_events(
    scores: Iterable[Sequence[float]],
    class_names: Sequence[str],
    total_ms: int,
    thresholds: dict[str, float] | None = None,
    min_durations_ms: dict[str, int] | None = None,
    merge_gap_ms: int = 500,
    frame_step_ms: int = YAMNET_FRAME_STEP_MS,
    frame_window_ms: int = YAMNET_FRAME_WINDOW_MS,
) -> list[dict[str, Any]]:
    """把 YAMNet 逐窗口分数换算成视频时间轴上的声音事件片段。"""
    threshold_overrides = thresholds or {}
    duration_overrides = min_durations_ms or {}
    targets = pick_target_classes(class_names)
    if not targets or total_ms <= 0:
        return []

    rows = [list(row) for row in scores]
    abilities = len(rows)
    if abilities == 0:
        return []

    gap_frames = max(1, math.ceil(merge_gap_ms / frame_step_ms))
    events: list[dict[str, Any]] = []

    for chinese, indexes in targets.items():
        gate = _resolve(
            threshold_overrides.get(chinese), DEFAULT_THRESHOLDS.get(chinese, 0.35)
        )
        min_duration = int(
            _resolve(
                duration_overrides.get(chinese),
                DEFAULT_MIN_DURATIONS_MS.get(chinese, 300),
            )
        )
        per_frame = [
            max(float(row[index]) for index in indexes if index < len(row))
            for row in rows
        ]
        segments: list[dict[str, Any]] = []
        for frame, value in enumerate(per_frame):
            if value < gate:
                continue
            if segments and frame - segments[-1]["last_frame"] <= gap_frames:
                segment = segments[-1]
                segment["last_frame"] = frame
                segment["score"] = max(segment["score"], value)
            else:
                segments.append({"first_frame": frame, "last_frame": frame, "score": value})

        for segment in segments:
            start_ms = segment["first_frame"] * frame_step_ms
            end_ms = min(
                total_ms,
                segment["last_frame"] * frame_step_ms + frame_window_ms,
            )
            if end_ms - start_ms < min_duration:
                continue
            events.append(
                {
                    "start_ms": int(start_ms),
                    "end_ms": int(max(end_ms, start_ms + frame_step_ms)),
                    "label": chinese,
                    "score": round(float(segment["score"]), 4),
                    "source": "yamnet",
                }
            )

    events.sort(key=lambda item: (item["start_ms"], item["end_ms"], item["label"]))
    return events