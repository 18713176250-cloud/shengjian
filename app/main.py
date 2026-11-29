import asyncio
import logging
import shutil
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app import database, integrations
from app.config import (
    APP_HOST,
    APP_PORT,
    AUDIO_DIR,
    FFMPEG_PATH,
    FFPROBE_PATH,
    MAX_FILE_BYTES,
    SIS_MAX_QUERY_FAILURES,
    SIS_POLL_INTERVAL_SECONDS,
    SIS_TIMEOUT_SECONDS,
    STATIC_DIR,
    VIDEO_DIR,
)
from app.media import MediaError, extract_audio, probe_media
from app.subtitles import (
    build_dialogue_srt,
    build_merged_srt,
    build_sound_srt,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)
extraction_lock = None
transcribe_lock = None
sound_lock = None

TERMINAL_SUCCESS = {"finished", "success", "succeeded"}
TERMINAL_FAILURE = {"failed", "error"}


@asynccontextmanager
async def lifespan(_: FastAPI):
    global extraction_lock, transcribe_lock, sound_lock

    extraction_lock = asyncio.Lock()
    transcribe_lock = asyncio.Lock()
    sound_lock = asyncio.Lock()
    database.init_db()
    recovery = database.recover_interrupted_tasks()
    if recovery["failed"]:
        logger.warning("已将 %s 个中断任务标记为失败", recovery["failed"])
    for task in recovery["resume"]:
        logger.info("恢复云端语音识别任务：%s", task["id"])
        asyncio.create_task(run_transcription(task["id"], task["project_id"]))
    logger.info("声见服务已启动，数据库初始化完成")
    yield


app = FastAPI(title="声见", version="0.2.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


class SubtitleItem(BaseModel):
    id: str | None = None
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    text: str | None = None


class SubtitlePayload(BaseModel):
    items: list[SubtitleItem]


class SoundEventItem(BaseModel):
    start_ms: int = Field(ge=0)
    end_ms: int = Field(ge=0)
    label: str | None = None
    score: float | None = None


class SoundEventPayload(BaseModel):
    items: list[SoundEventItem]


def find_executable(configured_path: str) -> bool:
    return Path(configured_path).is_file() or shutil.which(configured_path) is not None


def get_project_or_404(project_id: str) -> dict:
    project = database.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="未找到该项目，它可能已被移除。")
    return project


def duration_ms(project: dict) -> int:
    return int(round(float(project["duration_seconds"]) * 1000))


def serialize_project(project: dict) -> dict:
    result = dict(project)
    audio_filename = result.get("audio_filename")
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
        result["id"], database.TASK_AUDIO
    )
    result["latest_transcribe_task"] = database.get_latest_task(
        result["id"], database.TASK_TRANSCRIBE
    )
    result["latest_sound_task"] = database.get_latest_task(
        result["id"], database.TASK_SOUND
    )
    result["has_subtitles"] = database.has_subtitles(result["id"])
    result["has_sound_events"] = database.has_sound_events(result["id"])
    result["transcription_configured"] = integrations.transcribe_available()
    sound_available, sound_reason = integrations.sound_detection_available()
    result["sound_detection_available"] = sound_available
    result["sound_detection_reason"] = sound_reason
    result["duration_ms"] = duration_ms(result)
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


