import difflib
import importlib.util
import json
import logging
import re
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from app import config, transcript

logger = logging.getLogger(__name__)

Recognizer = Callable[[Path, int, int], str]

_whitespace = re.compile(r"\s+")
_whisper_model: Any = None
_whisper_lock = threading.Lock()


class SingingTranscriptionError(Exception):
    def __init__(self, message: str, status_code: int = 500) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def dependencies_available() -> bool:
    """去伴奏与歌声识别所需依赖是否已安装（不触发实际导入）。"""
    return all(
        importlib.util.find_spec(name) is not None
        for name in ("demucs", "faster_whisper")
    )


def _overlap_ms(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def _clean_lyrics(text: str) -> str:
    return _whitespace.sub(" ", text or "").strip()


def _clip_audio(audio_path: Path, start_ms: int, end_ms: int, out_path: Path) -> None:
    start = max(0, start_ms) / 1000.0
    duration = max(0.05, (end_ms - start_ms) / 1000.0)
    command = [
        config.FFMPEG_PATH,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(audio_path),
        "-vn",
        "-ac",
        "2",
        "-ar",
        "44100",
        str(out_path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise SingingTranscriptionError(
            f"截取唱歌片段失败：{result.stderr.strip()[-300:]}"
        )


def _separate_vocals(clip_path: Path, work_dir: Path) -> Path:
    out_dir = work_dir / "demucs"
    command = [
        sys.executable,
        "-m",
        "demucs",
        "--two-stems=vocals",
        "-n",
        config.SINGING_DEMUCS_MODEL,
        "-o",
        str(out_dir),
        str(clip_path),
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=900)
    if result.returncode != 0:
        raise SingingTranscriptionError(
            f"人声分离失败：{result.stderr.strip()[-300:]}"
        )
    matches = sorted(out_dir.rglob("vocals.wav"))
    if not matches:
        raise SingingTranscriptionError("人声分离未生成 vocals.wav。")
    return matches[0]


def _load_whisper() -> Any:
    global _whisper_model
    if _whisper_model is not None:
        return _whisper_model
    with _whisper_lock:
        if _whisper_model is not None:
            return _whisper_model
        try:
            from faster_whisper import WhisperModel
        except Exception as error:  # pragma: no cover - 依赖缺失路径
            raise SingingTranscriptionError(
                f"未安装 faster-whisper，无法识别歌声：{error}", 503
            ) from error
        _whisper_model = WhisperModel(
            config.SINGING_WHISPER_MODEL, device="cpu", compute_type="int8"
        )
        logger.info("Whisper 模型已加载：%s", config.SINGING_WHISPER_MODEL)
        return _whisper_model


def _transcribe_vocals(vocals_path: Path) -> list[dict]:
    model = _load_whisper()
    segments, _ = model.transcribe(
        str(vocals_path),
        language=config.SINGING_WHISPER_LANGUAGE,
        initial_prompt="以下是中文普通话歌词，请输出简体中文。",
        beam_size=5,
        best_of=5,
        vad_filter=False,
        condition_on_previous_text=False,
    )
    result: list[dict] = []
    for segment in segments:
        text = _clean_lyrics(getattr(segment, "text", ""))
        if not text:
            continue
        result.append(
            {
                "start_ms": int(round(float(segment.start) * 1000)),
                "end_ms": int(round(float(segment.end) * 1000)),
                "text": text,
            }
        )
    return result


def recognize_lyrics(audio_path: Path, start_ms: int, end_ms: int) -> list[dict]:
    """截取唱歌片段 → 去伴奏 → 逐句识别歌词（返回带绝对时间戳的句子）。"""
    with tempfile.TemporaryDirectory(prefix="singing-") as tmp:
        tmp_dir = Path(tmp)
        clip_path = tmp_dir / "clip.wav"
        _clip_audio(Path(audio_path), start_ms, end_ms, clip_path)
        vocals_path = _separate_vocals(clip_path, tmp_dir)
        items = _transcribe_vocals(vocals_path)
    result: list[dict] = []
    for item in items:
        s = start_ms + int(item.get("start_ms", 0))
        e = start_ms + int(item.get("end_ms", 0))
        result.append(
            {"start_ms": s, "end_ms": max(s + 1, e), "text": str(item.get("text", ""))}
        )
    return result


def _safe_name(name: str) -> str:
    return re.sub(r'[\\/:*?"<>|]', "_", name)


def _load_lyrics_library(
    project_id: str | None, original_filename: str | None = None
) -> list[str]:
    """读取歌词库：先按项目 id，再按视频文件名匹配（同一视频重传也能命中）。"""
    candidates: list[Path] = []
    if project_id:
        candidates.append(config.LYRICS_DIR / f"{project_id}.txt")
    if original_filename:
        candidates.append(config.LYRICS_DIR / f"{_safe_name(original_filename)}.txt")
    for path in candidates:
        if not path.is_file():
            continue
        lines: list[str] = []
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = re.sub(r"[♪]", "", raw).strip()
            if line:
                lines.append(line)
        if lines:
            return lines
    return []


def _load_timed_lyrics(
    project_id: str | None, original_filename: str | None = None
) -> list[dict[str, Any]]:
    """读取带时间的歌词库（JSON: [{start_ms,end_ms,text}]），用于逐句对齐。"""
    candidates: list[Path] = []
    if project_id:
        candidates.append(config.LYRICS_DIR / f"{project_id}.timed.json")
    if original_filename:
        candidates.append(
            config.LYRICS_DIR / f"{_safe_name(original_filename)}.timed.json"
        )
    for path in candidates:
        if not path.is_file():
            continue
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        items: list[dict[str, Any]] = []
        for row in payload if isinstance(payload, list) else []:
            try:
                start = int(row["start_ms"])
                end = int(row["end_ms"])
                text = str(row["text"]).strip()
            except Exception:
                continue
            if text:
                items.append({"start_ms": start, "end_ms": max(start + 1, end), "text": text})
        if items:
            return sorted(items, key=lambda item: item["start_ms"])
    return []


def _apply_lyrics_library(
    segments: list[dict[str, Any]],
    singing_events: list[dict[str, Any]],
    lines: list[str],
) -> list[dict[str, Any]]:
    """有歌词库时：直接把唱歌段替换为标准歌词，并按区间均匀分配时间轴。"""
    events = sorted(singing_events, key=lambda item: int(item["start_ms"]))
    total = sum(max(1, int(e["end_ms"]) - int(e["start_ms"])) for e in events) or 1
    counts: list[int] = []
    remaining = len(lines)
    for index, event in enumerate(events):
        if remaining <= 0:
            counts.append(0)
            continue
        dur = max(1, int(event["end_ms"]) - int(event["start_ms"]))
        if index == len(events) - 1:
            count = remaining
        else:
            count = max(1, int(round(len(lines) * dur / total)))
            count = min(count, remaining)
        counts.append(count)
        remaining -= count
    generated: list[dict[str, Any]] = []
    position = 0
    for event, count in zip(events, counts):
        if count <= 0:
            continue
        start = int(event["start_ms"])
        end = int(event["end_ms"])
        dur = max(1, end - start)
        for k in range(count):
            part_start = start + int(dur * k / count)
            part_end = start + int(dur * (k + 1) / count)
            text = lines[position] if position < len(lines) else ""
            position += 1
            generated.append(
                {
                    "start_ms": part_start,
                    "end_ms": max(part_start + 1, part_end),
                    "text": transcript.wrap_singing_text(text),
                }
            )

    def inside_singing(segment: dict[str, Any]) -> bool:
        seg_start = int(segment["start_ms"])
        seg_end = int(segment["end_ms"])
        overlap = 0
        for event in events:
            overlap = max(
                overlap,
                _overlap_ms(
                    int(event["start_ms"]), int(event["end_ms"]), seg_start, seg_end
                ),
            )
        return overlap >= 0.5 * max(1, seg_end - seg_start)

    result = [dict(segment) for segment in segments if not inside_singing(segment)]
    result.extend(generated)
    result.sort(key=lambda item: (int(item["start_ms"]), int(item["end_ms"])))
    return result


def _norm_lyric(value: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", value.lower())


def _apply_library_to_text_segments(
    segments: list[dict[str, Any]], lines: list[str]
) -> list[dict[str, Any]]:
    """保留每段的 SIS 时间轴，用内容相似度把 SIS 原文对齐到正确歌词（按相似窗口，不按序号）。"""
    ordered = sorted(segments, key=lambda item: int(item["start_ms"]))
    result = [dict(segment) for segment in ordered]
    if not lines:
        return result
    position = 0
    for segment in result:
        seg_text = _norm_lyric(str(segment.get("text", "")))
        best_ratio = 0.0
        best_span = (-1, -1)
        for start in range(position, len(lines)):
            joined = ""
            for end in range(start, min(len(lines), start + 4)):
                joined += lines[end]
                ratio = difflib.SequenceMatcher(
                    None, seg_text, _norm_lyric(joined)
                ).ratio()
                if ratio > best_ratio:
                    best_ratio = ratio
                    best_span = (start, end + 1)
        if best_span[0] >= 0 and best_ratio >= 0.3:
            matched = " ".join(lines[best_span[0] : best_span[1]])
            segment["text"] = transcript.wrap_singing_text(matched)
            position = best_span[1]
    return result


def enrich_segments(
    audio_path: Path | None,
    segments: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    project_id: str | None = None,
    original_filename: str | None = None,
    recognizer: Recognizer | None = None,
    min_overlap_ms: int | None = None,
) -> list[dict[str, Any]]:
    """把唱歌段的字幕替换为去伴奏后重新识别的歌词，失败则降级为占位。"""
    if not config.SINGING_LYRICS_ENABLED:
        return segments
    timed = _load_timed_lyrics(project_id, original_filename)
    if timed:
        logger.info("使用带时间歌词库逐句对齐：%s 句", len(timed))
        return [
            {
                "id": f"timed-{index}",
                "start_ms": item["start_ms"],
                "end_ms": item["end_ms"],
                "text": transcript.wrap_singing_text(item["text"]),
            }
            for index, item in enumerate(timed)
        ]
    singing_events = [event for event in events if event.get("kind") == "singing"]
    library = _load_lyrics_library(project_id, original_filename)
    if library:
        logger.info("使用歌词库校正文本（保留SIS时间轴）：%s 句", len(library))
        return _apply_library_to_text_segments(segments, library)
    if not singing_events:
        return segments
    if not config.SINGING_WHISPER_ENABLED and recognizer is None:
        logger.info("未启用 Whisper 唱歌增强，保留 SIS 原字幕")
        return segments
    if recognizer is None:
        if not dependencies_available():
            logger.info("未安装 demucs/faster-whisper，跳过歌声歌词识别")
            return segments
        if audio_path is None or not Path(audio_path).is_file():
            return segments
        recognizer = recognize_lyrics

    minimum = config.SINGING_MIN_OVERLAP_MS if min_overlap_ms is None else min_overlap_ms
    result = [dict(segment) for segment in segments]
    handled: set[int] = set()
    for event in singing_events:
        start_ms = int(event["start_ms"])
        end_ms = int(event["end_ms"])
        best_index = -1
        best_overlap = 0
        for index, segment in enumerate(result):
            if index in handled:
                continue
            overlap = _overlap_ms(
                start_ms, end_ms, int(segment["start_ms"]), int(segment["end_ms"])
            )
            if overlap > best_overlap:
                best_overlap = overlap
                best_index = index
        try:
            lyrics = recognizer(audio_path, start_ms, end_ms)  # type: ignore[arg-type]
        except Exception:
            logger.warning("歌声歌词识别失败，改用占位：%s-%s", start_ms, end_ms, exc_info=True)
            lyrics = ""
        if isinstance(lyrics, list):
            items: list[dict[str, Any]] = []
            for item in lyrics:
                text = _clean_lyrics(str(item.get("text", "")))
                if not text:
                    continue
                s = int(item.get("start_ms", start_ms))
                e = int(item.get("end_ms", s + 1))
                items.append(
                    {
                        "start_ms": max(0, s),
                        "end_ms": max(s + 1, e),
                        "text": transcript.wrap_singing_text(text),
                    }
                )
            result = [
                seg
                for seg in result
                if _overlap_ms(start_ms, end_ms, int(seg["start_ms"]), int(seg["end_ms"]))
                < max(minimum, 1)
            ]
            handled.clear()
            if items:
                result.extend(items)
            else:
                result.append(
                    {"start_ms": start_ms, "end_ms": end_ms, "text": config.SINGING_FALLBACK_TEXT}
                )
            continue
        lyrics = _clean_lyrics(lyrics or "")
        text = transcript.wrap_singing_text(lyrics) if lyrics else config.SINGING_FALLBACK_TEXT
        if best_index >= 0 and best_overlap >= minimum:
            result[best_index]["text"] = text
            handled.add(best_index)
        else:
            result.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
    result.sort(key=lambda item: (int(item["start_ms"]), int(item["end_ms"])))
    return result
