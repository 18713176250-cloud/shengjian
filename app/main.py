import asyncio
import base64
import io
import json
import logging
import re
import secrets
import shutil
import socket
import subprocess
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.gzip import GZipMiddleware
from pydantic import BaseModel

from app import (
    audio_events,
    cloud,
    database,
    emotion,
    package_builder,
    singing,
    speaker_diarize,
    subtitle_project,
    transcript,
)
from app.config import (
    APP_HOST,
    APP_DEMO_PASSWORD,
    APP_DEMO_USERNAME,
    APP_ENV,
    APP_PORT,
    APP_STORAGE_MODE,
    AUDIO_DIR,
    EMOTION_DIR,
    FFMPEG_PATH,
    FFPROBE_PATH,
    MAX_DURATION_SECONDS,
    MAX_FILE_BYTES,
    PACKAGE_DIR,
    PUBLIC_BASE_URL,
    RENDER_DIR,
    OBS_AUDIO_PREFIX,
    OBS_PRESIGN_EXPIRE_SECONDS,
    OBS_VIDEO_PREFIX,
    STATIC_DIR,
    VIDEO_DIR,
    resolve_yamnet_model_dir,
)
from app.media import MediaError, extract_audio, probe_media

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)
extraction_lock = None
transcription_lock = None
event_detection_lock = None
render_lock = None

VIDEO_KEY_PATTERN = re.compile(
    rf"^{re.escape(OBS_VIDEO_PREFIX)}/[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}\.mp4$"
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global extraction_lock, transcription_lock, event_detection_lock, render_lock

    if bool(APP_DEMO_USERNAME) != bool(APP_DEMO_PASSWORD):
        raise RuntimeError("APP_DEMO_USERNAME 和 APP_DEMO_PASSWORD 必须同时设置。")
    if APP_ENV == "production" and not APP_DEMO_USERNAME:
        raise RuntimeError("生产环境必须设置 APP_DEMO_USERNAME 和 APP_DEMO_PASSWORD。")
    if APP_ENV == "production" and len(APP_DEMO_PASSWORD) < 16:
        raise RuntimeError("生产环境的 APP_DEMO_PASSWORD 至少需要 16 个字符。")
    if APP_STORAGE_MODE not in {"local", "obs"}:
        raise RuntimeError("APP_STORAGE_MODE 只支持 local 或 obs。")
    if APP_STORAGE_MODE == "obs" and not cloud.is_cloud_configured():
        raise RuntimeError(
            "APP_STORAGE_MODE=obs 时必须配置 HUAWEI_AK、HUAWEI_SK、HUAWEI_PROJECT_ID 和 OBS_BUCKET。"
        )

    extraction_lock = asyncio.Lock()
    transcription_lock = asyncio.Lock()
    event_detection_lock = asyncio.Lock()
    render_lock = asyncio.Lock()
    database.init_db()
    interrupted = database.recover_interrupted_tasks()
    if interrupted:
        logger.warning("已将 %s 个中断任务标记为失败", interrupted)
    logger.info(
        "声见服务已启动（数据库后端：%s，存储模式：%s）",
        database.APP_DB_BACKEND,
        APP_STORAGE_MODE,
    )
    yield


app = FastAPI(title="声见", version="0.1.0", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1024)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.middleware("http")
async def require_demo_auth(request, call_next):
    if not APP_DEMO_USERNAME and not APP_DEMO_PASSWORD:
        return await call_next(request)
    if request.url.path == "/api/health":
        return await call_next(request)

    scheme, separator, encoded_credentials = request.headers.get(
        "authorization", ""
    ).partition(" ")
    if separator and scheme.lower() == "basic":
        try:
            decoded = base64.b64decode(encoded_credentials, validate=True).decode("utf-8")
            username, password = decoded.split(":", 1)
        except (ValueError, UnicodeDecodeError):
            username = password = ""
        username_matches = secrets.compare_digest(
            username.encode("utf-8"), APP_DEMO_USERNAME.encode("utf-8")
        )
        password_matches = secrets.compare_digest(
            password.encode("utf-8"), APP_DEMO_PASSWORD.encode("utf-8")
        )
        if username_matches and password_matches:
            return await call_next(request)

    return Response(
        status_code=401,
        headers={"WWW-Authenticate": 'Basic realm="Shengjian Demo", charset="UTF-8"'},
    )


def is_obs_storage() -> bool:
    return APP_STORAGE_MODE == "obs"


def find_executable(configured_path: str) -> bool:
    return Path(configured_path).is_file() or shutil.which(configured_path) is not None


def get_project_or_404(project_id: str) -> dict:
    project = database.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="未找到该项目，它可能已被移除。")
    return project


def invalidate_rendered_video(project_id: str) -> None:
    targets = [
        RENDER_DIR / f"{project_id}.mp4",
        RENDER_DIR / f"{project_id}-cinema.mp4",
        RENDER_DIR / f"{project_id}-vertical.mp4",
        RENDER_DIR / f"{project_id}-subtitle-only.mp4",
    ]
    for path in targets:
        if path.exists():
            try:
                path.unlink()
            except OSError:
                logger.warning("无法删除过期导出文件：%s", path)
    package_zip = PACKAGE_DIR / f"{project_id}.zip"
    if package_zip.exists():
        try:
            package_zip.unlink()
        except OSError:
            logger.warning("无法删除过期放映包：%s", package_zip)
    package_dir = PACKAGE_DIR / project_id
    if package_dir.exists():
        shutil.rmtree(package_dir, ignore_errors=True)


EXPORT_VARIANTS = {
    "cinema": {
        "task_type": "render_cinema",
        "suffix": "-cinema.mp4",
        "label": "影院版",
    },
    "vertical": {
        "task_type": "render_vertical",
        "suffix": "-vertical.mp4",
        "label": "竖屏传播版",
    },
    "subtitle_only": {
        "task_type": "render_subtitle_only",
        "suffix": "-subtitle-only.mp4",
        "label": "纯字幕版",
    },
    "package": {
        "task_type": "export_package",
        "suffix": ".zip",
        "label": "无障碍放映包",
    },
}


