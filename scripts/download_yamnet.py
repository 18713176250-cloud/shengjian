"""下载 YAMNet 模型到本地 storage/models/yamnet。

用法（在 shengjian 目录下运行）：
    python scripts/download_yamnet.py

模型来源：https://tfhub.dev/google/yamnet/1
下载后保存为 SavedModel 格式，含 saved_model.pb、variables/、assets/yamnet_class_map.csv。
"""

from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
TARGET = BASE / "storage" / "models" / "yamnet" / "1"
HUB_URL = "https://tfhub.dev/google/yamnet/1"


def main() -> None:
    if TARGET.is_dir() and (TARGET / "saved_model.pb").is_file():
        print(f"YAMNet 模型已存在：{TARGET}")
        return

    print(f"正在从 {HUB_URL} 下载 YAMNet 模型…")
    try:
        import tensorflow as tf
        import tensorflow_hub as hub
    except ImportError:
        print("错误：请先安装依赖：pip install tensorflow tensorflow-hub", file=sys.stderr)
        raise SystemExit(1)

    TARGET.mkdir(parents=True, exist_ok=True)
    model = hub.load(HUB_URL)
    tf.saved_model.save(model, str(TARGET))

    pb = TARGET / "saved_model.pb"
    class_map = TARGET / "assets" / "yamnet_class_map.csv"
    if not pb.is_file():
        raise SystemExit(f"下载失败：{pb} 不存在")
    if not class_map.is_file():
        print("警告：assets/yamnet_class_map.csv 不存在，请从 TF Hub 手动复制。")
    else:
        print(f"YAMNet 模型已保存到：{TARGET}")
        print(f"  saved_model.pb: {pb.stat().st_size / 1024 / 1024:.1f} MB")
        print(f"  类别表: {class_map}")


if __name__ == "__main__":
    main()
