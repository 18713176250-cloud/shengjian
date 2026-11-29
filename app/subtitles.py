from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

TIMESTAMP_PATTERN = re.compile(
    r"^(?:(\d+):)?(\d{1,2}):(\d{1,2})(?:[,.](\d{1,3}))?$"
)


def format_srt_timestamp(milliseconds: int) -> str:
    total = max(0, int(milliseconds))
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def parse_timestamp(value: str) -> int:
    text = str(value).strip()
    if not text:
        raise ValueError("时间不能为空。")
    if text.isdigit():
        return int(text)
    normalized = text.replace("，", ",")
    match = TIMESTAMP_PATTERN.match(normalized)
    if not match:
        raise ValueError("时间格式应为 00:00:01,200。")
    hours = int(match.group(1) or 0)
    minutes = int(match.group(2))
    seconds = int(match.group(3))
    millis = int((match.group(4) or "0").ljust(3, "0"))
    if minutes > 59 or seconds > 59:
        raise ValueError("时间的分钟或秒超出范围。")
    return ((hours * 60 + minutes) * 60 + seconds) * 1_000 + millis


def format_display_timestamp(milliseconds: int) -> str:
    total = max(0, int(milliseconds))
    minutes, remainder = divmod(total, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    if minutes >= 60:
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{millis:03d}"
    return f"{minutes:02d}:{seconds:02d}.{millis:03d}"


def _srt_blocks(items: Sequence[dict[str, Any]]) -> str:
    blocks = []
    for index, item in enumerate(items, start=1):
        blocks.append(
            f"{index}\n"
            f"{format_srt_timestamp(int(item['start_ms']))} --> "
            f"{format_srt_timestamp(int(item['end_ms']))}\n"
            f"{item['text']}"
        )
    return "\n\n".join(blocks) + ("\n" if blocks else "")


def build_dialogue_srt(subtitles: Iterable[dict[str, Any]]) -> str:
    ordered = sorted(
        subtitles,
        key=lambda item: (int(item["start_ms"]), int(item["end_ms"])),
    )
    return _srt_blocks(
        [
            {
                "start_ms": int(item["start_ms"]),
                "end_ms": int(item["end_ms"]),
                "text": str(item["text"]).strip(),
            }
            for item in ordered
            if str(item.get("text", "")).strip()
        ]
    )


def build_sound_srt(events: Iterable[dict[str, Any]]) -> str:
    ordered = sorted(
        events, key=lambda item: (int(item["start_ms"]), int(item["end_ms"]))
    )
    return _srt_blocks(
        [
            {
                "start_ms": int(item["start_ms"]),
                "end_ms": int(item["end_ms"]),
                "text": f"［{str(item['label']).strip()}］",
            }
            for item in ordered
            if str(item.get("label", "")).strip()
        ]
    )


def build_merged_srt(
    subtitles: Iterable[dict[str, Any]], events: Iterable[dict[str, Any]]
) -> str:
    dialogue = [
        {
            "start_ms": int(item["start_ms"]),
            "end_ms": int(item["end_ms"]),
            "text": str(item["text"]).strip(),
        }
        for item in subtitles
        if str(item.get("text", "")).strip()
    ]
    sounds = [
        {
            "start_ms": int(item["start_ms"]),
            "end_ms": int(item["end_ms"]),
            "text": f"［{str(item['label']).strip()}］",
        }
        for item in events
        if str(item.get("label", "")).strip()
    ]
    entries = dialogue + sounds
    if not entries:
        return ""

    boundaries = sorted(
        {
            boundary
            for entry in entries
            for boundary in (entry["start_ms"], entry["end_ms"])
        }
    )
    merged: list[dict[str, Any]] = []
    for start, end in zip(boundaries, boundaries[1:]):
        if end <= start:
            continue
        pieces: list[str] = []
        for entry in dialogue:
            if entry["start_ms"] <= start < entry["end_ms"] and entry["text"] not in pieces:
                pieces.append(entry["text"])
        for entry in sounds:
            if entry["start_ms"] <= start < entry["end_ms"] and entry["text"] not in pieces:
                pieces.append(entry["text"])
        if not pieces:
            continue
        text = " ".join(pieces)
        if merged and merged[-1]["end_ms"] == start and merged[-1]["text"] == text:
            merged[-1]["end_ms"] = end
        else:
            merged.append({"start_ms": start, "end_ms": end, "text": text})
    return _srt_blocks(merged)