def export_path(project_id: str, variant: str) -> Path:
    info = EXPORT_VARIANTS.get(variant)
    if info is None:
        raise HTTPException(status_code=404, detail="未知的导出类型。")
    if variant == "package":
        return PACKAGE_DIR / f"{project_id}.zip"
    return RENDER_DIR / f"{project_id}{info['suffix']}"


def get_or_build_subtitle_project(project_id: str) -> dict:
    data = database.get_subtitle_project(project_id)
    if data is not None:
        upgraded = subtitle_project.upgrade_subtitle_project(data)
        if upgraded is not data:
            database.save_subtitle_project(project_id, upgraded)
        return upgraded
    project = get_project_or_404(project_id)
    data = subtitle_project.build_subtitle_project(
        project,
        database.list_segments(project_id),
        database.list_events(project_id),
        database.list_lexicon(),
    )
    database.save_subtitle_project(project_id, data)
    return data


def sync_project_cue(project_id: str, source_id: str, **fields) -> None:
    data = database.get_subtitle_project(project_id)
    if not data:
        return
    changed = False
    for cue in data.get("cues") or []:
        if cue.get("source_id") != source_id:
            continue
        cue.update(fields)
        changed = True
    if changed:
        database.save_subtitle_project(project_id, data)


def serialize_project(project: dict) -> dict:
    result = dict(project)
    audio_filename = result.get("audio_filename")
    if is_obs_storage():
        has_audio = bool(audio_filename)
    else:
        has_audio = bool(audio_filename) and (AUDIO_DIR / audio_filename).is_file()
    result["has_audio"] = has_audio
    result["video_url"] = f"/api/projects/{result['id']}/video"
    result["audio_url"] = (
        f"/api/projects/{result['id']}/audio" if has_audio else None
    )
    result["audio_download_url"] = (
        f"/api/projects/{result['id']}/audio/download" if has_audio else None
    )
    result["latest_audio_task"] = database.get_latest_task(
        result["id"], "extract_audio"
    )
    segments = database.list_segments(result["id"])
    result["segment_count"] = len(segments)
    result["has_segments"] = len(segments) > 0
    result["latest_transcription_task"] = database.get_latest_task(
        result["id"], "transcribe"
    )
    result["subtitles_url"] = f"/api/projects/{result['id']}/subtitles.srt"
    result["events_url"] = f"/api/projects/{result['id']}/events"
    result["latest_event_task"] = database.get_latest_task(
        result["id"], "detect_events"
    )
    events = database.list_events(result["id"])
    result["event_count"] = len(events)
    result["has_events"] = len(events) > 0
    subtitle_data = database.get_subtitle_project(result["id"])
    if subtitle_data and subtitle_data.get("cues"):
        subtitle_items = subtitle_project.project_cues_to_items(subtitle_data)
    else:
        subtitle_items = transcript.build_subtitle_items(segments, events)
    result["subtitle_item_count"] = len(subtitle_items)
    result["has_subtitle_items"] = len(subtitle_items) > 0
    render_path = RENDER_DIR / f"{result['id']}.mp4"
    cinema_path = RENDER_DIR / f"{result['id']}-cinema.mp4"
    result["render_available"] = cinema_path.is_file() or render_path.is_file()
    result["rendered_video_url"] = (
        f"/api/projects/{result['id']}/video-with-subtitles"
        if result["render_available"]
        else None
    )
    result["latest_render_task"] = database.get_latest_task(
        result["id"], "render_video"
    )
    result["editor_url"] = f"/projects/{result['id']}/editor"
    exports = {}
    for variant, info in EXPORT_VARIANTS.items():
        path = export_path(result["id"], variant)
        exports[variant] = {
            "label": info["label"],
            "available": path.is_file(),
            "url": (
                f"/api/projects/{result['id']}/export/{variant}/download"
                if path.is_file()
                else None
            ),
            "latest_task": database.get_latest_task(result["id"], info["task_type"]),
        }
    result["exports"] = exports
    result["package_available"] = exports["package"]["available"]
    result["cloud_configured"] = cloud.is_cloud_configured()
    return result


async def save_upload_limited(upload: UploadFile, destination: Path) -> int:
    size = 0
    with destination.open("wb") as output:
        while chunk := await upload.read(1024 * 1024):
            size += len(chunk)
            if size > MAX_FILE_BYTES:
                raise MediaError("视频大小超过 100 MB 限制，请压缩后重新上传。", 413)
            output.write(chunk)
    if size == 0:
        raise MediaError("上传的文件为空，请选择有效的 MP4 视频。")
    return size


def clean_object_key(object_key: str) -> str:
    if not VIDEO_KEY_PATTERN.match(object_key):
        raise HTTPException(
            status_code=400,
            detail="无效的文件标识，请重新上传。",
        )
    return object_key.split("/", 1)[1]


