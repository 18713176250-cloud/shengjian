"""可复现性检查（非导入型工具代码）。

检查项：
  1. requirements.txt 存在且版本固定（== 而非 >=）
  2. .env.example 存在且含华为云7项必填
  3. README 有运行步骤
  4. 模型下载脚本存在
  5. Python 版本声明

用法（在 shengjian 目录下运行）：
    python codes/reproducibility_check.py
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parents[1]
RESULTS: dict[str, Any] = {"检查项": [], "通过": True}

REQUIRED_ENV_KEYS = [
    "HUAWEICLOUD_ACCESS_KEY",
    "HUAWEICLOUD_SECRET_KEY",
    "HUAWEICLOUD_PROJECT_ID",
    "HUAWEICLOUD_REGION",
    "OBS_BUCKET",
    "OBS_ENDPOINT",
    "SIS_AUDIO_PROPERTY",
]


def _record(name: str, passed: bool, detail: str = "") -> None:
    RESULTS["检查项"].append({"名称": name, "通过": passed, "说明": detail})
    if not passed:
        RESULTS["通过"] = False
    status = "✅" if passed else "❌"
    print(f"  {status} {name}: {detail}")


def check_requirements() -> None:
    req = BASE / "requirements.txt"
    if not req.is_file():
        _record("requirements.txt存在", False, "文件不存在")
        return
    _record("requirements.txt存在", True, "文件存在")
    lines = [l.strip() for l in req.read_text(encoding="utf-8").splitlines()
             if l.strip() and not l.startswith("#")]
    unpinned = [l for l in lines if ">=" in l or "<" in l or "~=" in l or l.endswith(".")]
    _record("依赖版本固定", len(unpinned) == 0,
            f"{len(lines)} 个依赖，{len(unpinned)} 个未固定版本: {unpinned[:3]}")


def check_env_example() -> None:
    env = BASE / ".env.example"
    if not env.is_file():
        _record(".env.example存在", False, "文件不存在")
        return
    _record(".env.example存在", True, "文件存在")
    text = env.read_text(encoding="utf-8")
    missing = [k for k in REQUIRED_ENV_KEYS if k not in text]
    _record("华为云7项配置齐全", len(missing) == 0,
            f"缺失: {missing}" if missing else "7项齐全")


def check_readme() -> None:
    readme = BASE / "README.md"
    if not readme.is_file():
        _record("README存在", False, "文件不存在")
        return
    text = readme.read_text(encoding="utf-8")
    has_install = any(k in text for k in ["pip install", "安装", "快速开始", "Quick"])
    has_run = any(k in text for k in ["python", "uvicorn", "运行", "启动"])
    _record("README有安装步骤", has_install, "找到安装说明" if has_install else "缺少安装说明")
    _record("README有运行步骤", has_run, "找到运行说明" if has_run else "缺少运行说明")


def check_model_script() -> None:
    scripts = BASE / "scripts"
    if not scripts.is_dir():
        _record("模型下载脚本", False, "scripts目录不存在")
        return
    found = list(scripts.glob("*model*")) + list(scripts.glob("*yamnet*"))
    _record("模型下载脚本", len(found) > 0,
            f"找到: {[f.name for f in found]}" if found else "未找到模型下载脚本")


def check_python_version() -> None:
    req = BASE / "requirements.txt"
    readme = BASE / "README.md"
    declared = None
    for f in [req, readme]:
        if f.is_file():
            text = f.read_text(encoding="utf-8")
            if "3.12" in text:
                declared = "3.12"
            elif "3.11" in text:
                declared = "3.11"
    _record("Python版本声明", declared is not None,
            f"声明 Python {declared}" if declared else "未找到Python版本声明")


def main() -> None:
    print("=== 可复现性检查 ===")
    check_requirements()
    check_env_example()
    check_readme()
    check_model_script()
    check_python_version()

    out = Path("storage/metrics/可复现性检查.json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n结果：{'全部通过 ✅' if RESULTS['通过'] else '有失败项 ❌'}")
    print(f"报告：{out}")


if __name__ == "__main__":
    main()
