"""一键环境准备与启动脚本。

在干净机器上从零跑通声见：
    python scripts/setup.py          # 准备环境（venv + 依赖 + 模型 + .env）
    python scripts/setup.py --run    # 准备环境并启动服务

Windows / Linux / macOS 通用。
"""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
VENV = BASE / ".venv"


def _python_in_venv() -> Path:
    if platform.system() == "Windows":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def _run(cmd: list[str], **kw: object) -> None:
    print(f"$ {' '.join(str(c) for c in cmd)}")
    subprocess.run(cmd, check=True, **kw)  # type: ignore[arg-type]


def check_python() -> None:
    version = sys.version_info
    if version < (3, 11):
        raise SystemExit(f"需要 Python 3.11+，当前 {version.major}.{version.minor}")
    print(f"✅ Python {version.major}.{version.minor}.{version.micro}")


def create_venv() -> Path:
    py = _python_in_venv()
    if py.is_file():
        print(f"✅ 虚拟环境已存在：{VENV}")
        return py
    print("创建虚拟环境…")
    _run([sys.executable, "-m", "venv", str(VENV)])
    return py


def install_deps(py: Path) -> None:
    print("安装依赖（含 TensorFlow，可能需要数分钟）…")
    _run([str(py), "-m", "pip", "install", "--upgrade", "pip"])
    _run([str(py), "-m", "pip", "install", "-r", str(BASE / "requirements.txt")])


def download_model(py: Path) -> None:
    model = BASE / "storage" / "models" / "yamnet"
    if model.is_dir() and any(model.glob("*/saved_model.pb")):
        print(f"✅ YAMNet 模型已存在：{model}")
        return
    print("下载 YAMNet 模型…")
    _run([str(py), str(BASE / "scripts" / "download_yamnet.py")])


def prepare_env_file() -> None:
    env = BASE / ".env"
    example = BASE / ".env.example"
    if env.is_file():
        print(f"✅ .env 已存在")
        return
    if example.is_file():
        env.write_text(example.read_text(encoding="utf-8"), encoding="utf-8")
        print(f"✅ 已从 .env.example 创建 .env，请填入华为云凭据")
    else:
        print("⚠ .env.example 不存在，请手动创建 .env")


def start_server(py: Path) -> None:
    print("\n启动声见服务…")
    print("浏览器访问 http://127.0.0.1:8000")
    _run([str(py), "-m", "app.main"], cwd=str(BASE))


def main() -> None:
    run = "--run" in sys.argv
    print("=== 声见环境准备 ===")
    check_python()
    py = create_venv()
    install_deps(py)
    download_model(py)
    prepare_env_file()
    print("\n✅ 环境准备完成")
    if run:
        start_server(py)
    else:
        print(f"\n启动服务：{_python_in_venv()} -m app.main")
        print("或运行：python scripts/setup.py --run")


if __name__ == "__main__":
    main()
