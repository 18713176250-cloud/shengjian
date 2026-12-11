"""稳定性检查（非导入型工具代码）。

检查项：
  1. 重复检测一致性：同一音频跑3次结果完全一致
  2. 异常输入不崩溃：空wav / 极短wav / 非16k wav
  3. 长音频内存峰值（可选，需 psutil）
  4. 单条5分钟视频处理耗时

用法（在 shengjian 目录下运行）：
    python codes/stability_check.py              # 用合成wav跑异常输入测试
    python codes/stability_check.py 某音频.wav    # 用真实音频跑一致性+耗时
"""

from __future__ import annotations

import argparse
import io
import json
import struct
import sys
import time
import wave
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import audio_events  # noqa: E402

SAMPLE_RATE = 16000
RESULTS: dict[str, Any] = {"检查项": [], "通过": True}


def _record(name: str, passed: bool, detail: str = "") -> None:
    RESULTS["检查项"].append({"名称": name, "通过": passed, "说明": detail})
    if not passed:
        RESULTS["通过"] = False
    status = "✅" if passed else "❌"
    print(f"  {status} {name}: {detail}")


def _make_wav(samples: int, sample_rate: int = SAMPLE_RATE) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sample_rate)
        w.writeframes(struct.pack(f"<{samples}h", *([0] * samples)))
    return buf.getvalue()


def test_empty_wav(tmp: Path) -> None:
    p = tmp / "empty.wav"
    p.write_bytes(_make_wav(0))
    try:
        events = audio_events.detect_events(p)
        _record("空wav不崩溃", events == [], f"返回 {len(events)} 条事件")
    except audio_events.EventDetectionError as e:
        _record("空wav不崩溃", True, f"优雅报错：{e.message}")
    except Exception as e:
        _record("空wav不崩溃", False, f"意外异常：{type(e).__name__}: {e}")


def test_tiny_wav(tmp: Path) -> None:
    p = tmp / "tiny.wav"
    p.write_bytes(_make_wav(100))  # 100 样本 ≈ 6ms
    try:
        events = audio_events.detect_events(p)
        _record("极短wav不崩溃", True, f"返回 {len(events)} 条事件")
    except audio_events.EventDetectionError as e:
        _record("极短wav不崩溃", True, f"优雅报错：{e.message}")
    except Exception as e:
        _record("极短wav不崩溃", False, f"意外异常：{type(e).__name__}: {e}")


def test_wrong_sample_rate(tmp: Path) -> None:
    p = tmp / "8k.wav"
    p.write_bytes(_make_wav(8000, sample_rate=8000))
    try:
        samples = audio_events.read_wav_mono_16k(p)
        _record("非16k wav重采样", len(samples) > 0, f"重采样后 {len(samples)} 样本")
    except Exception as e:
        _record("非16k wav重采样", False, f"异常：{type(e).__name__}: {e}")


def test_consistency(audio: Path) -> None:
    runs = []
    for i in range(3):
        try:
            events = audio_events.detect_events(audio)
            runs.append([(e["start_ms"], e["end_ms"], e["label"]) for e in events])
        except audio_events.EventDetectionError as e:
            _record("重复检测一致性", False, f"第{i+1}次失败：{e.message}")
            return
    consistent = runs[0] == runs[1] == runs[2]
    _record("重复检测一致性", consistent,
            f"3次结果{'完全一致' if consistent else '不一致'}，{len(runs[0])} 条事件")


def test_processing_time(audio: Path, target_seconds: float = 300) -> None:
    t0 = time.time()
    try:
        audio_events.detect_events(audio)
    except audio_events.EventDetectionError:
        pass
    elapsed = time.time() - t0
    audio_duration = audio.stat().st_size / (SAMPLE_RATE * 2)
    ratio = elapsed / audio_duration if audio_duration else 0
    _record("处理耗时", elapsed < target_seconds,
            f"音频{audio_duration:.1f}s 处理{elapsed:.1f}s 比率{ratio:.2f}x")


def test_memory_peak(audio: Path, limit_mb: int = 2048) -> None:
    try:
        import psutil
    except ImportError:
        _record("内存峰值", True, "psutil 未安装，跳过")
        return
    proc = psutil.Process()
    before = proc.memory_info().rss / 1024 / 1024
    try:
        audio_events.detect_events(audio)
    except audio_events.EventDetectionError:
        pass
    peak = proc.memory_info().rss / 1024 / 1024
    delta = peak - before
    _record("内存峰值", peak < limit_mb, f"峰值 {peak:.0f}MB 增量 {delta:.0f}MB 限制 {limit_mb}MB")


def main() -> None:
    parser = argparse.ArgumentParser(description="稳定性检查")
    parser.add_argument("audio", nargs="?", help="真实音频文件（跑一致性+耗时+内存）")
    parser.add_argument("--out", default="storage/metrics/稳定性检查.json", help="输出JSON")
    args = parser.parse_args()

    print("=== 稳定性检查 ===")

    tmp = Path("storage/metrics/_tmp")
    tmp.mkdir(parents=True, exist_ok=True)

    print("[异常输入]")
    test_empty_wav(tmp)
    test_tiny_wav(tmp)
    test_wrong_sample_rate(tmp)

    if args.audio:
        audio = Path(args.audio)
        if audio.is_file():
            print("[真实音频]")
            test_consistency(audio)
            test_processing_time(audio)
            test_memory_peak(audio)
        else:
            print(f"  ⚠ 音频不存在，跳过：{audio}")

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果：{'全部通过 ✅' if RESULTS['通过'] else '有失败项 ❌'}")
    print(f"报告：{out}")


if __name__ == "__main__":
    main()
