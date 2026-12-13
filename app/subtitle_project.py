from __future__ import annotations

import math

from typing import Any

from app.transcript import (
    DISPLAY_MAX_CHARS,
    build_subtitle_items,
    normalize_singing_text,
    split_cue_text,
    wrap_two_lines,
)

PROJECT_VERSION = 2
# 字号基准：字号以 480 高画布为基准，实际字号按画布高度等比放大，保证不同分辨率视觉一致。
FONT_BASE_HEIGHT = 480
# 声音事件在画面上停留的时长；长事件在开始和结束各提示一次。
EVENT_DISPLAY_MS = 4000
EVENT_LONG_MS = 8000

THEMES: dict[str, dict[str, Any]] = {
    "cinema": {
        "label": "高对比影院",
        "default_style": {
            "font_family": "Microsoft YaHei",
            "font_size": 26,
            "color": "#FFFFFF",
            "outline_color": "#000000",
            "outline_width": 2.0,
            "background_color": "#000000",
            "background_opacity": 0.0,
            "bold": 1,
            "align": "center",
            "x": 0.5,
            "y": 0.87,
            "max_width": 0.8,
        },
        "kind_styles": {
            "speech": {},
            "sound": {"color": "#9BE7FF", "font_size": 38},
            "music": {"color": "#FFD166", "font_size": 38},
            "singing": {"color": "#D3B4FF"},
        },
    },
    "night": {
        "label": "夜间低亮度",
        "default_style": {
            "font_family": "Microsoft YaHei",
            "font_size": 40,
            "color": "#DCE6F5",
            "outline_color": "#000000",
            "outline_width": 2.0,
            "background_color": "#000000",
            "background_opacity": 0.72,
            "bold": 1,
            "align": "center",
            "x": 0.5,
            "y": 0.88,
            "max_width": 0.8,
        },
        "kind_styles": {
            "sound": {"color": "#A9D6E5"},
            "music": {"color": "#E9C46A"},
            "singing": {"color": "#CDB4DB"},
        },
    },
    "colorblind": {
        "label": "色盲友好",
        "default_style": {
            "font_family": "Microsoft YaHei",
            "font_size": 26,
            "color": "#FFFFFF",
            "outline_color": "#1A1A1A",
            "outline_width": 2.0,
            "background_color": "#1A1A1A",
            "background_opacity": 0.65,
            "bold": 1,
            "align": "center",
            "x": 0.5,
            "y": 0.87,
            "max_width": 0.8,
        },
        "kind_styles": {
            "sound": {"color": "#56B4E9"},
            "music": {"color": "#F0E442"},
            "singing": {"color": "#CC79A7"},
        },
    },
    "large": {
        "label": "大字幕",
        "default_style": {
            "font_family": "Microsoft YaHei",
            "font_size": 64,
            "color": "#FFFFFF",
            "outline_color": "#000000",
            "outline_width": 3.0,
            "background_color": "#000000",
            "background_opacity": 0.6,
            "bold": 1,
            "align": "center",
            "x": 0.5,
            "y": 0.84,
            "max_width": 0.8,
        },
        "kind_styles": {
            "sound": {"color": "#B8EEFF", "font_size": 54},
            "music": {"color": "#FFE08A", "font_size": 54},
            "singing": {"color": "#E6D0FF", "font_size": 64},
        },
    },
    "kids": {
        "label": "儿童版",
        "default_style": {
            "font_family": "Microsoft YaHei",
            "font_size": 56,
            "color": "#243044",
            "outline_color": "#FFFFFF",
            "outline_width": 1.0,
            "background_color": "#FFF3B0",
            "background_opacity": 0.92,
            "bold": 1,
            "align": "center",
            "x": 0.5,
            "y": 0.85,
            "max_width": 0.8,
        },
        "kind_styles": {
            "sound": {"color": "#1D6FA5"},
            "music": {"color": "#9A6700"},
            "singing": {"color": "#7A3FB0"},
        },
    },
}
DEFAULT_THEME = "cinema"


def get_theme(name: str) -> dict[str, Any]:
    return THEMES.get(name) or THEMES[DEFAULT_THEME]


