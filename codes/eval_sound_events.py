"""批量测试声音事件识别（非导入型工具代码）。

用法（在 shengjian 目录下运行）：
    python codes/eval_sound_events.py --list
    python codes/eval_sound_events.py <样本目录>

样本目录结构：每个子目录用中文标签命名，里面放 .wav 样本，例如：
    样本/猫叫/a.wav
    样本/键盘打字声/b.wav
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import audio_events  # noqa: E402


def list_labels() -> None:
    labels = audio_events.TESTABLE_SOUND_LABELS
    print(f"共 {len(labels)} 类需要测试的声音事件：")
    for index, label in enumerate(labels, start=1):
        print(f"{index:>3}. {label}")


def evaluate(root: Path) -> None:
    if not root.is_dir():
        raise SystemExit(f"样本目录不存在：{root}")
    total = 0
    hit = 0
    misses: list[str] = []
    for label_dir in sorted(path for path in root.iterdir() if path.is_dir()):
        expected = label_dir.name
        for audio in sorted(label_dir.glob("*.wav")):
            total += 1
            try:
                events = audio_events.detect_events(audio)
            except audio_events.EventDetectionError as error:
                misses.append(f"  期望={expected} 文件={audio.name} 错误：{error.message}")
                continue
            labels = list(dict.fromkeys(event["label"] for event in events))
            if expected in labels:
                hit += 1
            else:
                got = "、".join(labels) or "无"
                misses.append(f"  期望={expected} 文件={audio.name} 实际={got}")
    if total == 0:
        raise SystemExit("没有找到 .wav 样本（子目录名请用中文标签）。")
    print(f"样本 {total} 个，命中 {hit} 个，召回率 {hit / total:.1%}")
    for line in misses:
        print(line)


def main() -> None:
    if len(sys.argv) < 2 or sys.argv[1] in {"-h", "--help"}:
        print(__doc__)
        return
    if sys.argv[1] == "--list":
        list_labels()
        return
    evaluate(Path(sys.argv[1]))


if __name__ == "__main__":
    main()