async def run_audio_extraction(task_id: str, project_id: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("后台任务找不到项目：%s", project_id)
        return
    audio_filename = f"{uuid.uuid4()}.wav"
    database.set_task_running(task_id)
    logger.info("音频任务开始运行：%s", task_id)
    try:
        await extract_audio(
            VIDEO_DIR / project["video_filename"], AUDIO_DIR / audio_filename
        )
        database.complete_audio_task(task_id, project_id, audio_filename)
        logger.info("音频任务成功：%s", task_id)
    except MediaError as error:
        logger.error("音频任务失败：%s，%s", task_id, error.message)
        database.fail_task(task_id, project_id, error.message)
    except Exception:
        logger.exception("音频任务出现未预期错误：%s", task_id)
        database.fail_task(task_id, project_id, "音频提取失败，请稍后重试。")


async def _wait_for_transcription(pipeline, cloud_task_id: str) -> dict[str, Any]:
    deadline = time.monotonic() + SIS_TIMEOUT_SECONDS
    failures = 0
    while True:
        if time.monotonic() > deadline:
            raise integrations.IntegrationError(
                f"语音识别超过 {int(SIS_TIMEOUT_SECONDS)} 秒仍未完成，请稍后重试。", 504
            )
        try:
            result = await asyncio.to_thread(pipeline.collect, cloud_task_id)
            failures = 0
        except integrations.IntegrationError as error:
            failures += 1
            if failures > SIS_MAX_QUERY_FAILURES:
                raise error
            logger.warning("查询语音识别结果失败（第 %s 次）：%s", failures, error.message)
            result = None

        if result is not None:
            status = result.get("status", "")
            if status in TERMINAL_SUCCESS:
                return result
            if status in TERMINAL_FAILURE:
                raise integrations.IntegrationError(
                    "华为云语音识别任务失败，请检查音频格式与服务配额后重试。"
                )
        await asyncio.sleep(SIS_POLL_INTERVAL_SECONDS)


async def run_transcription(task_id: str, project_id: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("语音识别任务找不到项目：%s", project_id)
        return
    audio_filename = project.get("audio_filename")
    audio_path = AUDIO_DIR / audio_filename if audio_filename else None
    if audio_path is None or not audio_path.is_file():
        database.fail_background_task(task_id, "音频尚未提取，无法生成字幕。")
        return

    database.set_task_running(task_id)
    logger.info("语音识别任务开始运行：%s", task_id)
    task = database.get_task(task_id) or {}
    cloud_task_id = task.get("cloud_task_id")
    attempts = int(task.get("attempts") or 0)
    try:
        pipeline = integrations.create_transcription_pipeline()
        if not cloud_task_id:
            cloud_task_id = await asyncio.to_thread(
                pipeline.submit, audio_path, project_id
            )
            attempts += 1
            database.set_task_cloud_id(task_id, cloud_task_id, attempts)
            logger.info("云端识别任务ID已保存：%s", cloud_task_id)
        result = await _wait_for_transcription(pipeline, cloud_task_id)
    except integrations.IntegrationError as error:
        logger.error("语音识别任务失败：%s，%s", task_id, error.message)
        database.fail_background_task(task_id, error.message)
        return
    except Exception:
        logger.exception("语音识别任务出现未预期错误：%s", task_id)
        database.fail_background_task(task_id, "语音识别失败，请稍后重试。")
        return

    limit = duration_ms(project)
    items = []
    for segment in result.get("segments", []):
        start = max(0, min(int(segment["start_ms"]), limit))
        end = max(0, min(int(segment["end_ms"]), limit))
        text = str(segment.get("text", "")).strip()
        if not text or end <= start:
            continue
        items.append({"start_ms": start, "end_ms": end, "text": text, "source": "sis"})

    if not items:
        database.fail_background_task(
            task_id, "语音识别已完成，但没有返回可用语句，请检查音频是否包含清晰人声。"
        )
        return
    database.replace_subtitles(project_id, items)
    database.complete_task(task_id)
    logger.info("语音识别任务成功：%s，共 %s 句", task_id, len(items))


async def run_sound_detection(task_id: str, project_id: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("声音检测任务找不到项目：%s", project_id)
        return
    audio_filename = project.get("audio_filename")
    audio_path = AUDIO_DIR / audio_filename if audio_filename else None
    if audio_path is None or not audio_path.is_file():
        database.fail_background_task(task_id, "音频尚未提取，无法检测声音事件。")
        return

    database.set_task_running(task_id)
    logger.info("声音检测任务开始运行：%s", task_id)
    try:
        detector = integrations.create_sound_detector()
        events = await asyncio.to_thread(detector.detect, audio_path)
    except integrations.IntegrationError as error:
        logger.error("声音检测任务失败：%s，%s", task_id, error.message)
        database.fail_background_task(task_id, error.message)
        return
    except Exception:
        logger.exception("声音检测任务出现未预期错误：%s", task_id)
        database.fail_background_task(task_id, "声音检测失败，请稍后重试。")
        return

    limit = duration_ms(project)
    items = []
    for event in events:
        start = max(0, min(int(event["start_ms"]), limit))
        end = max(0, min(int(event["end_ms"]), limit))
        label = str(event.get("label", "")).strip()
        if not label or end <= start:
            continue
        items.append(
            {
                "start_ms": start,
                "end_ms": end,
                "label": label,
                "score": event.get("score"),
                "source": "yamnet",
            }
        )
    database.replace_sound_events(project_id, items, source="yamnet")
    database.complete_task(task_id)
    logger.info("声音检测任务成功：%s，共 %s 个片段", task_id, len(items))


def validate_entries(items, project: dict, kind: str) -> None:
    limit = duration_ms(project)
    for index, item in enumerate(items, start=1):
        start = int(item.start_ms)
        end = int(item.end_ms)
        if end <= start:
            raise HTTPException(
                status_code=400,
                detail=f"第 {index} 条的结束时间必须晚于开始时间。",
            )
        if end > limit:
            raise HTTPException(
                status_code=400,
                detail=f"第 {index} 条的时间范围超出视频时长。",
            )
        if kind == "subtitle":
            text = (item.text or "").strip()
            if not text:
                raise HTTPException(
                    status_code=400, detail=f"第 {index} 条的字幕文字不能为空。"
                )
            if len(text) > 2_000:
                raise HTTPException(
                    status_code=400, detail=f"第 {index} 条的字幕文字过长。"
                )
        else:
            label = (item.label or "").strip()
            if not label:
                raise HTTPException(
                    status_code=400, detail=f"第 {index} 条的声效标签不能为空。"
                )
            if len(label) > 50:
                raise HTTPException(
                    status_code=400, detail=f"第 {index} 条的声效标签过长。"
                )


def srt_response(content: str, filename: str) -> Response:
    return Response(
        content=content.encode("utf-8"),
        media_type="application/x-subrip; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.get("/api/health")
def health() -> dict:
    sound_available, sound_reason = integrations.sound_detection_available()
    return {
        "status": "ok",
        "ffmpeg_available": find_executable(FFMPEG_PATH),
        "ffprobe_available": find_executable(FFPROBE_PATH),
        "transcription_configured": integrations.transcribe_available(),
        "sound_detection_available": sound_available,
        "sound_detection_reason": sound_reason,
    }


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
    if project.get("audio_filename") and (AUDIO_DIR / project["audio_filename"]).is_file():
        raise HTTPException(status_code=409, detail="音频已提取，可直接播放或下载。")
    async with extraction_lock:
        if database.count_active_tasks(project_id, database.TASK_AUDIO):
            raise HTTPException(status_code=409, detail="音频提取任务正在进行，请稍候。")
        task = database.create_task(project_id, database.TASK_AUDIO)
        database.set_project_processing(project_id)
    background_tasks.add_task(run_audio_extraction, task["id"], project_id)
    logger.info("音频任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


@app.post("/api/projects/{project_id}/transcribe", status_code=202)
async def request_transcription(project_id: str, background_tasks: BackgroundTasks) -> dict:
    project = get_project_or_404(project_id)
    if not project.get("audio_filename") or not (
        AUDIO_DIR / project["audio_filename"]
    ).is_file():
        raise HTTPException(status_code=409, detail="请先提取音频，再生成字幕。")
    if not integrations.transcribe_available():
        missing = "、".join(integrations.cloud_config_missing())
        raise HTTPException(
            status_code=503,
            detail=f"尚未配置华为云语音识别服务（缺少 {missing}），无法生成真实字幕。",
        )
    async with transcribe_lock:
        if database.count_active_tasks(project_id, database.TASK_TRANSCRIBE):
            raise HTTPException(status_code=409, detail="字幕生成任务正在进行，请稍候。")
        task = database.create_task(project_id, database.TASK_TRANSCRIBE)
    background_tasks.add_task(run_transcription, task["id"], project_id)
    logger.info("语音识别任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


@app.post("/api/projects/{project_id}/detect-sound-events", status_code=202)
async def request_sound_detection(project_id: str, background_tasks: BackgroundTasks) -> dict:
    project = get_project_or_404(project_id)
    if not project.get("audio_filename") or not (
        AUDIO_DIR / project["audio_filename"]
    ).is_file():
        raise HTTPException(status_code=409, detail="请先提取音频，再检测声音事件。")
    available, reason = integrations.sound_detection_available()
    if not available:
        raise HTTPException(
            status_code=503, detail=f"声音检测模型不可用：{reason}"
        )
    async with sound_lock:
        if database.count_active_tasks(project_id, database.TASK_SOUND):
            raise HTTPException(status_code=409, detail="声音检测任务正在进行，请稍候。")
        task = database.create_task(project_id, database.TASK_SOUND)
    background_tasks.add_task(run_sound_detection, task["id"], project_id)
    logger.info("声音检测任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


@app.get("/api/projects/{project_id}/subtitles")
def get_subtitles(project_id: str) -> dict:
    project = get_project_or_404(project_id)
    return {
        "items": database.list_subtitles(project_id),
        "duration_ms": duration_ms(project),
    }


@app.put("/api/projects/{project_id}/subtitles")
def save_subtitles(project_id: str, payload: SubtitlePayload) -> dict:
    project = get_project_or_404(project_id)
    validate_entries(payload.items, project, "subtitle")
    items = [
        {
            "id": item.id,
            "start_ms": int(item.start_ms),
            "end_ms": int(item.end_ms),
            "text": (item.text or "").strip(),
        }
        for item in payload.items
    ]
    return {
        "items": database.replace_subtitles(project_id, items),
        "duration_ms": duration_ms(project),
    }


@app.get("/api/projects/{project_id}/subtitles.srt")
def download_subtitles(project_id: str) -> Response:
    get_project_or_404(project_id)
    items = database.list_subtitles(project_id)
    if not items:
        raise HTTPException(status_code=404, detail="尚未生成字幕，请先点击“生成字幕”。")
    return srt_response(
        build_dialogue_srt(items), f"shengjian-{project_id[:8]}-subtitles.srt"
    )


@app.get("/api/projects/{project_id}/sound-events")
def get_sound_events(project_id: str) -> dict:
    project = get_project_or_404(project_id)
    return {
        "items": database.list_sound_events(project_id),
        "duration_ms": duration_ms(project),
    }


@app.put("/api/projects/{project_id}/sound-events")
def save_sound_events(project_id: str, payload: SoundEventPayload) -> dict:
    project = get_project_or_404(project_id)
    validate_entries(payload.items, project, "sound")
    items = [
        {
            "start_ms": int(item.start_ms),
            "end_ms": int(item.end_ms),
            "label": (item.label or "").strip(),
            "score": item.score,
            "source": "manual",
        }
        for item in payload.items
    ]
    return {
        "items": database.replace_sound_events(project_id, items, source="manual"),
        "duration_ms": duration_ms(project),
    }


@app.delete("/api/projects/{project_id}/sound-events/{event_id}")
def remove_sound_event(project_id: str, event_id: str) -> dict:
    get_project_or_404(project_id)
    if not database.delete_sound_event(project_id, event_id):
        raise HTTPException(status_code=404, detail="未找到该声音事件。")
    return {"items": database.list_sound_events(project_id)}


@app.get("/api/projects/{project_id}/sound-events.srt")
def download_sound_events(project_id: str) -> Response:
    get_project_or_404(project_id)
    items = database.list_sound_events(project_id)
    if not items:
        raise HTTPException(status_code=404, detail="尚未检测到声音事件。")
    return srt_response(
        build_sound_srt(items), f"shengjian-{project_id[:8]}-sound-events.srt"
    )


@app.get("/api/projects/{project_id}/merged.srt")
def download_merged(project_id: str) -> Response:
    get_project_or_404(project_id)
    subtitles = database.list_subtitles(project_id)
    events = database.list_sound_events(project_id)
    if not subtitles and not events:
        raise HTTPException(status_code=404, detail="尚未生成字幕或声音事件。")
    return srt_response(
        build_merged_srt(subtitles, events), f"shengjian-{project_id[:8]}-merged.srt"
    )


@app.get("/api/projects/{project_id}/video")
def project_video(project_id: str) -> FileResponse:
    project = get_project_or_404(project_id)
    video_path = VIDEO_DIR / project["video_filename"]
    if not video_path.is_file():
        raise HTTPException(status_code=404, detail="视频文件不存在，请重新上传。")
    return FileResponse(video_path, media_type="video/mp4")


@app.get("/api/projects/{project_id}/audio")
def project_audio(project_id: str) -> FileResponse:
    project = get_project_or_404(project_id)
    if not project.get("audio_filename"):
        raise HTTPException(status_code=404, detail="音频尚未提取，请先点击“提取音频”。")
    audio_path = AUDIO_DIR / project["audio_filename"]
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="音频文件不存在，请重新提取。")
    return FileResponse(audio_path, media_type="audio/wav")


@app.get("/api/projects/{project_id}/audio/download")
def download_project_audio(project_id: str) -> FileResponse:
    project = get_project_or_404(project_id)
    if not project.get("audio_filename"):
        raise HTTPException(status_code=404, detail="音频尚未提取，请先点击“提取音频”。")
    audio_path = AUDIO_DIR / project["audio_filename"]
    if not audio_path.is_file():
        raise HTTPException(status_code=404, detail="音频文件不存在，请重新提取。")
    return FileResponse(
        audio_path,
        media_type="audio/wav",
        filename=f"shengjian-{project_id[:8]}.wav",
    )


@app.get("/", include_in_schema=False)
def index_page() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/projects/{project_id}", include_in_schema=False)
def project_page(project_id: str) -> FileResponse:
    get_project_or_404(project_id)
    return FileResponse(STATIC_DIR / "project.html")


if __name__ == "__main__":
    uvicorn.run("app.main:app", host=APP_HOST, port=APP_PORT, reload=False)