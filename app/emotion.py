from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

import numpy as np

from app.audio_events import read_wav_mono_16k
from app.config import EMOTION_DIR

logger = logging.getLogger(__name__)


def analyze_emotion(wav_path: Path, window_ms: int = 500) -> dict[str, Any]:
    samples = read_wav_mono_16k(wav_path)
    if samples.size == 0:
        return {"window_ms": window_ms, "points": []}
    window = max(1, int(16000 * window_ms / 1000))
    rms_values: list[float] = []
    zcr_values: list[float] = []
    for start in range(0, samples.size, window):
        chunk = samples[start : start + window]
        if chunk.size < window // 2:
            continue
        rms = float(np.sqrt(np.mean(np.square(chunk))))
        zcr = float(np.mean(np.abs(np.diff(np.signbit(chunk).astype(np.int8)))))
        rms_values.append(rms)
        zcr_values.append(zcr)
    if not rms_values:
        return {"window_ms": window_ms, "points": []}

    rms_array = np.asarray(rms_values, dtype=float)
    zcr_array = np.asarray(zcr_values, dtype=float)
    rms_scale = float(np.percentile(rms_array, 95)) or 1.0
    zcr_scale = float(np.percentile(zcr_array, 95)) or 1.0
    intensity = 0.75 * np.clip(rms_array / rms_scale, 0, 1) + 0.25 * np.clip(
        zcr_array / zcr_scale, 0, 1
    )
    if intensity.size >= 3:
        kernel = np.ones(3) / 3
        intensity = np.convolve(intensity, kernel, mode="same")

    points = [
        {"t_ms": index * window_ms, "value": round(float(value), 3)}
        for index, value in enumerate(intensity)
    ]
    return {"window_ms": window_ms, "points": points}


def get_emotion(project_id: str, wav_path: Path) -> dict[str, Any]:
    cache_path = EMOTION_DIR / f"{project_id}.json"
    if cache_path.is_file() and wav_path.is_file():
        if cache_path.stat().st_mtime >= wav_path.stat().st_mtime:
            try:
                return json.loads(cache_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass
    if not wav_path.is_file():
        return {"window_ms": 500, "points": []}
    data = analyze_emotion(wav_path)
    try:
        cache_path.write_text(
            json.dumps(data, ensure_ascii=False), encoding="utf-8"
        )
    except OSError:
        logger.warning("无法写入情绪曲线缓存：%s", cache_path)
    return data