def _lexicon_map(lexicon: list[dict[str, Any]] | None) -> dict[str, str]:
    return {
        str(item["label"]): str(item["replacement"])
        for item in (lexicon or [])
        if item.get("label") and item.get("replacement")
    }


def _event_text(event: dict[str, Any], lexicon: dict[str, str]) -> str:
    label = str(event["label"])
    name = lexicon.get(label, label)
    if event.get("kind") == "music":
        return f"[♪{name}♪]"
    return f"（{name}）"


def split_timed_text(
    text: str, start_ms: int, end_ms: int, max_chars: int = DISPLAY_MAX_CHARS
) -> list[tuple[str, int, int]]:
    """把一段文本按每屏 8–12 字拆开，并按字数比例分配原来的时间范围。"""
    pieces = split_cue_text(text, max_chars=max_chars)
    if len(pieces) <= 1:
        return [(pieces[0] if pieces else text, int(start_ms), int(end_ms))]
    start_ms = max(0, int(start_ms))
    end_ms = max(start_ms + 1, int(end_ms))
    duration = end_ms - start_ms
    total = sum(len(piece) for piece in pieces) or 1
    cursor = start_ms
    timed: list[tuple[str, int, int]] = []
    for index, piece in enumerate(pieces):
        if index == len(pieces) - 1:
            piece_end = end_ms
        else:
            piece_end = cursor + max(1, int(duration * len(piece) / total))
            piece_end = min(end_ms, max(cursor + 1, piece_end))
        timed.append((piece, cursor, piece_end))
        cursor = piece_end
    return timed


def speech_starts(cues: list[dict[str, Any]]) -> list[int]:
    return sorted(
        int(cue.get("start_ms", 0))
        for cue in cues
        if cue.get("type") == "speech" and cue.get("visible", True)
    )


def _energy_at(points: list[dict[str, Any]], ms: int) -> float:
    """从情绪能量曲线按时间取 0~1 的能量值（线性插值）。"""
    if not points:
        return 0.5
    prev = points[0]
    for point in points:
        if int(point.get("t_ms", 0)) <= ms:
            prev = point
            continue
        t0 = int(prev.get("t_ms", 0))
        t1 = int(point.get("t_ms", 0))
        v0 = float(prev.get("value", 0.0))
        v1 = float(point.get("value", 0.0))
        if t1 > t0:
            ratio = (ms - t0) / (t1 - t0)
            value = v0 + (v1 - v0) * ratio
            return max(0.0, min(1.0, value))
        return max(0.0, min(1.0, v0))
    return max(0.0, min(1.0, float(prev.get("value", 0.0))))


def cue_display_windows(
    cue: dict[str, Any], starts: list[int] | None = None
) -> list[tuple[int, int]]:
    """计算一条 cue 实际出现在画面上的时间窗口。

    对白、唱歌、声音事件都按其原始时间范围完整显示：背景音乐等长时间事件
    会从出现到结束全程提示，短音效只在其发生的区间出现；二者可与对白同时显示。
    """
    start = int(cue.get("start_ms", 0))
    end = int(cue.get("end_ms", 0))
    if end <= start:
        return []
    return [(start, end)]


def upgrade_subtitle_project(data: dict[str, Any]) -> dict[str, Any]:
    """把 v1 字幕工程升级为按屏拆分的 v2；保留用户已有的样式。"""
    try:
        version = int(data.get("version") or 1)
    except (TypeError, ValueError):
        version = 1
    if version >= PROJECT_VERSION:
        return data

    c = [dict(cue) for cue in (data.get("cues") or [])]
    upgraded: list[dict[str, Any]] = []
    for cue in c:
        kind = str(cue.get("kind", "speech"))
        if cue.get("type") == "event" or kind not in {"speech", "singing"}:
            upgraded.append(cue)
            continue
        timed = split_timed_text(
            str(cue.get("text") or ""),
            int(cue.get("start_ms", 0)),
            int(cue.get("end_ms", 0)),
        )
        if len(timed) <= 1:
            upgraded.append(cue)
            continue
        base_id = str(cue.get("id") or f"cue-{cue.get('source_id', 'x')}")
        for index, (piece, start, end) in enumerate(timed):
            item = dict(cue)
            item["id"] = f"{base_id}-{index + 1}"
            item["text"] = piece
            item["start_ms"] = start
            item["end_ms"] = end
            item["kind"] = "singing" if piece.startswith("♪") else "speech"
            item["style"] = dict(cue.get("style") or {})
            upgraded.append(item)

    result = dict(data)
    result["version"] = PROJECT_VERSION
    result["cues"] = upgraded
    return result


