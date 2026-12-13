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
    """自相关法估单帧基频，带倍频校验。

    自相关法常把男声 ~120Hz 估成 2 倍频 ~240Hz（argmax 选了短 lag 的强峰）。
    估出 F0 后检查 2 倍 lag（半频）处是否也显著，若是则取半频。
    """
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
    # 倍频校验：男声 ~120Hz 常被估成 2 倍频 ~240Hz（argmax 选了短 lag 强峰）。
    # 只有当半频（2 倍 lag）处的自相关比当前峰更强时才取半频——
    # 男声倍频错误时真实基频（半频）更强；女声正确 F0 时半频是次谐波、更弱，不误降。
    half_lag = peak * 2
    if half_lag <= lag_max and acf[half_lag] > acf[peak]:
        return sr / half_lag
    return sr / peak


def _dominant_f0(f0s: list[float]) -> float | None:
    """从帧 F0 序列取主导说话人的 F0。

    长段内可能含多人 F0，中位数会取中间值（错误）。这里按 50Hz 间隙找最大簇，
    取最大簇的中位数——即主导说话人的 F0。
    """
    if not f0s:
        return None
    if len(f0s) < 4:
        return float(np.median(f0s))
    arr = np.sort(np.array(f0s))
    gaps = np.diff(arr)
    max_gap_idx = int(np.argmax(gaps))
    if gaps[max_gap_idx] > 50:
        c1 = arr[:max_gap_idx + 1]
        c2 = arr[max_gap_idx + 1:]
        big = c1 if len(c1) >= len(c2) else c2
        return float(np.median(big))
    return float(np.median(arr))


def _segment_features(
    data: np.ndarray, sr: int, start_ms: int, end_ms: int
) -> tuple[float | None, float | None]:
    """返回 (主导 F0, 频谱重心中位数)。

    F0 用主导簇而非整段中位数，避免长段内多人交替时 F0 被平均到中间值。
    """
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
    return _dominant_f0(f0s), float(np.median(centroids)) if centroids else None


def _cluster_by_f0(f0s: np.ndarray) -> tuple[np.ndarray, int]:
    """一维 F0 层次聚类：排序后相邻 F0 差 > 阈值才切新类，并合并样本过少的类。

    返回 (labels, n_clusters)，labels 按 F0 从低到高编号 0..n-1。
    阈值用 50Hz（人声 F0 自然波动 <30Hz，不同说话人 F0 差通常 >50Hz），
    切完后把样本数 <2 的小类合并到 F0 相邻的类，避免过分割。
    """
    if len(f0s) < 2:
        return np.zeros(len(f0s), dtype=int), 1
    order = np.argsort(f0s)
    sorted_f0 = f0s[order]
    labels_sorted = np.zeros(len(sorted_f0), dtype=int)
    current = 0
    gap = 50  # 类间最小间距（Hz）
    for i in range(1, len(sorted_f0)):
        if sorted_f0[i] - sorted_f0[i - 1] > gap:
            current += 1
        labels_sorted[i] = current
    k = current + 1
    # 合并样本数 <2 的小类到 F0 相邻类
    if k > 1:
        for j in range(k):
            cls_size = int(np.sum(labels_sorted == j))
            if cls_size < 2:
                # 找相邻类（j-1 或 j+1）合并
                target = j - 1 if j > 0 else j + 1
                if 0 <= target < k:
                    labels_sorted[labels_sorted == j] = target
        # 重编号使类号连续
        unique = sorted(set(labels_sorted.tolist()))
        remap = {old: new for new, old in enumerate(unique)}
        labels_sorted = np.array([remap[x] for x in labels_sorted], dtype=int)
        k = len(unique)
    labels = np.zeros(len(f0s), dtype=int)
    labels[order] = labels_sorted
    return labels, k


def _vad_split(
    data: np.ndarray, sr: int, start_ms: int, end_ms: int,
    thresh: float = 0.02, min_sil_ms: int = 150, min_seg_ms: int = 400,
) -> list[tuple[int, int]]:
    """按能量 VAD 把长段切成短句，返回 [(start_ms, end_ms)] 子段列表。"""
    s = int(start_ms * sr / 1000)
    e = int(end_ms * sr / 1000)
    seg = data[s:e]
    flen = int(0.02 * sr)
    hlen = int(0.01 * sr)
    if len(seg) < flen:
        return [(start_ms, end_ms)]
    energies = np.array([
        np.sqrt(np.mean(seg[i:i + flen] ** 2))
        for i in range(0, len(seg) - flen, hlen)
    ])
    is_sil = energies < thresh
    cuts: list[int] = []
    sil_count = 0
    sil_start: int | None = None
    for i, sil in enumerate(is_sil):
        if sil:
            if sil_count == 0:
                sil_start = i
            sil_count += 1
        else:
            if sil_count * 10 >= min_sil_ms and sil_start is not None:
                cuts.append((sil_start + sil_count) * 10)
            sil_count = 0
            sil_start = None
    boundaries = [start_ms] + [start_ms + c for c in cuts] + [end_ms]
    result = [
        (boundaries[i], boundaries[i + 1])
        for i in range(len(boundaries) - 1)
        if boundaries[i + 1] - boundaries[i] >= min_seg_ms
    ]
    return result if result else [(start_ms, end_ms)]


def diarize(
    audio_path: Path, segments: list[dict[str, Any]]
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """给 segments 加 speaker 字段，返回 (speakers, sub_segments)。

    长段（>4s）按 VAD 切短句再算 F0，避免段内多人交替被平均。
    sub_segments 是切细后的子段列表（带 parent_idx/start_ms/end_ms/speaker），
    调用方按子段时间给 cue 标 speaker。
    """
    if not segments or not Path(audio_path).is_file():
        return [], segments
    try:
        data, sr = _read_wav(Path(audio_path))
    except Exception:
        return [], segments

    # 对每个输入段，长段 VAD 切短句，短段保持
    sub_segs: list[dict[str, Any]] = []
    for idx, seg in enumerate(segments):
        s = int(seg["start_ms"])
        e = int(seg["end_ms"])
        if e - s > 4000:
            for ss, ee in _vad_split(data, sr, s, e):
                sub_segs.append({"parent_idx": idx, "start_ms": ss, "end_ms": ee})
        else:
            sub_segs.append({"parent_idx": idx, "start_ms": s, "end_ms": e})

    feats = [
        _segment_features(data, sr, sub["start_ms"], sub["end_ms"])
        for sub in sub_segs
    ]
    valid_idx = [i for i, (f, _c) in enumerate(feats) if f is not None]
    if not valid_idx:
        return [], sub_segs

    f0s_all = np.array([feats[i][0] for i in valid_idx])
    if f0s_all.max() - f0s_all.min() < F0_SINGLE_SPREAD_HZ:
        speakers = [{"id": 0, "label": "说话人1", "color": SPEAKER_COLORS[0]}]
        for sub in sub_segs:
            sub["speaker"] = 0
        return speakers, sub_segs

    labels, k = _cluster_by_f0(f0s_all)
    k = min(k, MAX_SPEAKERS)
    speakers = [
        {"id": j, "label": f"说话人{j + 1}", "color": SPEAKER_COLORS[j % len(SPEAKER_COLORS)]}
        for j in range(k)
    ]
    for sub in sub_segs:
        sub["speaker"] = None
    for vi, sub_idx in enumerate(valid_idx):
        sid = int(labels[vi])
        sub_segs[sub_idx]["speaker"] = sid if sid < k else k - 1
    return speakers, sub_segs
