import re
from typing import Any

from app import config

DEFAULT_CORRECTIONS: dict[str, str] = {
    "因该": "应该",
    "以经": "已经",
    "在见": "再见",
    "做在": "坐在",
    "做为": "作为",
    "按装": "安装",
    "布署": "部署",
    "即然": "既然",
    "竟争": "竞争",
    "松驰": "松弛",
    "严竣": "严峻",
    "痉孪": "痉挛",
    "那末": "那么",
    "的的": "的",
    "了了": "了",
    "是是": "是",
    "嗯嗯": "嗯",
    "呃呃": "呃",
}

_PUNCTUATION = r"，。！？；：、,.!?;:"
_SPACE_BEFORE_PUNCTUATION = re.compile(rf"\s*([{_PUNCTUATION}])\s*")
_REPEATED_PUNCTUATION = re.compile(rf"([{_PUNCTUATION}])\1+")
_MULTIPLE_SPACES = re.compile(r"[ \t\u3000]+")
_CJK_SPACE = re.compile(r"(?<=[\u4e00-\u9fff])[ \t\u3000]+(?=[\u4e00-\u9fff])")
_INVISIBLE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def normalize_text(text: str) -> str:
    cleaned = _INVISIBLE.sub("", text)
    cleaned = _MULTIPLE_SPACES.sub(" ", cleaned)
    cleaned = _CJK_SPACE.sub("", cleaned)
    cleaned = _SPACE_BEFORE_PUNCTUATION.sub(r"\1", cleaned)
    cleaned = _REPEATED_PUNCTUATION.sub(r"\1", cleaned)
    cleaned = cleaned.strip()
    return cleaned.strip(" ，、")


def apply_corrections(
    text: str, corrections: dict[str, str] | None = None
) -> str:
    mapping = dict(DEFAULT_CORRECTIONS)
    mapping.update(config.TRANSCRIPT_CORRECTIONS)
    if corrections:
        mapping.update(corrections)
    for wrong, right in sorted(
        mapping.items(), key=lambda item: len(item[0]), reverse=True
    ):
        if wrong:
            text = text.replace(wrong, right)
    return text


def refine_text(
    text: str, corrections: dict[str, str] | None = None
) -> str:
    return normalize_text(apply_corrections(text, corrections))