def build_subtitle_project(
    project: dict[str, Any],
    segments: list[dict[str, Any]],
    events: list[dict[str, Any]],
    lexicon: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    theme = get_theme(DEFAULT_THEME)
    lexicon_map = _lexicon_map(lexicon)
    cues: list[dict[str, Any]] = []
    for segment in segments:
        text = normalize_singing_text(str(segment["text"]))
        timed = split_timed_text(
            text, int(segment["start_ms"]), int(segment["end_ms"])
        )
        for index, (piece, start_ms, end_ms) in enumerate(timed):
            kind = "singing" if piece.startswith("♪") else "speech"
            cue_id = (
                f"seg-{segment['id']}"
                if len(timed) == 1
                else f"seg-{segment['id']}-{index + 1}"
            )
            cues.append(
                {
                    "id": cue_id,
                    "source_id": segment["id"],
                    "type": "speech",
                    "kind": kind,
                    "text": piece,
                    "start_ms": int(start_ms),
                    "end_ms": int(end_ms),
                    "visible": True,
                    "style": {},
                }
            )
    for event in events:
        if event.get("kind") not in {"sound", "music"}:
            continue
        cues.append(
            {
                "id": f"evt-{event['id']}",
                "source_id": event["id"],
                "type": "event",
                "kind": event["kind"],
                "label": event["label"],
                "text": _event_text(event, lexicon_map),
                "start_ms": int(event["start_ms"]),
                "end_ms": int(event["end_ms"]),
                "visible": True,
                "style": {},
            }
        )
    cues.sort(key=lambda cue: (cue["start_ms"], cue["end_ms"]))
    return {
        "version": PROJECT_VERSION,
        "theme": DEFAULT_THEME,
        "canvas": {
            "width": int(project.get("width") or 1920),
            "height": int(project.get("height") or 1080),
            "fps": float(project.get("fps") or 30),
        },
        "default_style": dict(theme["default_style"]),
        "kind_styles": {key: {k: v for k, v in value.items() if k != "color"} for key, value in theme["kind_styles"].items()},
        "emotion": {
            "visible": True,
            "color": "#2F80ED",
            "height": 60,
            "position": "bottom",
        },
        "cues": cues,
    }


def merge_cue_style(data: dict[str, Any], cue: dict[str, Any]) -> dict[str, Any]:
    style = dict(data.get("default_style") or {})
    style.update((data.get("kind_styles") or {}).get(cue.get("kind", "speech"), {}))
    style.update(cue.get("style") or {})
    return style


def _hex_to_rgb(value: str) -> tuple[int, int, int]:
    text = str(value or "#FFFFFF").lstrip("#")
    if len(text) == 3:
        text = "".join(char * 2 for char in text)
    try:
        return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
    except (ValueError, IndexError):
        return 255, 255, 255


def _ass_color(value: str, opacity: float = 1.0) -> str:
    red, green, blue = _hex_to_rgb(value)
    alpha = int(round((1 - max(0.0, min(1.0, opacity))) * 255))
    return f"&H{alpha:02X}{blue:02X}{green:02X}{red:02X}"


def _ass_time(milliseconds: int) -> str:
    total = max(0, int(milliseconds))
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours}:{minutes:02d}:{seconds:02d}.{millis // 10:02d}"


def _escape_ass_text(text: str) -> str:
    return str(text).replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def generate_ass(
    data: dict[str, Any],
    width: int | None = None,
    height: int | None = None,
    font_scale: float = 1.0,
    include_kinds: set[str] | None = None,
) -> str:
    canvas = data.get("canvas") or {}
    source_height = float(canvas.get("height") or height or 1080)
    canvas_width = int(width or canvas.get("width") or 1920)
    canvas_height = int(height or canvas.get("height") or 1080)

    cues = [
        cue
        for cue in (data.get("cues") or [])
        if cue.get("visible", True)
        and (include_kinds is None or str(cue.get("kind", "speech")) in include_kinds)
    ]
    starts = speech_starts(cues)
    style_lines: list[str] = []
    dialogue_lines: list[str] = []
    style_index = 0
    for cue in cues:
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        windows = cue_display_windows(cue, starts)
        if not windows:
            continue
        is_event = cue.get("type") == "event"
        display_text = text if is_event else wrap_two_lines(text)
        for start, end in windows:
            if end <= start:
                continue
            style = merge_cue_style(data, cue)
            font_family = str(style.get("font_family", "Microsoft YaHei"))
            font_family = (
                font_family.replace(",", " ").replace("\n", " ").strip()
                or "Microsoft YaHei"
            )
            size = (
                float(style.get("font_size", 26))
                * canvas_height
                / FONT_BASE_HEIGHT
                * font_scale
            )
            if is_event:
                size *= 0.78
            size = max(1, int(round(size)))
            primary = _ass_color(str(style.get("color", "#FFFFFF")))
            outline_color = _ass_color(str(style.get("outline_color", "#000000")))
            background_opacity = float(style.get("background_opacity", 0))
            back_color = _ass_color(
                str(style.get("background_color", "#000000")), background_opacity
            )
            border_style = 3 if background_opacity > 0 else 1
            outline_width = max(0.0, float(style.get("outline_width", 2)))
            bold = -1 if int(style.get("bold", 1)) else 0
            align_name = str(style.get("align", "center"))
            alignment = 4 if align_name == "left" else 6 if align_name == "right" else 5
            x_ratio = max(0.0, min(1.0, float(style.get("x", 0.5))))
            y_ratio = max(0.0, min(1.0, float(style.get("y", 0.87))))
            if is_event:
                y_ratio = max(0.05, y_ratio - 0.085)
            x = x_ratio * canvas_width
            y = y_ratio * canvas_height

            if is_event and cue.get("kind") == "music":
                # 背景音乐：专业音符符号横向流动，并随音乐能量上下跳动、大小变化
                music_font = "Segoe UI Symbol"
                energy_points = data.get("emotion_points") or []
                style_name = f"Cue{style_index}"
                style_lines.append(
                    f"Style: {style_name},{music_font},{size},{_ass_color('#FFFFFF')},{_ass_color('#FFFFFF')},"
                    f"{outline_color},{back_color},{bold},0,0,0,100,100,0,0,"
                    f"{border_style},{outline_width},0,{alignment},10,10,10,1"
                )
                style_index += 1
                period_ms = 400
                life_ms = 3000
                notes = "♩♪♫♬"
                k = 0
                cursor = start
                while cursor < end and k < 2000:
                    seg_end = min(end, cursor + life_ms)
                    note = notes[k % len(notes)]
                    energy = _energy_at(energy_points, cursor)
                    wobble = 0.55 + 0.45 * math.sin(k * 1.7)
                    lift = energy * canvas_height * 0.06 * wobble
                    y_note = int(round(y - lift))
                    note_size = max(1, int(round(size * (0.85 + 0.5 * energy))))
                    dialogue_lines.append(
                        f"Dialogue: 0,{_ass_time(cursor)},{_ass_time(seg_end)},"
                        f"{style_name},,0,0,0,,"
                        f"{{\\an5\\fad(250,500)\\move({canvas_width + 40},{y_note},{-60},{y_note},0,{life_ms})"
                        f"\\fs{note_size}}}{note}"
                    )
                    cursor += period_ms
                    k += 1
                continue

            style_name = f"Cue{style_index}"
            style_lines.append(
                f"Style: {style_name},{font_family},{size},{primary},{primary},"
                f"{outline_color},{back_color},{bold},0,0,0,100,100,0,0,"
                f"{border_style},{outline_width},0,{alignment},10,10,10,1"
            )
            escaped = _escape_ass_text(display_text).replace("\n", "\\N")
            dialogue_lines.append(
                f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},{style_name},,0,0,0,,"
                f"{{\\an{alignment}\\pos({x:.0f},{y:.0f})}}{escaped}"
            )
            style_index += 1

    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {canvas_width}",
        f"PlayResY: {canvas_height}",
        "WrapStyle: 0",
        "ScaledBorderAndShadow: yes",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
    ]
    lines.extend(style_lines)
    lines.extend(
        [
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )
    lines.extend(dialogue_lines)
    return "\n".join(lines) + "\n"


def build_chapters(data: dict[str, Any], duration_ms: int) -> list[dict[str, Any]]:
    cues = [
        cue
        for cue in (data.get("cues") or [])
        if cue.get("visible", True) and int(cue.get("end_ms", 0)) > int(cue.get("start_ms", 0))
    ]
    cues.sort(key=lambda cue: (int(cue["start_ms"]), int(cue["end_ms"])))
    chapters: list[dict[str, Any]] = [{"start_ms": 0, "title": "开场", "kind": "start"}]
    seen_titles = {"开场"}
    first_speech = True
    first_music = True
    first_singing = True
    sound_labels: set[str] = set()

    def add(start_ms: int, title: str, kind: str) -> None:
        if start_ms < 0 or (duration_ms and start_ms >= duration_ms):
            return
        if title in seen_titles:
            return
        if chapters and start_ms - int(chapters[-1]["start_ms"]) < 2500:
            return
        chapters.append({"start_ms": start_ms, "title": title, "kind": kind})
        seen_titles.add(title)

    for cue in cues:
        start = int(cue["start_ms"])
        kind = str(cue.get("kind", "speech"))
        if kind == "speech" and first_speech:
            add(start, "对白开始", "speech")
            first_speech = False
        elif kind == "singing" and first_singing:
            add(start, "唱歌段", "singing")
            first_singing = False
            first_speech = False
        elif kind == "music" and first_music:
            add(start, "背景音乐", "music")
            first_music = False
        elif kind == "sound":
            label = str(cue.get("label") or cue.get("text") or "声音事件").strip("（）[]")
            if label not in sound_labels:
                sound_labels.add(label)
                title = "警报" if ("警报" in label or "警笛" in label) else label
                add(start, title, "sound")
        if len(chapters) >= 12:
            break

    chapters.sort(key=lambda item: int(item["start_ms"]))
    return chapters


def build_srt_from_cues(
    data: dict[str, Any], include_kinds: set[str] | None = None
) -> str:
    cues = [
        cue
        for cue in (data.get("cues") or [])
        if cue.get("visible", True)
        and (include_kinds is None or str(cue.get("kind")) in include_kinds)
    ]
    starts = speech_starts(cues)
    entries: list[dict[str, Any]] = []
    for cue in cues:
        text = str(cue.get("text") or "").strip()
        if not text:
            continue
        display = text if cue.get("type") == "event" else wrap_two_lines(text)
        for start, end in cue_display_windows(cue, starts):
            if end <= start:
                continue
            entries.append(
                {
                    "start_ms": start,
                    "end_ms": end,
                    "text": display,
                    "type": cue.get("type", "speech"),
                }
            )
    entries.sort(key=lambda entry: (entry["start_ms"], entry["end_ms"]))
    blocks: list[str] = []
    for index, entry in enumerate(entries, start=1):
        blocks.append(
            f"{index}\n{_srt_time(entry['start_ms'])} --> "
            f"{_srt_time(entry['end_ms'])}\n{entry['text']}\n"
        )
    return "\n".join(blocks)


def _srt_time(milliseconds: int) -> str:
    total = max(0, int(milliseconds))
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"

def project_cues_to_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for cue in data.get("cues") or []:
        item = {
            "id": cue.get("source_id") or cue.get("id"),
            "type": cue.get("type", "speech"),
            "kind": cue.get("kind", "speech"),
            "start_ms": int(cue.get("start_ms", 0)),
            "end_ms": int(cue.get("end_ms", 0)),
            "text": str(cue.get("text", "")),
        }
        if cue.get("label"):
            item["label"] = cue["label"]
        items.append(item)
    items.sort(key=lambda item: (item["start_ms"], item["end_ms"]))
    return items
