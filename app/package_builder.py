from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from typing import Any

from app.config import PACKAGE_DIR, STATIC_DIR
from app.subtitle_project import THEMES


def build_package(
    project_id: str,
    project: dict[str, Any],
    data: dict[str, Any],
    emotion: dict[str, Any],
    chapters: list[dict[str, Any]],
    video_path: Path,
    subtitle_video_path: Path | None = None,
) -> tuple[Path, Path]:
    destination = PACKAGE_DIR / project_id
    if destination.exists():
        shutil.rmtree(destination)
    destination.mkdir(parents=True, exist_ok=True)
    video_name = "原片.mp4"
    shutil.copy2(video_path, destination / video_name)

    # 额外提供烧了字幕的成片（供直接播放/分享）
    has_subtitle_video = False
    if subtitle_video_path and Path(subtitle_video_path).is_file():
        shutil.copy2(subtitle_video_path, destination / "声见成片.mp4")
        has_subtitle_video = True

    payload = {
        "title": project.get("original_filename") or "声见放映包",
        "duration_ms": int(float(project.get("duration_seconds") or 0) * 1000),
        "canvas": data.get("canvas") or {"width": 1920, "height": 1080, "fps": 30},
        "cues": data.get("cues") or [],
        "theme": data.get("theme") or "cinema",
        "default_style": data.get("default_style") or {},
        "kind_styles": data.get("kind_styles") or {},
        "themes": THEMES,
        "emotion": {
            **(data.get("emotion") or {}),
            "points": emotion.get("points") or [],
        },
        "chapters": chapters,
        "video": video_name,
        "has_subtitle_video": has_subtitle_video,
    }
    template = (STATIC_DIR / "player_template.html").read_text(encoding="utf-8")
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = template.replace("__SHENGJIAN_DATA__", encoded)
    (destination / "index.html").write_text(html, encoding="utf-8")

    zip_path = PACKAGE_DIR / f"{project_id}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(destination / "index.html", "index.html")
        archive.write(destination / video_name, video_name)
        if has_subtitle_video:
            archive.write(destination / "声见成片.mp4", "声见成片.mp4")
    return zip_path, destination