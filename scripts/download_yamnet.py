"""下载并准备 YAMNet 离线模型（storage/models/yamnet/v1）。

用途：Docker/新机器上没有 storage/models 时，先运行本脚本，声音事件识别才可用。
用法：
    .venv\\Scripts\\python.exe scripts\\download_yamnet.py
    # 可覆盖下载源：set YAMNET_DOWNLOAD_URL=https://...
"""

import os
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402

DEFAULT_URL = "https://hf-mirror.com/thelou1s/yamnet/resolve/main/yamnet_1.tar"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    target = config.MODEL_DIR / "yamnet" / "v1"
    saved_model = target / "saved_model.pb"
    if saved_model.is_file():
        print(f"YAMNet 模型已存在，跳过：{saved_model}")
        return 0
    target.mkdir(parents=True, exist_ok=True)
    url = os.getenv("YAMNET_DOWNLOAD_URL", DEFAULT_URL)
    print(f"下载 YAMNet 模型：{url}")
    try:
        with tempfile.TemporaryDirectory(prefix="yamnet-") as tmp:
            archive = Path(tmp) / "yamnet.tar"
            urllib.request.urlretrieve(url, archive)
            with tarfile.open(archive, "r:*") as tar:
                tar.extractall(target)
    except Exception as error:
        print(f"下载/解压失败：{type(error).__name__} {error}")
        return 1
    if not saved_model.is_file():
        print(f"解压后未找到 saved_model.pb：{target}")
        return 1
    print(f"YAMNet 模型已就绪：{target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())