async def run_audio_extraction(task_id: str, project_id: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("后台任务找不到项目：%s", project_id)
        return
    audio_filename = f"{uuid.uuid4()}.wav"
    database.set_task_running(task_id)
    logger.info("音频任务开始运行：%s", task_id)
    try:
        if is_obs_storage():
            with tempfile.TemporaryDirectory() as tmp:
                video_local = Path(tmp) / "input.mp4"
                audio_local = Path(tmp) / audio_filename
                await asyncio.to_thread(
                    cloud.download_object,
                    f"{OBS_VIDEO_PREFIX}/{project['video_filename']}",
                    video_local,
                )
                await extract_audio(video_local, audio_local)
                await asyncio.to_thread(
                    cloud.upload_file, audio_local, f"{OBS_AUDIO_PREFIX}/{audio_filename}", "audio/wav"
                )
        else:
            await extract_audio(
                VIDEO_DIR / project["video_filename"], AUDIO_DIR / audio_filename
            )
        database.complete_audio_task(task_id, project_id, audio_filename)
        database.replace_segments(project_id, [])
        database.replace_events(project_id, [])
        invalidate_rendered_video(project_id)
        database.delete_subtitle_project(project_id)
        logger.info("音频任务成功：%s", task_id)
    except MediaError as error:
        logger.error("音频任务失败：%s，%s", task_id, error.message)
        database.fail_task(task_id, project_id, error.message)
    except cloud.CloudError as error:
        logger.error("音频任务失败：%s，%s", task_id, error.message)
        database.fail_task(task_id, project_id, error.message)
    except Exception:
        logger.exception("音频任务出现未预期错误：%s", task_id)
        database.fail_task(task_id, project_id, "音频提取失败，请稍后重试。")


class SegmentUpdate(BaseModel):
    text: str | None = None
    start_ms: int | None = None
    end_ms: int | None = None


class EventUpdate(BaseModel):
    text: str | None = None


class SubtitleProjectPayload(BaseModel):
    data: dict


class LexiconPayload(BaseModel):
    label: str
    replacement: str


def run_event_detection(task_id: str, project_id: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("声音事件任务找不到项目：%s", project_id)
        return
    audio_filename = project.get("audio_filename")
    if not audio_filename or not (AUDIO_DIR / audio_filename).is_file():
        database.fail_event_task(task_id, project_id, "音频尚未提取，请先提取音频。")
        return
    database.set_task_running(task_id)
    logger.info("声音事件任务开始运行：%s", task_id)
    try:
        events = audio_events.detect_events(AUDIO_DIR / audio_filename)
        database.replace_events(project_id, events)
        invalidate_rendered_video(project_id)
        database.delete_subtitle_project(project_id)
        database.complete_event_task(task_id, project_id)
        logger.info("声音事件任务成功：%s，共 %s 条", task_id, len(events))
    except audio_events.EventDetectionError as error:
        logger.error("声音事件任务失败：%s，%s", task_id, error.message)
        database.fail_event_task(task_id, project_id, error.message)
    except Exception:
        logger.exception("声音事件任务出现未预期错误：%s", task_id)
        database.fail_event_task(task_id, project_id, "声音事件识别失败，请稍后重试。")


def run_transcription(task_id: str, project_id: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("转写任务找不到项目：%s", project_id)
        return
    audio_filename = project.get("audio_filename")
    if not audio_filename:
        database.fail_transcription(task_id, project_id, "音频尚未提取，请先提取音频。")
        return
    database.set_task_running(task_id)
    logger.info("转写任务开始运行：%s", task_id)
    try:
        def _transcribe(audio_path: Path) -> list[dict]:
            events = database.list_events(project_id)
            if not events:
                try:
                    events = audio_events.detect_events(audio_path)
                    database.replace_events(project_id, events)
                    logger.info("转写前声音事件识别完成：%s 条", len(events))
                except audio_events.EventDetectionError as error:
                    logger.warning("转写前声音事件识别失败，继续转写：%s", error.message)
                    events = []
            segments = cloud.transcribe_wav(audio_path, project_id)
            segments = transcript.refine_segments(segments, events)
            try:
                segments = singing.enrich_segments(audio_path, segments, events)
            except Exception:
                logger.warning("歌声歌词识别整体失败，保留原字幕", exc_info=True)
            return segments

        if is_obs_storage():
            with tempfile.TemporaryDirectory() as tmp:
                audio_path = Path(tmp) / audio_filename
                asyncio.run(
                    asyncio.to_thread(
                        cloud.download_object,
                        f"{OBS_AUDIO_PREFIX}/{audio_filename}",
                        audio_path,
                    )
                )
                segments = _transcribe(audio_path)
        else:
            segments = _transcribe(AUDIO_DIR / audio_filename)
        database.replace_segments(project_id, segments)
        invalidate_rendered_video(project_id)
        database.delete_subtitle_project(project_id)
        database.complete_transcription(task_id, project_id)
        logger.info("转写任务成功：%s，共 %s 段", task_id, len(segments))
    except cloud.CloudError as error:
        logger.error("转写任务失败：%s，%s", task_id, error.message)
        database.fail_transcription(task_id, project_id, error.message)
    except Exception:
        logger.exception("转写任务出现未预期错误：%s", task_id)
        database.fail_transcription(task_id, project_id, "语音转写失败，请稍后重试。")


async def run_start_pipeline(
    extract_task_id: str | None, transcribe_task_id: str, project_id: str
) -> None:
    """一键流程：没有音频时先提取，随后立即转写；完成后由前端进入编辑器。"""
    import asyncio

    if extract_task_id:
        await run_audio_extraction(extract_task_id, project_id)
        project = database.get_project(project_id)
        audio_filename = project.get("audio_filename") if project else None
        if not audio_filename or not (AUDIO_DIR / audio_filename).is_file():
            database.fail_transcription(
                transcribe_task_id, project_id, "音频提取失败，无法继续转写。"
            )
            return
    await asyncio.to_thread(run_transcription, transcribe_task_id, project_id)


def run_render_video(task_id: str, project_id: str) -> None:
    run_export_variant(task_id, project_id, "cinema")


def run_export_variant(task_id: str, project_id: str, variant: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("导出任务找不到项目：%s", project_id)
        return
    if variant not in EXPORT_VARIANTS:
        database.fail_render_task(task_id, project_id, "未知的导出类型。")
        return
    data = get_or_build_subtitle_project(project_id)
    if not (data.get("cues") or []):
        database.fail_render_task(task_id, project_id, "还没有可导出的字幕或声音事件。")
        return
    video_path = VIDEO_DIR / project["video_filename"]
    if not video_path.is_file():
        database.fail_render_task(task_id, project_id, "原视频文件不存在，无法导出。")
        return

    database.set_task_running(task_id)
    output_path = export_path(project_id, variant)
    ass_path = RENDER_DIR / f"{task_id}.ass"
    logger.info("导出任务开始运行：%s (%s)", task_id, variant)
    try:
        if variant == "package":
            wav_path = (
                AUDIO_DIR / project["audio_filename"]
                if project.get("audio_filename")
                else Path("")
            )
            curve = emotion.get_emotion(project_id, wav_path)
            chapters = subtitle_project.build_chapters(
                data, int(float(project["duration_seconds"]) * 1000)
            )
            package_builder.build_package(
                project_id, project, data, curve, chapters, video_path
            )
            database.complete_render_task(task_id, project_id)
            logger.info("放映包任务成功：%s", task_id)
            return

        canvas = data.get("canvas") or {}
        width = int(canvas.get("width") or 1920)
        height = int(canvas.get("height") or 1080)
        font_scale = 1.0
        include_kinds = None
        if variant == "vertical":
            width, height, font_scale = 1080, 1920, 1.35
        elif variant == "subtitle_only":
            include_kinds = {"speech", "singing", "sound"}
        ass_path.write_text(
            subtitle_project.generate_ass(
                data,
                width=width,
                height=height,
                font_scale=font_scale,
                include_kinds=include_kinds,
            ),
            encoding="utf-8",
        )
        if variant == "vertical":
            filter_complex = (
                "[0:v]split=2[v1][v2];"
                "[v1]scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,boxblur=20:5[bg];"
                "[v2]scale=1080:-2[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,subtitles={ass_path.name}[vout]"
            )
            command = [
                FFMPEG_PATH,
                "-y",
                "-i",
                str(video_path),
                "-filter_complex",
                filter_complex,
                "-map",
                "[vout]",
                "-map",
                "0:a?",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "22",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
        else:
            command = [
                FFMPEG_PATH,
                "-y",
                "-i",
                str(video_path),
                "-vf",
                f"subtitles={ass_path.name}",
                "-c:v",
                "libx264",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-movflags",
                "+faststart",
                str(output_path),
            ]
        result = subprocess.run(
            command,
            cwd=str(RENDER_DIR),
            capture_output=True,
            text=True,
            timeout=900,
        )
        if result.returncode != 0:
            raise RuntimeError(result.stderr.strip()[-800:] or "FFmpeg 字幕烧录失败")
        database.complete_render_task(task_id, project_id)
        logger.info("导出任务成功：%s (%s)", task_id, variant)
    except Exception:
        logger.exception("导出任务失败：%s (%s)", task_id, variant)
        database.fail_render_task(task_id, project_id, "导出失败，请稍后重试。")
        if output_path.exists():
            try:
                output_path.unlink()
            except OSError:
                pass
    finally:
        ass_path.unlink(missing_ok=True)


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "ffmpeg_available": find_executable(FFMPEG_PATH),
        "ffprobe_available": find_executable(FFPROBE_PATH),
        "yamnet_available": resolve_yamnet_model_dir() is not None,
        "render_video_available": True,
        "api_version": "0.2.0",
    }


@app.get("/api/themes")
def list_themes() -> dict:
    return {"default": subtitle_project.DEFAULT_THEME, "items": subtitle_project.THEMES}


@app.get("/api/lexicon")
def get_lexicon() -> dict:
    return {"items": database.list_lexicon()}


@app.post("/api/lexicon", status_code=201)
def create_lexicon(payload: LexiconPayload) -> dict:
    label = payload.label.strip()
    replacement = payload.replacement.strip()
    if not label or not replacement:
        raise HTTPException(status_code=400, detail="声音标签和替换文本都不能为空。")
    return database.upsert_lexicon(label, replacement)


@app.delete("/api/lexicon/{lexicon_id}", status_code=204)
def remove_lexicon(lexicon_id: str) -> Response:
    database.delete_lexicon(lexicon_id)
    return Response(status_code=204)


@app.get("/api/config")
def app_config() -> dict:
    return {
        "upload_mode": "obs" if is_obs_storage() else "local",
        "max_file_bytes": MAX_FILE_BYTES,
        "max_duration_seconds": MAX_DURATION_SECONDS,
    }


class PresignUploadRequest(BaseModel):
    filename: str


@app.post("/api/uploads/presign", status_code=201)
def presign_upload(payload: PresignUploadRequest) -> dict:
    if not is_obs_storage():
        raise HTTPException(status_code=400, detail="当前部署未启用 OBS 直传上传。")
    original_filename = (
        (payload.filename or "未命名.mp4").replace("\\", "/").split("/")[-1]
    )
    original_filename = original_filename[:255] or "未命名.mp4"
    if Path(original_filename).suffix.lower() != ".mp4":
        raise HTTPException(status_code=400, detail="第一版仅支持 MP4 视频（.mp4）。")
    object_key = f"{OBS_VIDEO_PREFIX}/{uuid.uuid4()}.mp4"
    upload_url = cloud.presign_put_url(object_key, "video/mp4")
    logger.info("已签发直传地址：%s", object_key)
    return {
        "upload_url": upload_url,
        "object_key": object_key,
        "content_type": "video/mp4",
        "expires_in": OBS_PRESIGN_EXPIRE_SECONDS,
    }


class ConfirmUploadRequest(BaseModel):
    object_key: str
    original_filename: str
    file_size: int = 0


@app.post("/api/uploads/confirm", status_code=201)
async def confirm_upload(payload: ConfirmUploadRequest) -> dict:
    if not is_obs_storage():
        raise HTTPException(status_code=400, detail="当前部署未启用 OBS 直传上传。")
    video_filename = clean_object_key(payload.object_key)
    original_filename = (
        (payload.original_filename or "未命名.mp4").replace("\\", "/").split("/")[-1]
    )
    original_filename = original_filename[:255] or "未命名.mp4"
    if Path(original_filename).suffix.lower() != ".mp4":
        raise HTTPException(status_code=400, detail="第一版仅支持 MP4 视频（.mp4）。")

    logger.info("确认直传完成：%s", payload.object_key)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            local_path = Path(tmp) / video_filename
            await asyncio.to_thread(
                cloud.download_object, payload.object_key, local_path
            )
            file_size = local_path.stat().st_size
            if file_size == 0:
                raise MediaError("上传的文件为空，请选择有效的 MP4 视频。")
            if file_size > MAX_FILE_BYTES:
                raise MediaError("视频大小超过 100 MB 限制，请压缩后重新上传。", 413)
            media_info = await probe_media(local_path)
        project = database.create_project(
            original_filename=original_filename,
            video_filename=video_filename,
            duration_seconds=media_info.duration_seconds,
            width=media_info.width,
            height=media_info.height,
            file_size=file_size,
        )
        logger.info("项目创建成功：%s", project["id"])
        return serialize_project(project)
    except MediaError as error:
        logger.warning("上传校验未通过：%s", error.message)
        raise HTTPException(status_code=error.status_code, detail=error.message) from None
    except cloud.CloudError as error:
        logger.warning("确认直传失败：%s", error.message)
        raise HTTPException(status_code=error.status_code, detail=error.message) from None
    except Exception:
        logger.exception("创建项目失败")
        raise HTTPException(status_code=500, detail="项目创建失败，请稍后重试。") from None


@app.get("/api/projects")
def project_list() -> dict:
    return {"items": [serialize_project(project) for project in database.list_projects()]}


@app.post("/api/projects", status_code=201)
async def create_project(file: UploadFile = File(...)) -> dict:
    original_filename = (file.filename or "未命名.mp4").replace("\\", "/").split("/")[-1]
    original_filename = original_filename[:255] or "未命名.mp4"
    if Path(original_filename).suffix.lower() != ".mp4":
        raise HTTPException(status_code=400, detail="第一版仅支持 MP4 视频（.mp4）。")

    video_filename = f"{uuid.uuid4()}.mp4"
    video_path = VIDEO_DIR / video_filename
    persisted = False
    logger.info("接收上传：%s，保存为 %s", original_filename, video_filename)
    try:
        file_size = await save_upload_limited(file, video_path)
        media_info = await probe_media(video_path)
        project = database.create_project(
            original_filename=original_filename,
            video_filename=video_filename,
            duration_seconds=media_info.duration_seconds,
            width=media_info.width,
            height=media_info.height,
            file_size=file_size,
            fps=media_info.fps,
        )
        persisted = True
        logger.info("项目创建成功：%s", project["id"])
        return serialize_project(project)
    except MediaError as error:
        logger.warning("上传校验未通过：%s", error.message)
        raise HTTPException(status_code=error.status_code, detail=error.message) from None
    except Exception:
        logger.exception("创建项目失败")
        raise HTTPException(status_code=500, detail="项目创建失败，请稍后重试。") from None
    finally:
        await file.close()
        if not persisted:
            video_path.unlink(missing_ok=True)


@app.get("/api/projects/{project_id}")
def project_detail(project_id: str) -> dict:
    return serialize_project(get_project_or_404(project_id))


@app.post("/api/projects/{project_id}/extract-audio", status_code=202)
async def request_audio_extraction(project_id: str, background_tasks: BackgroundTasks) -> dict:
    project = get_project_or_404(project_id)
    if is_obs_storage():
        audio_exists = bool(project.get("audio_filename"))
    else:
        audio_exists = bool(
            project.get("audio_filename")
            and (AUDIO_DIR / project["audio_filename"]).is_file()
        )
    if audio_exists:
        raise HTTPException(status_code=409, detail="音频已提取，可直接播放或下载。")
    async with extraction_lock:
        latest_task = database.get_latest_task(project_id, "extract_audio")
        if latest_task and latest_task["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="音频提取任务正在进行，请稍候。")
        task = database.create_task(project_id, "extract_audio")
        database.set_project_processing(project_id)
    background_tasks.add_task(run_audio_extraction, task["id"], project_id)
    logger.info("音频任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


@app.get("/api/projects/{project_id}/video")
def project_video(project_id: str) -> Response:
    project = get_project_or_404(project_id)
    if is_obs_storage():
        return RedirectResponse(
            cloud.presign_get_url(f"{OBS_VIDEO_PREFIX}/{project['video_filename']}"),
            status_code=302,
        )
    video_path = VIDEO_DIR / project["video_filename"]
    if not video_path.is_file():
        raise HTTPException(status_code=404, detail="视频文件不存在，请重新上传。")
    return FileResponse(video_path, media_type="video/mp4")


@app.get("/api/projects/{project_id}/audio")
def project_audio(project_id: str) -> Response:
    project = get_project_or_404(project_id)
    if not project.get("audio_filename"):
        raise HTTPException(status_code=404, detail="音频尚未提取，请先点击“提取音频”。")
    if is_obs_storage():
        return RedirectResponse(
            cloud.presign_get_url(f"{OBS_AUDIO_PREFIX}/{project['audio_filename']}"),
            status_code=302,
        )
    audio_path = AUDIO_DIR / project["audio_filename"]
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="音频文件不存在，请重新提取。")
    return FileResponse(audio_path, media_type="audio/wav")


@app.get("/api/projects/{project_id}/audio/download")
async def download_project_audio(
    project_id: str, background_tasks: BackgroundTasks
) -> Response:
    project = get_project_or_404(project_id)
    if not project.get("audio_filename"):
        raise HTTPException(status_code=404, detail="音频尚未提取，请先点击“提取音频”。")
    download_name = f"shengjian-{project_id[:8]}.wav"
    if is_obs_storage():
        with tempfile.TemporaryDirectory() as tmp:
            local_path = Path(tmp) / project["audio_filename"]
            await asyncio.to_thread(
                cloud.download_object,
                f"{OBS_AUDIO_PREFIX}/{project['audio_filename']}",
                local_path,
            )
            final_path = Path(tmp) / download_name
            local_path.replace(final_path)
            return FileResponse(
                final_path,
                media_type="audio/wav",
                filename=download_name,
                background=background_tasks,
            )
    audio_path = AUDIO_DIR / project["audio_filename"]
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="音频文件不存在，请重新提取。")
    return FileResponse(
        audio_path,
        media_type="audio/wav",
        filename=download_name,
    )


@app.post("/api/projects/{project_id}/detect-events", status_code=202)
async def request_event_detection(
    project_id: str, background_tasks: BackgroundTasks
) -> dict:
    project = get_project_or_404(project_id)
    audio_filename = project.get("audio_filename")
    if not audio_filename or not (AUDIO_DIR / audio_filename).is_file():
        raise HTTPException(status_code=409, detail="请先提取音频，再识别声音事件。")
    async with event_detection_lock:
        latest_task = database.get_latest_task(project_id, "detect_events")
        if latest_task and latest_task["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="声音事件识别正在进行，请稍候。")
        task = database.create_task(project_id, "detect_events")
    background_tasks.add_task(run_event_detection, task["id"], project_id)
    logger.info("声音事件任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


@app.get("/api/projects/{project_id}/events")
def project_events(project_id: str) -> dict:
    get_project_or_404(project_id)
    return {"items": database.list_events(project_id)}


@app.get("/api/projects/{project_id}/subtitle-items")
def project_subtitle_items(project_id: str) -> dict:
    get_project_or_404(project_id)
    data = database.get_subtitle_project(project_id)
    if data and data.get("cues"):
        return {"items": subtitle_project.project_cues_to_items(data)}
    items = transcript.build_subtitle_items(
        database.list_segments(project_id), database.list_events(project_id)
    )
    return {"items": items}


@app.get("/api/projects/{project_id}/subtitle-project")
def get_subtitle_project(project_id: str) -> dict:
    get_project_or_404(project_id)
    return {"data": get_or_build_subtitle_project(project_id)}


@app.put("/api/projects/{project_id}/subtitle-project")
def save_subtitle_project(project_id: str, payload: SubtitleProjectPayload) -> dict:
    get_project_or_404(project_id)
    data = payload.data
    if not isinstance(data, dict) or not isinstance(data.get("cues"), list):
        raise HTTPException(status_code=400, detail="字幕工程格式无效，缺少 cues。")
    cues = []
    for raw in data["cues"]:
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="字幕条目格式无效。")
        text = str(raw.get("text") or "").strip()
        if not text:
            raise HTTPException(status_code=400, detail="字幕文本不能为空。")
        try:
            start_ms = int(raw.get("start_ms", 0))
            end_ms = int(raw.get("end_ms", 0))
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="字幕时间必须是整数毫秒。") from None
        if start_ms < 0 or end_ms <= start_ms:
            raise HTTPException(status_code=400, detail="字幕结束时间必须大于开始时间。")
        cue = dict(raw)
        cue["text"] = text
        cue["start_ms"] = start_ms
        cue["end_ms"] = end_ms
        cue.setdefault("id", f"cue-{uuid.uuid4()}")
        cue.setdefault("kind", "speech")
        cue.setdefault("type", "speech")
        cue.setdefault("visible", True)
        cue.setdefault("style", {})
        cues.append(cue)
    data["cues"] = cues
    data.setdefault("version", 1)
    database.save_subtitle_project(project_id, data)
    invalidate_rendered_video(project_id)
    return {"data": data}


@app.post("/api/projects/{project_id}/diarize-speakers")
def diarize_speakers(project_id: str) -> dict:
    """基于基频/频谱特征自动预标注说话人（男女声/高低音接近 100%，相似声线可能合并）。"""
    project = get_project_or_404(project_id)
    audio_filename = project.get("audio_filename")
    if not audio_filename or not (AUDIO_DIR / audio_filename).is_file():
        raise HTTPException(status_code=409, detail="请先提取音频，再识别说话人。")
    data = get_or_build_subtitle_project(project_id)
    audio_path = AUDIO_DIR / audio_filename

    def _match_speaker(cue: dict, subs: list[dict]) -> int | None:
        """按 cue 中点找所属子段；落在间隙时取最近子段，保证不漏标。"""
        if not subs:
            return None
        mid = (int(cue.get("start_ms", 0)) + int(cue.get("end_ms", 0))) / 2
        for sub in subs:
            if sub["start_ms"] <= mid < sub["end_ms"]:
                return sub.get("speaker")
        nearest = min(
            subs,
            key=lambda sub: min(abs(mid - sub["start_ms"]), abs(mid - sub["end_ms"])),
        )
        return nearest.get("speaker")

    segments = database.list_segments(project_id)
    if segments:
        seg_input = [
            {"id": s["id"], "start_ms": int(s["start_ms"]), "end_ms": int(s["end_ms"])}
            for s in segments
        ]
        speakers, sub_segs = speaker_diarize.diarize(audio_path, seg_input)
        for cue in data.get("cues", []):
            cue["speaker"] = _match_speaker(cue, sub_segs)
    else:
        cues_input = [
            {"id": cue.get("id"), "start_ms": int(cue["start_ms"]), "end_ms": int(cue["end_ms"])}
            for cue in data.get("cues", [])
            if cue.get("type") != "event"
        ]
        speakers, sub_segs = speaker_diarize.diarize(audio_path, cues_input)
        for cue in data.get("cues", []):
            cue["speaker"] = _match_speaker(cue, sub_segs)

    if speakers:
        data["speakers"] = speakers
        if data.get("speaker_display") in (None, "off"):
            data["speaker_display"] = "auto"
    database.save_subtitle_project(project_id, data)
    invalidate_rendered_video(project_id)
    return {"data": data}


# ⚠️ 临时：验证声音事件映射效果用，项目完成前删除本端点。
@app.post("/api/projects/{project_id}/refresh-events")
def refresh_project_events(project_id: str) -> dict:
    project = get_project_or_404(project_id)
    audio_filename = project.get("audio_filename")
    audio_path = AUDIO_DIR / audio_filename if audio_filename else None
    if audio_path is None or not audio_path.is_file():
        raise HTTPException(status_code=409, detail="音频尚未提取，请先提取音频。")
    try:
        events = audio_events.detect_events(audio_path)
    except audio_events.EventDetectionError as error:
        raise HTTPException(status_code=error.status_code, detail=error.message) from error
    database.replace_events(project_id, events)
    database.delete_subtitle_project(project_id)
    invalidate_rendered_video(project_id)
    data = get_or_build_subtitle_project(project_id)
    logger.info("临时重新识别声音事件：%s，共 %s 条", project_id, len(events))
    return {"event_count": len(events), "data": data}


@app.get("/api/projects/{project_id}/chapters")
def project_chapters(project_id: str) -> dict:
    project = get_project_or_404(project_id)
    data = get_or_build_subtitle_project(project_id)
    chapters = subtitle_project.build_chapters(
        data, int(float(project["duration_seconds"]) * 1000)
    )
    return {"items": chapters}


@app.get("/api/projects/{project_id}/emotion")
def project_emotion(project_id: str) -> dict:
    project = get_project_or_404(project_id)
    audio_filename = project.get("audio_filename")
    if not audio_filename or not (AUDIO_DIR / audio_filename).is_file():
        raise HTTPException(status_code=409, detail="请先提取音频，再生成情绪曲线。")
    return emotion.get_emotion(project_id, AUDIO_DIR / audio_filename)


@app.patch("/api/projects/{project_id}/events/{event_id}")
def update_project_event(
    project_id: str, event_id: str, payload: EventUpdate
) -> dict:
    get_project_or_404(project_id)
    event = database.get_event(project_id, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="未找到该声音事件。")
    text = (payload.text if payload.text is not None else event.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="声音事件文本不能为空。")
    updated = database.update_event_text(project_id, event_id, text)
    sync_project_cue(project_id, event_id, text=text)
    invalidate_rendered_video(project_id)
    return updated


@app.post("/api/projects/{project_id}/render-video", status_code=202)
async def request_render_video(
    project_id: str, background_tasks: BackgroundTasks
) -> dict:
    project = get_project_or_404(project_id)
    data = get_or_build_subtitle_project(project_id)
    if not (data.get("cues") or []):
        raise HTTPException(status_code=409, detail="还没有可导出的字幕或声音事件。")
    async with render_lock:
        latest_task = database.get_latest_task(project_id, "render_video")
        if latest_task and latest_task["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="字幕视频正在导出，请稍候。")
        if not (VIDEO_DIR / project["video_filename"]).is_file():
            raise HTTPException(status_code=409, detail="原视频文件不存在，无法导出。")
        task = database.create_task(project_id, "render_video")
    background_tasks.add_task(run_render_video, task["id"], project_id)
    logger.info("字幕视频任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


@app.post("/api/projects/{project_id}/export/{variant}", status_code=202)
async def request_export_variant(
    project_id: str, variant: str, background_tasks: BackgroundTasks
) -> dict:
    project = get_project_or_404(project_id)
    info = EXPORT_VARIANTS.get(variant)
    if info is None:
        raise HTTPException(status_code=404, detail="未知的导出类型。")
    data = get_or_build_subtitle_project(project_id)
    if not (data.get("cues") or []):
        raise HTTPException(status_code=409, detail="还没有可导出的字幕或声音事件。")
    if not (VIDEO_DIR / project["video_filename"]).is_file():
        raise HTTPException(status_code=409, detail="原视频文件不存在，无法导出。")
    async with render_lock:
        latest_task = database.get_latest_task(project_id, info["task_type"])
        if latest_task and latest_task["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="该版本正在导出，请稍候。")
        task = database.create_task(project_id, info["task_type"])
    background_tasks.add_task(run_export_variant, task["id"], project_id, variant)
    logger.info("导出任务已排队：%s (%s)", task["id"], variant)
    return serialize_project(get_project_or_404(project_id))


@app.get("/api/projects/{project_id}/export/{variant}/download")
def download_export_variant(project_id: str, variant: str) -> FileResponse:
    get_project_or_404(project_id)
    path = export_path(project_id, variant)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="该版本还没有导出。")
    media_type = "application/zip" if variant == "package" else "video/mp4"
    suffix = "zip" if variant == "package" else "mp4"
    return FileResponse(
        path,
        media_type=media_type,
        filename=f"shengjian-{project_id[:8]}-{variant}.{suffix}",
    )


@app.get("/api/projects/{project_id}/video-with-subtitles")
def download_rendered_video(project_id: str) -> FileResponse:
    get_project_or_404(project_id)
    path = RENDER_DIR / f"{project_id}-cinema.mp4"
    if not path.is_file():
        path = RENDER_DIR / f"{project_id}.mp4"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="还没有导出字幕视频。")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"shengjian-{project_id[:8]}-subtitled.mp4",
    )


def _guess_lan_host() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("8.8.8.8", 80))
            return probe.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def _share_base(request: Request) -> str:
    if PUBLIC_BASE_URL:
        return PUBLIC_BASE_URL
    host = request.url.hostname or "127.0.0.1"
    if host in {"127.0.0.1", "localhost", "0.0.0.0", "::1"}:
        host = _guess_lan_host()
    port = request.url.port or APP_PORT
    return f"http://{host}:{port}"


def _make_qr_svg(text: str) -> str | None:
    try:
        import qrcode
        import qrcode.image.svg
    except ImportError:
        logger.warning("未安装 qrcode，分享页仅提供链接")
        return None
    image = qrcode.make(text, image_factory=qrcode.image.svg.SvgPathImage)
    buffer = io.BytesIO()
    image.save(buffer)
    return buffer.getvalue().decode("utf-8")


@app.get("/watch/{project_id}")
def watch_project(project_id: str) -> HTMLResponse:
    """在线放映页：仅观赏/分享，不需要下载放映包。"""
    project = get_project_or_404(project_id)
    data = get_or_build_subtitle_project(project_id)
    emotion_data = {"points": []}
    audio_filename = project.get("audio_filename")
    if audio_filename and (AUDIO_DIR / audio_filename).is_file():
        try:
            emotion_data = emotion.get_emotion(project_id, AUDIO_DIR / audio_filename)
        except Exception:
            logger.warning("在线放映情绪曲线生成失败", exc_info=True)
    chapters = subtitle_project.build_chapters(
        data, int(float(project["duration_seconds"]) * 1000)
    )
    payload = {
        "title": project.get("original_filename") or "声见放映",
        "duration_ms": int(float(project.get("duration_seconds") or 0) * 1000),
        "canvas": data.get("canvas") or {"width": 1920, "height": 1080, "fps": 30},
        "cues": data.get("cues") or [],
        "theme": data.get("theme") or "cinema",
        "default_style": data.get("default_style") or {},
        "kind_styles": data.get("kind_styles") or {},
        "themes": subtitle_project.THEMES,
        "speakers": data.get("speakers") or [],
        "speaker_display": data.get("speaker_display") or "auto",
        "emotion": {
            **(data.get("emotion") or {}),
            "points": emotion_data.get("points") or [],
        },
        "chapters": chapters,
        "video": f"/api/projects/{project_id}/video",
    }
    template = (STATIC_DIR / "player_template.html").read_text(encoding="utf-8")
    encoded = json.dumps(payload, ensure_ascii=False).replace("</", "<\\/")
    html = template.replace("__SHENGJIAN_DATA__", encoded)
    return HTMLResponse(html)


@app.get("/api/projects/{project_id}/share")
def share_project(project_id: str, request: Request) -> dict:
    """返回在线观看链接与二维码（SVG），供他人扫码观赏。"""
    get_project_or_404(project_id)
    url = f"{_share_base(request)}/watch/{project_id}"
    return {"url": url, "qr_svg": _make_qr_svg(url)}


@app.post("/api/projects/{project_id}/start", status_code=202)
async def start_project_pipeline(
    project_id: str, background_tasks: BackgroundTasks
) -> dict:
    """项目页唯一入口：必要时先提取音频，再自动转写。"""
    project = get_project_or_404(project_id)
    if database.list_segments(project_id) or project.get("status") == "transcribed":
        return serialize_project(project)
    if not cloud.is_cloud_configured():
        raise HTTPException(
            status_code=503,
            detail="华为云 SIS/OBS 未配置，请检查 .env 中的 AK、SK、项目 ID 和桶名。",
        )

    audio_filename = project.get("audio_filename")
    has_audio = bool(audio_filename) and (AUDIO_DIR / audio_filename).is_file()
    async with transcription_lock:
        latest_task = database.get_latest_task(project_id, "transcribe")
        if latest_task and latest_task["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="转写任务正在进行，请稍候。")
        extract_task = None
        if not has_audio:
            async with extraction_lock:
                latest_extract = database.get_latest_task(project_id, "extract_audio")
                if latest_extract and latest_extract["status"] in {"queued", "running"}:
                    raise HTTPException(status_code=409, detail="音频提取正在进行，请稍候。")
                extract_task = database.create_task(project_id, "extract_audio")
                database.set_project_processing(project_id)
        transcribe_task = database.create_task(project_id, "transcribe")
        database.set_project_transcribing(project_id)
    background_tasks.add_task(
        run_start_pipeline,
        extract_task["id"] if extract_task else None,
        transcribe_task["id"],
        project_id,
    )
    logger.info(
        "一键流程已排队：提取 %s，转写 %s",
        extract_task["id"] if extract_task else "复用已有音频",
        transcribe_task["id"],
    )
    return serialize_project(get_project_or_404(project_id))


@app.post("/api/projects/{project_id}/transcribe", status_code=202)
async def request_transcription(project_id: str, background_tasks: BackgroundTasks) -> dict:
    project = get_project_or_404(project_id)
    audio_filename = project.get("audio_filename")
    if is_obs_storage():
        audio_exists = bool(audio_filename)
    else:
        audio_exists = bool(audio_filename and (AUDIO_DIR / audio_filename).is_file())
    if not audio_exists:
        raise HTTPException(status_code=409, detail="请先提取音频，再进行语音转写。")
    if not cloud.is_cloud_configured():
        raise HTTPException(
            status_code=503,
            detail="华为云 SIS/OBS 未配置，请检查 .env 中的 AK、SK、项目 ID 和桶名。",
        )
    async with transcription_lock:
        latest_task = database.get_latest_task(project_id, "transcribe")
        if latest_task and latest_task["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="转写任务正在进行，请稍候。")
        task = database.create_task(project_id, "transcribe")
        database.set_project_transcribing(project_id)
    background_tasks.add_task(run_transcription, task["id"], project_id)
    logger.info("转写任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


@app.get("/api/projects/{project_id}/segments")
def project_segments(project_id: str) -> dict:
    get_project_or_404(project_id)
    return {"items": database.list_segments(project_id)}


@app.patch("/api/projects/{project_id}/segments/{segment_id}")
def update_project_segment(project_id: str, segment_id: str, payload: SegmentUpdate) -> dict:
    get_project_or_404(project_id)
    segment = database.get_segment(project_id, segment_id)
    if segment is None:
        raise HTTPException(status_code=404, detail="未找到该字幕片段。")
    text = (payload.text if payload.text is not None else segment["text"]).strip()
    if not text:
        raise HTTPException(status_code=400, detail="字幕文本不能为空。")
    start_ms = payload.start_ms if payload.start_ms is not None else segment["start_ms"]
    end_ms = payload.end_ms if payload.end_ms is not None else segment["end_ms"]
    if start_ms < 0 or end_ms <= start_ms:
        raise HTTPException(status_code=400, detail="时间范围无效，结束时间必须大于开始时间。")
    updated = database.update_segment(project_id, segment_id, text, start_ms, end_ms)
    sync_project_cue(
        project_id,
        segment_id,
        text=text,
        start_ms=start_ms,
        end_ms=end_ms,
        kind="singing" if text.strip().startswith("♪") else "speech",
    )
    invalidate_rendered_video(project_id)
    return updated


def format_srt_timestamp(milliseconds: int) -> str:
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


@app.get("/api/projects/{project_id}/subtitles.srt")
def download_project_subtitles(project_id: str) -> Response:
    get_project_or_404(project_id)
    data = database.get_subtitle_project(project_id)
    if data and data.get("cues"):
        content = subtitle_project.build_srt_from_cues(data)
    else:
        segments = database.list_segments(project_id)
        events = database.list_events(project_id)
        cues = transcript.build_export_cues(segments, events)
        content = transcript.cues_to_srt(cues) if cues else ""
    if not content.strip():
        raise HTTPException(status_code=404, detail="还没有字幕，请先进行语音转写或声音事件识别。")
    return Response(
        content=content,
        media_type="application/x-subrip",
        headers={
            "Content-Disposition": f'attachment; filename="shengjian-{project_id[:8]}.srt"'
        },
    )


@app.get("/", include_in_schema=False)
def index_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/projects/{project_id}/editor", include_in_schema=False)
def project_editor_page(project_id: str) -> FileResponse:
    get_project_or_404(project_id)
    return FileResponse(STATIC_DIR / "editor.html")


@app.get("/projects/{project_id}", include_in_schema=False)
def project_page(project_id: str) -> Response:
    get_project_or_404(project_id)
    if database.list_segments(project_id):
        return RedirectResponse(url=f"/projects/{project_id}/editor", status_code=307)
    return FileResponse(STATIC_DIR / "project.html")


if __name__ == "__main__":
    uvicorn.run("app.main:app", host=APP_HOST, port=APP_PORT, reload=False)
