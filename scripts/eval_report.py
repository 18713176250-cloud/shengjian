"""声见量化评测：字幕 CER、声音事件 P/R 与时间偏差、任务耗时/成功率。

用法：
    .venv\\Scripts\\python.exe scripts\\eval_report.py

输出：
    storage/evaluation/report.json
    storage/evaluation/report.md
"""

import json
import re
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import config, database  # noqa: E402


def norm(text: str) -> str:
    return re.sub(r"[^0-9a-z\u4e00-\u9fff]", "", text.lower())


def levenshtein(a: str, b: str) -> int:
    if not a:
        return len(b)
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(
                min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb))
            )
        previous = current
    return previous[-1]


def cer(reference: str, hypothesis: str) -> float:
    ref = norm(reference)
    if not ref:
        return 0.0
    return levenshtein(ref, norm(hypothesis)) / len(ref)


def overlap(a_start: int, a_end: int, b_start: int, b_end: int) -> int:
    return max(0, min(a_end, b_end) - max(a_start, b_start))


def match_events(truth: list[dict], system: list[dict]) -> dict:
    if not truth:
        return {
            "truth": 0,
            "system": len(system),
            "tp": 0,
            "fp": len(system),
            "fn": 0,
            "precision": None,
            "recall": None,
            "median_start_offset_ms": None,
        }
    used: set[int] = set()
    offsets: list[int] = []
    hits = 0
    for item in truth:
        best_index = -1
        best_overlap = 0
        for index, candidate in enumerate(system):
            if index in used:
                continue
            if candidate.get("kind") != item.get("kind"):
                continue
            value = overlap(
                int(item["start_ms"]),
                int(item["end_ms"]),
                int(candidate["start_ms"]),
                int(candidate["end_ms"]),
            )
            if value > best_overlap:
                best_overlap = value
                best_index = index
        if best_index >= 0 and best_overlap > 0:
            used.add(best_index)
            hits += 1
            offsets.append(
                abs(int(system[best_index]["start_ms"]) - int(item["start_ms"]))
            )
    precision = hits / len(system) if system else 0.0
    recall = hits / len(truth) if truth else 0.0
    offset = int(sorted(offsets)[len(offsets) // 2]) if offsets else None
    return {
        "truth": len(truth),
        "system": len(system),
        "tp": hits,
        "fp": len(system) - hits,
        "fn": len(truth) - hits,
        "precision": round(precision, 4),
        "recall": round(recall, 4),
        "median_start_offset_ms": offset,
    }


def pick_asr_project(name: str, projects: list[dict]) -> dict | None:
    """ASR 基线取最早的项目（早于歌词库，代表 SIS 原始识别）。"""
    candidates = sorted(
        [item for item in projects if item["original_filename"] == name],
        key=lambda item: item.get("created_at") or "",
    )
    for item in candidates:
        if database.list_segments(item["id"]):
            return item
    return candidates[0] if candidates else None


def pick_pipeline_project(name: str, projects: list[dict]) -> dict | None:
    """发布管线取最新、且有编辑后字幕工程的项目。"""
    candidates = [item for item in projects if item["original_filename"] == name]
    with_project = []
    for item in candidates:
        data = database.get_subtitle_project(item["id"])
        if data and (data.get("cues") or []):
            with_project.append((item, data))
    if with_project:
        with_project.sort(key=lambda pair: pair[0].get("updated_at") or "")
        return with_project[-1][0]
    return candidates[-1] if candidates else None


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    truth_path = ROOT / "evaluation" / "ground_truth.json"
    if not truth_path.is_file():
        print(f"缺少标准答案：{truth_path}")
        return 1
    ground = json.loads(truth_path.read_text(encoding="utf-8"))

    connection = sqlite3.connect(config.DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    projects = [dict(row) for row in connection.execute("SELECT * FROM projects")]
    connection.close()

    report_videos: list[dict] = []
    total_ref = total_asr = total_pipe = 0
    for video in ground["videos"]:
        asr_project = pick_asr_project(video["name"], projects)
        if asr_project is None:
            report_videos.append({"name": video["name"], "missing": True})
            continue
        pipeline_project = pick_pipeline_project(video["name"], projects) or asr_project
        asr_id = asr_project["id"]
        pipeline_id = pipeline_project["id"]
        segments = database.list_segments(asr_id)
        asr_text = "".join(str(item.get("text", "")) for item in segments)
        data = database.get_subtitle_project(pipeline_id) or {}
        pipeline_text = "".join(
            str(cue.get("text", ""))
            for cue in (data.get("cues") or [])
            if cue.get("type") != "event"
        )
        asr_cer = cer(video["reference_text"], asr_text)
        pipeline_cer = cer(video["reference_text"], pipeline_text)
        total_ref += len(norm(video["reference_text"]))
        total_asr += asr_cer * len(norm(video["reference_text"]))
        total_pipe += pipeline_cer * len(norm(video["reference_text"]))
        event_metric = match_events(
            video.get("events") or [], database.list_events(asr_id)
        )
        report_videos.append(
            {
                "name": video["name"],
                "type": video.get("type"),
                "asr_project_id": asr_id,
                "pipeline_project_id": pipeline_id,
                "reference_chars": len(norm(video["reference_text"])),
                "asr_cer": round(asr_cer, 4),
                "pipeline_cer": round(pipeline_cer, 4),
                "events": event_metric,
            }
        )
        precision = event_metric["precision"]
        recall = event_metric["recall"]
        p_text = "—" if precision is None else f"{precision*100:.0f}%"
        r_text = "—" if recall is None else f"{recall*100:.0f}%"
        print(
            f"{video['name']}: ASR CER={asr_cer*100:.1f}%  "
            f"发布管线 CER={pipeline_cer*100:.1f}%  "
            f"事件 P/R={p_text}/{r_text}"
        )

    connection = sqlite3.connect(config.DATABASE_PATH)
    connection.row_factory = sqlite3.Row
    task_stats: dict[str, dict] = {}
    for row in connection.execute(
        "SELECT task_type,status,created_at,started_at,finished_at FROM tasks"
    ):
        item = task_stats.setdefault(
            row["task_type"], {"total": 0, "succeeded": 0, "durations": []}
        )
        item["total"] += 1
        if row["status"] == "succeeded":
            item["succeeded"] += 1
            try:
                start = datetime.fromisoformat(row["started_at"] or row["created_at"])
                end = datetime.fromisoformat(row["finished_at"])
                item["durations"].append((end - start).total_seconds())
            except Exception:
                pass
    connection.close()
    tasks = {}
    for name, item in task_stats.items():
        durations = sorted(item["durations"])
        tasks[name] = {
            "total": item["total"],
            "succeeded": item["succeeded"],
            "success_rate": round(item["succeeded"] / item["total"], 4)
            if item["total"]
            else 0,
            "median_seconds": round(durations[len(durations) // 2], 2)
            if durations
            else None,
        }

    overall = {
        "asr_cer": round(total_asr / total_ref, 4) if total_ref else None,
        "pipelines_cer": round(total_pipe / total_ref, 4) if total_ref else None,
        "videos": len(report_videos),
    }
    result = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall": overall,
        "videos": report_videos,
        "tasks": tasks,
    }
    out_dir = Path("storage/evaluation")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    lines = [
        "# 声见量化评测报告",
        "",
        f"- 生成时间：{result['generated_at']}",
        f"- 总体 ASR CER：{(overall['asr_cer'] or 0) * 100:.1f}%",
        f"- 总体发布管线 CER：{(overall['pipelines_cer'] or 0) * 100:.1f}%",
        "",
        "| 视频 | ASR CER | 发布管线 CER | 事件 P | 事件 R | 时间偏差(ms) |",
        "|---|---|---|---|---|---|",
    ]
    for item in report_videos:
        if item.get("missing"):
            lines.append(f"| {item['name']} | 缺项目 | | | | |")
            continue
        events = item["events"]
        precision = events["precision"]
        recall = events["recall"]
        p_text = "—" if precision is None else f"{precision*100:.0f}%"
        r_text = "—" if recall is None else f"{recall*100:.0f}%"
        offset = events["median_start_offset_ms"]
        offset_text = "—" if offset is None else str(offset)
        lines.append(
            f"| {item['name']} | {item['asr_cer']*100:.1f}% | "
            f"{item['pipeline_cer']*100:.1f}% | {p_text} | "
            f"{r_text} | {offset_text} |"
        )
    lines += ["", "## 任务耗时/成功率", ""]
    for name, item in tasks.items():
        lines.append(
            f"- {name}: 成功 {item['succeeded']}/{item['total']}，"
            f"成功率 {item['success_rate']*100:.0f}%，中位耗时 {item['median_seconds']}s"
        )
    (out_dir / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("报告已写入 storage/evaluation/report.json / report.md")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())