def _merge_intervals(intervals: list[tuple[int, int]]) -> list[tuple[int, int]]:
    if not intervals:
        return []
    intervals.sort()
    merged = [intervals[0]]
    for start, end in intervals[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def singing_coverage(
    start_ms: int, end_ms: int, events: list[dict[str, Any]]
) -> float:
    duration = max(1, end_ms - start_ms)
    intervals = _merge_intervals(
        [
            (int(event["start_ms"]), int(event["end_ms"]))
            for event in events
            if event.get("kind") == "singing"
        ]
    )
    covered = 0
    for event_start, event_end in intervals:
        covered += max(0, min(end_ms, event_end) - max(start_ms, event_start))
    return min(1.0, covered / duration)


def normalize_singing_text(text: str) -> str:
    value = text.strip()
    if not value.startswith("♪") and not value.endswith("♪"):
        return text
    return wrap_singing_text(value)


def wrap_singing_text(text: str) -> str:
    value = text.strip()
    if value.startswith("♪"):
        value = value[1:].lstrip()
    if value.endswith("♪"):
        value = value[:-1].rstrip()
    return f"♪{value}♪"


def mark_singing_segments(
    segments: list[dict[str, Any]],
    events: list[dict[str, Any]],
    ratio: float | None = None,
) -> list[dict[str, Any]]:
    threshold = (
        config.TRANSCRIPT_SINGING_OVERLAP_RATIO if ratio is None else ratio
    )
    marked: list[dict[str, Any]] = []
    for segment in segments:
        item = dict(segment)
        if (
            singing_coverage(
                int(item["start_ms"]), int(item["end_ms"]), events
            )
            >= threshold
        ):
            item["text"] = wrap_singing_text(str(item["text"]))
        marked.append(item)
    return marked


def refine_segments(
    segments: list[dict[str, Any]],
    events: list[dict[str, Any]],
    corrections: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    refined: list[dict[str, Any]] = []
    for segment in segments:
        item = dict(segment)
        text = refine_text(str(item["text"]), corrections)
        if not text:
            text = str(item["text"]).strip()
        item["text"] = text
        refined.append(item)
    refined = mark_singing_segments(refined, events)
    refined.sort(key=lambda item: (int(item["start_ms"]), int(item["end_ms"])))
    return refined


EVENT_CUE_KINDS = {"sound", "music"}

_CLAUSE_BREAK = re.compile(r"[，。！？；：、,!?;:]")


def split_text_clauses(text: str) -> list[str]:
    parts = [part.strip() for part in _CLAUSE_BREAK.split(text)]
    return [part for part in parts if part]


def event_display_text(event: dict[str, Any]) -> str:
    text = str(event.get("text") or "").strip()
    if text:
        return text
    if event.get("kind") == "music":
        return f"[♪{event['label']}♪]"
    return f"（{event['label']}）"


def build_subtitle_items(
    segments: list[dict[str, Any]], events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for segment in segments:
        items.append(
            {
                "id": segment["id"],
                "type": "speech",
                "kind": "speech",
                "start_ms": int(segment["start_ms"]),
                "end_ms": int(segment["end_ms"]),
                "text": normalize_singing_text(str(segment["text"])),
            }
        )
    for event in events:
        if event.get("kind") not in EVENT_CUE_KINDS:
            continue
        items.append(
            {
                "id": event["id"],
                "type": "event",
                "kind": event["kind"],
                "label": event["label"],
                "start_ms": int(event["start_ms"]),
                "end_ms": int(event["end_ms"]),
                "text": event_display_text(event),
                "score": event.get("score"),
            }
        )
    items.sort(
        key=lambda item: (
            item["start_ms"],
            0 if item["type"] == "speech" else 1,
            item["end_ms"],
        )
    )
    return items


def _overlap_ms(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def build_export_cues(
    segments: list[dict[str, Any]], events: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    cues: list[dict[str, Any]] = []
    for segment in segments:
        raw = str(segment["text"]).strip()
        if not raw:
            continue
        start_ms = int(segment["start_ms"])
        end_ms = int(segment["end_ms"])
        normalized = normalize_singing_text(raw)
        if normalized.startswith("♪") or normalized.endswith("♪"):
            clauses = [normalized]
        else:
            clauses = split_text_clauses(normalized)
        if not clauses:
            clauses = [normalized]
        if len(clauses) == 1:
            cues.append(
                {
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "speech_text": clauses[0],
                    "event_text": None,
                    "text": clauses[0],
                }
            )
            continue
        total = sum(len(clause) for clause in clauses) or 1
        cursor = start_ms
        duration = max(1, end_ms - start_ms)
        for index, clause in enumerate(clauses):
            if index == len(clauses) - 1:
                clause_end = end_ms
            else:
                clause_end = min(
                    end_ms, cursor + int(duration * len(clause) / total)
                )
            cues.append(
                {
                    "start_ms": cursor,
                    "end_ms": clause_end,
                    "speech_text": clause,
                    "event_text": None,
                    "text": clause,
                }
            )
            cursor = clause_end
    for event in events:
        if event.get("kind") not in EVENT_CUE_KINDS:
            continue
        text = event_display_text(event)
        start_ms = int(event["start_ms"])
        end_ms = int(event["end_ms"])
        best: dict[str, Any] | None = None
        best_overlap = 0
        for cue in cues:
            overlap = _overlap_ms(start_ms, end_ms, cue["start_ms"], cue["end_ms"])
            if overlap > best_overlap:
                best_overlap = overlap
                best = cue
        if best is not None and best_overlap >= 200:
            existing = best.get("event_text")
            best["event_text"] = f"{existing} {text}".strip() if existing else text
            if text not in best["text"]:
                best["text"] = f"{best['text']} {text}".strip()
        else:
            cues.append(
                {
                    "start_ms": start_ms,
                    "end_ms": end_ms,
                    "speech_text": None,
                    "event_text": text,
                    "text": text,
                }
            )
    cues.sort(key=lambda cue: (cue["start_ms"], cue["end_ms"]))
    return [cue for cue in cues if cue["end_ms"] > cue["start_ms"] and cue["text"]]


def format_srt_timestamp(milliseconds: int) -> str:
    hours, remainder = divmod(max(0, int(milliseconds)), 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


def cues_to_srt(cues: list[dict[str, Any]]) -> str:
    blocks = []
    for index, cue in enumerate(cues, start=1):
        blocks.append(
            f"{index}\n{format_srt_timestamp(cue['start_ms'])} --> "
            f"{format_srt_timestamp(cue['end_ms'])}\n{cue['text']}\n"
        )
    return "\n".join(blocks)


ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Speech,Microsoft YaHei,28,&H00FFFFFF,&H00FFFFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,3,2,0,2,40,40,48,1
Style: Event,Microsoft YaHei,22,&H00D8D8D8,&H00D8D8D8,&H00000000,&H80000000,0,0,0,0,100,100,0,0,3,2,0,2,40,40,48,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def format_ass_timestamp(milliseconds: int) -> str:
    centiseconds = int(round(max(0, int(milliseconds)) / 10))
    hours, remainder = divmod(centiseconds, 360_000)
    minutes, remainder = divmod(remainder, 6_000)
    seconds, centis = divmod(remainder, 100)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{centis:02d}"


def cues_to_ass(cues: list[dict[str, Any]]) -> str:
    lines = [ASS_HEADER]
    for cue in cues:
        start = format_ass_timestamp(cue["start_ms"])
        end = format_ass_timestamp(cue["end_ms"])
        speech = cue.get("speech_text")
        event = cue.get("event_text")
        if event and speech:
            text = f"{{\\rEvent}}{event}{{\\rSpeech}}\\N{speech}"
        elif event:
            text = f"{{\\rEvent}}{event}"
        else:
            text = speech or str(cue.get("text") or "")
        lines.append(f"Dialogue: 0,{start},{end},Speech,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"