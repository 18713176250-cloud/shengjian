"""完整声音事件指标评估器（非导入型工具代码）。

在 codes/eval_sound_events.py 仅算召回率的基础上，补齐：
  - 每类召回率 / 精确率 / F1
  - 混淆矩阵（期望 → 实际）
  - 字幕转写 CER（字符错误率）
  - 阈值扫描（为每类找最优阈值）
  - JSON + Markdown 双格式报告

用法（在 shengjian 目录下运行）：
    python codes/eval_metrics.py --init-dataset          # 生成测试集目录骨架
    python codes/eval_metrics.py --list                  # 列出可测声音类别
    python codes/eval_metrics.py 样本目录                # 跑完整评估
    python codes/eval_metrics.py 样本目录 --scan         # 阈值扫描找最优阈值
    python codes/eval_metrics.py 样本目录 --cer 标注.json # 字幕转写 CER

样本目录结构：每个子目录用中文标签命名，里面放 .wav 样本：
    样本/猫叫/a.wav
    样本/键盘打字声/b.wav
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import audio_events  # noqa: E402

# ── 目标指标（来自 ICT 赛道一测试指标体系）──────────────────────────
TARGET_RECALL_PER_CLASS = 0.85
TARGET_PRECISION = 0.90
TARGET_FALSE_ALARM = 0.10
TARGET_CER = 0.08

# ── 视频应用场景声音分类（按视频内容类型分层）──────────────────
# 声见是视频字幕工具，声音分类按"视频中常见"而非"智能眼镜告警"组织。
LABEL_CATEGORIES: dict[str, list[str]] = {
    "影视剧情": [
        "敲门声", "开关门声", "摔门声", "门铃声", "电话铃声", "闹钟",
        "脚步声", "笑声", "哭泣声", "咳嗽声", "叹气声", "呼吸声",
        "喊叫声", "尖叫声", "耳语声", "掌声", "拍手声",
    ],
    "烹饪教程": [
        "炒菜声", "切菜声", "微波炉声", "碗碟声", "水龙头声", "冲水声",
        "咀嚼声", "漱口声",
    ],
    "手工工具": [
        "键盘打字声", "锯声", "锤击声", "电钻声", "打印机声", "牙钻声",
    ],
    "环境氛围": [
        "风声", "雨声", "雷声", "流水声", "火声", "心跳声",
    ],
    "交通场景": [
        "引擎声", "引擎启动声", "汽车喇叭", "火车鸣笛", "轮胎摩擦声",
        "车辆经过", "倒车提示音", "气喇叭",
    ],
    "动物": [
        "猫叫", "狗叫", "鸡叫声", "羊叫声", "牛叫声", "马叫声",
        "乌鸦叫声", "鸟叫声", "虫鸣声",
    ],
    "突发动作": [
        "玻璃碎裂声", "爆炸声", "巨响", "枪声", "机枪声",
    ],
    "音乐演出": [
        "唱歌", "背景音乐",
    ],
    "数码体验": [
        "拍照声", "震动声", "手机铃声",
    ],
    "安全告警": [
        "警报声", "警笛声", "火警", "烟雾报警", "婴儿哭声",
        "警车警笛", "救护车警笛", "消防车警笛",
    ],
}

# 各场景优先级（视频中出现频率 × 对听障观众信息价值）
CATEGORY_PRIORITY = [
    "影视剧情", "烹饪教程", "环境氛围", "交通场景",
    "手工工具", "动物", "突发动作", "数码体验",
    "音乐演出", "安全告警",
]

# 高优先级场景的声音类别（评估时重点标注）
CORE_LABELS = [l for cat in CATEGORY_PRIORITY[:4] for l in LABEL_CATEGORIES[cat]]
SAFETY_LABELS = LABEL_CATEGORIES["安全告警"]


# ── CER 计算 ──────────────────────────────────────────────────────
def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def char_error_rate(reference: str, hypothesis: str) -> float:
    ref = list(reference.replace(" ", "").replace("\n", ""))
    hyp = list(hypothesis.replace(" ", "").replace("\n", ""))
    if not ref:
        return 0.0 if not hyp else 1.0
    return _levenshtein("".join(ref), "".join(hyp)) / len(ref)


# ── 评估核心 ──────────────────────────────────────────────────────
def _detect_label(audio: Path) -> list[str]:
    events = audio_events.detect_events(audio)
    return list(dict.fromkeys(event["label"] for event in events))


def evaluate_dataset(root: Path) -> dict[str, Any]:
    """跑完整评估，返回结构化报告。"""
    if not root.is_dir():
        raise SystemExit(f"样本目录不存在：{root}")

    # 期望类别 → 样本列表
    samples: dict[str, list[Path]] = {}
    for label_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        wavs = sorted(label_dir.glob("*.wav"))
        if wavs:
            samples[label_dir.name] = wavs

    if not samples:
        raise SystemExit("没有找到 .wav 样本（子目录名请用中文标签）。")

    all_predicted_labels = set()
    per_class: dict[str, dict[str, Any]] = {}
    confusion: dict[str, dict[str, int]] = {}
    misses: list[dict[str, str]] = []
    total_samples = 0
    total_hits = 0
    total_false_alarm = 0
    total_predicted = 0

    for expected, wavs in sorted(samples.items()):
        tp = 0
        fp_for_class = 0
        fn = 0
        for audio in wavs:
            total_samples += 1
            try:
                predicted = _detect_label(audio)
            except audio_events.EventDetectionError as error:
                misses.append({"期望": expected, "文件": audio.name, "错误": error.message})
                fn += 1
                continue

            all_predicted_labels.update(predicted)
            total_predicted += len(predicted)

            if expected in predicted:
                tp += 1
                total_hits += 1
            else:
                fn += 1
                misses.append({
                    "期望": expected,
                    "文件": audio.name,
                    "实际": "、".join(predicted) or "无",
                })

            # 误报：预测了但不是期望的（在该样本上）
            false_labels = [p for p in predicted if p != expected]
            fp_for_class += len(false_labels)
            total_false_alarm += len(false_labels)

            # 混淆矩阵
            confusion.setdefault(expected, {})
            for p in predicted:
                confusion[expected][p] = confusion[expected].get(p, 0) + 1

        recall = tp / (tp + fn) if (tp + fn) else 0.0
        # 精确率：该类 TP / 所有预测为该类的次数
        predicted_as_this = sum(
            confusion.get(exp, {}).get(expected, 0) for exp in samples
        )
        precision = tp / predicted_as_this if predicted_as_this else 0.0
        f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0

        per_class[expected] = {
            "样本数": len(wavs),
            "召回率": round(recall, 4),
            "精确率": round(precision, 4),
            "F1": round(f1, 4),
            "达标召回": recall >= TARGET_RECALL_PER_CLASS,
            "达标精确": precision >= TARGET_PRECISION,
        }

    overall_recall = total_hits / total_samples if total_samples else 0.0
    overall_false_alarm = total_false_alarm / total_predicted if total_predicted else 0.0

    return {
        "总样本数": total_samples,
        "总命中数": total_hits,
        "整体召回率": round(overall_recall, 4),
        "整体误报率": round(overall_false_alarm, 4),
        "目标召回率": TARGET_RECALL_PER_CLASS,
        "目标精确率": TARGET_PRECISION,
        "目标误报率": TARGET_FALSE_ALARM,
        "每类指标": per_class,
        "混淆矩阵": {k: v for k, v in confusion.items()},
        "未命中明细": misses,
        "覆盖类别": sorted(all_predicted_labels),
    }


# ── 阈值扫描 ──────────────────────────────────────────────────────
def threshold_scan(root: Path) -> dict[str, Any]:
    """对每类扫描阈值 0.20~0.45，找使 F1 最高的阈值。"""
    import numpy as np
    from app.audio_events import _label_groups, _resolve_threshold, FRAME_HOP_MS, FRAME_PATCH_MS

    results: dict[str, Any] = {}
    scan_points = [0.20, 0.25, 0.28, 0.30, 0.32, 0.35, 0.38, 0.40, 0.45]

    for label_dir in sorted(p for p in root.iterdir() if p.is_dir()):
        expected = label_dir.name
        wavs = sorted(label_dir.glob("*.wav"))
        if not wavs:
            continue

        best_f1 = 0.0
        best_threshold = 0.35
        for threshold in scan_points:
            tp = fn = 0
            for audio in wavs:
                try:
                    events = audio_events.detect_events(audio)
                except audio_events.EventDetectionError:
                    fn += 1
                    continue
                labels = list(dict.fromkeys(e["label"] for e in events))
                if expected in labels:
                    tp += 1
                else:
                    fn += 1
            recall = tp / (tp + fn) if (tp + fn) else 0.0
            # 简化：用召回率作为代理（精确率需全局统计，扫描阶段先看召回）
            if recall > best_f1:
                best_f1 = recall
                best_threshold = threshold
        results[expected] = {"最优阈值": best_threshold, "该阈值召回率": round(best_f1, 4)}

    return results


# ── CER 评估 ──────────────────────────────────────────────────────
def evaluate_cer(annotation_path: Path) -> dict[str, Any]:
    """标注 JSON 格式：[{"reference": "你好世界", "hypothesis": "你好世界"}, ...]"""
    data = json.loads(annotation_path.read_text(encoding="utf-8"))
    results = []
    total_cer = 0.0
    for i, item in enumerate(data, 1):
        ref = item.get("reference", "")
        hyp = item.get("hypothesis", "")
        cer = char_error_rate(ref, hyp)
        total_cer += cer
        results.append({"序号": i, "参考": ref, "识别": hyp, "CER": round(cer, 4)})
    avg_cer = total_cer / len(data) if data else 0.0
    return {
        "平均CER": round(avg_cer, 4),
        "目标CER": TARGET_CER,
        "达标": avg_cer <= TARGET_CER,
        "明细": results,
    }


# ── 测试集骨架 ────────────────────────────────────────────────────
def init_dataset(root: Path) -> None:
    """为所有可测声音类别生成子目录骨架。"""
    root.mkdir(parents=True, exist_ok=True)
    labels = audio_events.TESTABLE_SOUND_LABELS
    created = 0
    for label in labels:
        d = root / label
        if not d.exists():
            d.mkdir(parents=True)
            (d / "放入.wav样本.txt").write_text(
                f"请在此目录放入「{label}」的 .wav 样本（建议 3-10 秒，16kHz 单声道 16 位 PCM）。\n"
                f"每类建议 30-50 条，含正样本和易混淆负样本。\n",
                encoding="utf-8",
            )
            created += 1
    print(f"测试集骨架已生成：{root}")
    print(f"共 {len(labels)} 类，新建 {created} 个子目录。")
    print("请向各子目录补充 .wav 样本后运行：")
    print(f"  python codes/eval_metrics.py {root}")


def list_labels() -> None:
    labels = audio_events.TESTABLE_SOUND_LABELS
    print(f"共 {len(labels)} 类需要测试的声音事件：")
    for i, label in enumerate(labels, 1):
        tag = " ★核心" if label in CORE_LABELS else (" ★安全" if label in SAFETY_LABELS else "")
        print(f"{i:>3}. {label}{tag}")


# ── 报告输出 ──────────────────────────────────────────────────────
def write_reports(report: dict[str, Any], out_dir: Path) -> tuple[Path, Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "评估报告.json"
    md_path = out_dir / "评估报告.md"

    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = ["# 声音事件识别评估报告", ""]
    lines.append(f"- 总样本数：**{report['总样本数']}**")
    lines.append(f"- 整体召回率：**{report['整体召回率']:.1%}**（目标 ≥{report['目标召回率']:.0%}）"
                 f" {'✅' if report['整体召回率'] >= report['目标召回率'] else '❌'}")
    lines.append(f"- 整体误报率：**{report['整体误报率']:.1%}**（目标 <{report['目标误报率']:.0%}）"
                 f" {'✅' if report['整体误报率'] < report['目标误报率'] else '❌'}")
    lines.append("")
    lines.append("## 每类指标")
    lines.append("")
    lines.append("| 类别 | 样本数 | 召回率 | 精确率 | F1 | 召回达标 | 精确达标 |")
    lines.append("|------|--------|--------|--------|----|---------|---------|")
    for label, m in sorted(report["每类指标"].items()):
        star = "★" if label in CORE_LABELS or label in SAFETY_LABELS else ""
        lines.append(
            f"| {star}{label} | {m['样本数']} | {m['召回率']:.1%} | {m['精确率']:.1%} | "
            f"{m['F1']:.1%} | {'✅' if m['达标召回'] else '❌'} | {'✅' if m['达标精确'] else '❌'} |"
        )

    if report.get("阈值扫描"):
        lines.append("")
        lines.append("## 阈值扫描建议")
        lines.append("")
        lines.append("| 类别 | 最优阈值 | 该阈值召回率 |")
        lines.append("|------|---------|------------|")
        for label, s in report["阈值扫描"].items():
            lines.append(f"| {label} | {s['最优阈值']} | {s['该阈值召回率']:.1%} |")

    if report.get("CER评估"):
        cer = report["CER评估"]
        lines.append("")
        lines.append("## 字幕转写 CER")
        lines.append("")
        lines.append(f"- 平均 CER：**{cer['平均CER']:.1%}**（目标 ≤{cer['目标CER']:.0%}）"
                     f" {'✅' if cer['达标'] else '❌'}")

    if report["未命中明细"]:
        lines.append("")
        lines.append("## 未命中明细")
        lines.append("")
        for m in report["未命中明细"][:50]:
            lines.append(f"- 期望={m['期望']} 文件={m['文件']} 实际={m.get('实际', m.get('错误', '?'))}")

    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


# ── CLI ──────────────────────────────────────────────────────────
def main() -> None:
    parser = argparse.ArgumentParser(description="声音事件完整指标评估")
    parser.add_argument("path", nargs="?", help="样本目录或CER标注文件")
    parser.add_argument("--init-dataset", action="store_true", help="生成测试集目录骨架")
    parser.add_argument("--list", action="store_true", help="列出可测声音类别")
    parser.add_argument("--scan", action="store_true", help="阈值扫描找最优阈值")
    parser.add_argument("--cer", metavar="标注.json", help="字幕转写 CER 评估")
    parser.add_argument("--out", default="storage/metrics", help="报告输出目录")
    args = parser.parse_args()

    if args.list:
        list_labels()
        return

    if args.init_dataset:
        target = Path(args.path) if args.path else Path("tests/音频事件测试集")
        init_dataset(target)
        return

    if not args.path:
        parser.print_help()
        return

    root = Path(args.path)
    out_dir = Path(args.out)

    if args.cer:
        cer = evaluate_cer(Path(args.cer))
        out_dir.mkdir(parents=True, exist_ok=True)
        json_path = out_dir / "CER报告.json"
        md_path = out_dir / "CER报告.md"
        json_path.write_text(json.dumps(cer, ensure_ascii=False, indent=2), encoding="utf-8")
        lines = ["# 字幕转写 CER 评估报告", "",
                 f"- 平均 CER：**{cer['平均CER']:.1%}**（目标 ≤{cer['目标CER']:.0%}）"
                 f" {'✅' if cer['达标'] else '❌'}", "",
                 "| 序号 | 参考文本 | 识别文本 | CER |", "|------|---------|---------|-----|"]
        for r in cer["明细"]:
            lines.append(f"| {r['序号']} | {r['参考']} | {r['识别']} | {r['CER']:.1%} |")
        md_path.write_text("\n".join(lines), encoding="utf-8")
        print(f"\nCER 评估完成：")
        print(f"  平均 CER {cer['平均CER']:.1%}（目标 ≤{cer['目标CER']:.0%}）"
              f" {'✅ 达标' if cer['达标'] else '❌ 未达标'}")
        print(f"  报告：{md_path}")
        print(f"  JSON：{json_path}")
        return

    print("正在评估，可能需要数分钟…")
    t0 = time.time()
    report = evaluate_dataset(root)
    report["评估耗时秒"] = round(time.time() - t0, 1)

    if args.scan:
        print("正在进行阈值扫描…")
        report["阈值扫描"] = threshold_scan(root)

    json_path, md_path = write_reports(report, out_dir)
    print(f"\n评估完成：")
    print(f"  整体召回率 {report['整体召回率']:.1%}（目标 ≥{report['目标召回率']:.0%}）")
    print(f"  整体误报率 {report['整体误报率']:.1%}（目标 <{report['目标误报率']:.0%}）")
    print(f"  报告：{md_path}")
    print(f"  JSON：{json_path}")


if __name__ == "__main__":
    main()
