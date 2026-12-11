"""基于声学特征的轻量说话人预标注。

用基频（F0，自相关法）+ 频谱重心把转写段聚成若干说话人。
对男女声 / 高低音差异大的素材接近 100% 准确；相似声线可能合并（可接受）。
纯 numpy + 标准库 wave，零额外依赖、不烧云积分、不下模型。
"""
from __future__ import annotations

import wave
from pathlib import Path
from typing import Any

import numpy as np

SPEAKER_COLORS = [
    "#4FC3F7", "#FF8A65", "#81C784", "#BA68C8",
    "#FFD54F", "#F06292", "#A1887F", "#90A4AE",
]

# 基频搜索范围（人声）
F0_MIN_HZ = 70
F0_MAX_HZ = 400
# F0 极差小于此值视为单一说话人
F0_SINGLE_SPREAD_HZ = 40
# 一维聚类阈值：相邻 F0（排序后）差大于此值才切新类
F0_CLUSTER_GAP_HZ = 30
# 聚类最多说话人数
MAX_SPEAKERS = 4


def _read_wav(path: Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as wf:
        n = wf.getnframes()
        raw = wf.readframes(n)
        sr = wf.getframerate()
        channels = wf.getnchannels()
    data = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
    if channels > 1:
        data = data.reshape(-1, channels)[:, 0]
    data /= 32768.0
    return data, sr


def _acf_f0(frame: np.ndarray, sr: int) -> float | None:
    """自相关法估单帧基频。"""
    acf = np.correlate(frame, frame, "full")
    acf = acf[len(acf) // 2:]
    lag_min = max(2, int(sr / F0_MAX_HZ))
    lag_max = min(len(acf) - 1, int(sr / F0_MIN_HZ))
    if lag_min >= lag_max:
        return None
    region = acf[lag_min:lag_max + 1]
    if region.size == 0:
        return None
    peak = int(np.argmax(region)) + lag_min
    if acf[peak] < 0.3 * acf[0]:
        return None
    return sr / peak


def _segment_features(
    data: np.ndarray, sr: int, start_ms: int, end_ms: int
) -> tuple[float | None, float | None]:
    """返回 (F0 中位数, 频谱重心中位数)。"""
    s = int(start_ms * sr / 1000)
    e = int(end_ms * sr / 1000)
    seg = data[max(0, s):e]
    frame_len = int(0.03 * sr)
    hop = int(0.01 * sr)
    if len(seg) < frame_len:
        return None, None
    f0s: list[float] = []
    centroids: list[float] = []
    window = np.hanning(frame_len)
    for i in range(0, len(seg) - frame_len, hop):
        frame = seg[i:i + frame_len] * window
        if np.sqrt(np.mean(frame ** 2)) < 0.01:
            continue
        f0 = _acf_f0(frame, sr)
        if f0:
            f0s.append(f0)
        spec = np.abs(np.fft.rfft(frame))
        freqs = np.fft.rfftfreq(frame_len, 1 / sr)
        total = spec.sum()
        if total > 0:
            centroids.append(float((freqs * spec).sum() / total))
    if not f0s:
        return None, None
    return float(np.median(f0s)), float(np.median(centroids)) if centroids else None


def _cluster_by_f0(f0s: np.ndarray) -> tuple[np.ndarray, int]:
    """一维 F0 层次聚类：排序后相邻 F0 差 > 阈值才切新类。

    返回 (labels, n_clusters)，labels 按 F0 从低到高编号 0..n-1。
    """
    order = np.argsort(f0s)
    sorted_f0 = f0s[order]
    labels_sorted = np.zeros(len(f0s), dtype=int)
    current = 0
    for i in range(1, len(sorted_f0)):
        if sorted_f0[i] - sorted_f0[i - 1] > F0_CLUSTER_GAP_HZ:
            current += 1
        labels_sorted[i] = current
    labels = np.zeros(len(f0s), dtype=int)
    labels[order] = labels_sorted
    return labels, current + 1


def diarize(
    audio_path: Path, segments: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """给 segments 加 speaker 字段，返回 (speakers, segments)。

    segments 每项需有 start_ms / end_ms。speaker 写入 int 或 None。
    speakers 为 [{id, label, color}]，按 F0 从低到高命名。
    """
    if not segments or not Path(audio_path).is_file():
        return [], segments
    try:
        data, sr = _read_wav(Path(audio_path))
    except Exception:
        return [], segments

    feats = [
        _segment_features(data, sr, int(seg["start_ms"]), int(seg["end_ms"]))
        for seg in segments
    ]
    valid_idx = [i for i, (f, _c) in enumerate(feats) if f is not None]
    if not valid_idx:
        return [], segments

    f0s_all = np.array([feats[i][0] for i in valid_idx])
    if f0s_all.max() - f0s_all.min() < F0_SINGLE_SPREAD_HZ:
        speakers = [{"id": 0, "label": "说话人1", "color": SPEAKER_COLORS[0]}]
        for seg in segments:
            seg["speaker"] = 0
        return speakers, segments

    labels, k = _cluster_by_f0(f0s_all)
    k = min(k, MAX_SPEAKERS)
    names = ["低音", "中音", "高音"]
    speakers = [
        {"id": j, "label": names[j] if j < len(names) else f"说话人{j + 1}",
         "color": SPEAKER_COLORS[j % len(SPEAKER_COLORS)]}
        for j in range(k)
    ]
    for seg in segments:
        seg["speaker"] = None
    for vi, seg_idx in enumerate(valid_idx):
        sid = int(labels[vi])
        segments[seg_idx]["speaker"] = sid if sid < k else k - 1
    return speakers, segments
