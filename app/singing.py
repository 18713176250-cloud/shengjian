import importlib.util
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
        "-ac",
        "1",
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


def _transcribe_vocals(vocals_path: Path) -> str:
    model = _load_whisper()
    segments, _ = model.transcribe(
        str(vocals_path),
        language=config.SINGING_WHISPER_LANGUAGE,
        vad_filter=True,
        condition_on_previous_text=False,
    )
    return _clean_lyrics("".join(segment.text for segment in segments))


def recognize_lyrics(audio_path: Path, start_ms: int, end_ms: int) -> str:
    """截取唱歌片段 → 去伴奏 → 识别歌词文本（可能为空）。"""
    with tempfile.TemporaryDirectory(prefix="singing-") as tmp:
        tmp_dir = Path(tmp)
        clip_path = tmp_dir / "clip.wav"
        _clip_audio(Path(audio_path), start_ms, end_ms, clip_path)
        vocals_path = _separate_vocals(clip_path, tmp_dir)
        return _transcribe_vocals(vocals_path)


def enrich_segments(
    audio_path: Path | None,
    segments: list[dict[str, Any]],
    events: list[dict[str, Any]],
    *,
    recognizer: Recognizer | None = None,
    min_overlap_ms: int | None = None,
) -> list[dict[str, Any]]:
    """把唱歌段的字幕替换为去伴奏后重新识别的歌词，失败则降级为占位。"""
    singing_events = [event for event in events if event.get("kind") == "singing"]
    if not singing_events or not config.SINGING_LYRICS_ENABLED:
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
        lyrics = _clean_lyrics(lyrics or "")
        text = transcript.wrap_singing_text(lyrics) if lyrics else config.SINGING_FALLBACK_TEXT
        if best_index >= 0 and best_overlap >= minimum:
            result[best_index]["text"] = text
            handled.add(best_index)
        else:
            result.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
    result.sort(key=lambda item: (int(item["start_ms"]), int(item["end_ms"])))
    return result
