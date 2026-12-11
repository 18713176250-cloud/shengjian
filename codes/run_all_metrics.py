"""一键运行全部指标检查，生成总报告（非导入型工具代码）。

汇总：
  1. 声音事件准确率（需测试集样本）
  2. 稳定性
  3. 无障碍合规
  4. 可复现性

用法（在 shengjian 目录下运行）：
    python codes/run_all_metrics.py                      # 跑稳定性+无障碍+可复现
    python codes/run_all_metrics.py --dataset tests/音频事件测试集  # 含准确率评估
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

BASE = Path(__file__).resolve().parents[1]
CODES = Path(__file__).resolve().parent
PY = sys.executable


def _run(label: str, cmd: list[str]) -> dict[str, Any]:
    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")
    t0 = time.time()
    result = subprocess.run(cmd, cwd=str(BASE), capture_output=False)
    elapsed = time.time() - t0
    return {"名称": label, "退出码": result.returncode, "耗时秒": round(elapsed, 1)}


def main() -> None:
    parser = argparse.ArgumentParser(description="一键运行全部指标检查")
    parser.add_argument("--dataset", help="声音事件测试集目录")
    parser.add_argument("--scan", action="store_true", help="准确率评估时跑阈值扫描")
    args = parser.parse_args()

    print("╔══════════════════════════════════════════════════════════╗")
    print("║         ICT 赛道一 · 声见 全指标一键评估                 ║")
    print("╚══════════════════════════════════════════════════════════╝")

    runs: list[dict[str, Any]] = []

    if args.dataset:
        cmd = [PY, str(CODES / "eval_metrics.py"), args.dataset, "--out", "storage/metrics"]
        if args.scan:
            cmd.append("--scan")
        runs.append(_run("① 声音事件准确率", cmd))
    else:
        print("\n⚠ 未指定 --dataset，跳过声音事件准确率评估")
        print("  补充样本后运行：python codes/run_all_metrics.py --dataset tests/音频事件测试集")

    runs.append(_run("② 稳定性", [PY, str(CODES / "stability_check.py")]))
    runs.append(_run("③ 无障碍合规", [PY, str(CODES / "accessibility_check.py")]))
    runs.append(_run("④ 可复现性", [PY, str(CODES / "reproducibility_check.py")]))

    # 汇总
    print("\n" + "=" * 60)
    print("  汇总")
    print("=" * 60)
    summary = {"运行时间": time.strftime("%Y-%m-%d %H:%M:%S"), "各项": runs}
    for r in runs:
        status = "✅" if r["退出码"] == 0 else "❌"
        print(f"  {status} {r['名称']}（{r['耗时秒']}s）")

    out = BASE / "storage" / "metrics" / "总报告.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n总报告：{out}")
    print(f"详细报告目录：{BASE / 'storage' / 'metrics'}")


if __name__ == "__main__":
    main()
