import logging
import shutil
import subprocess
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import audio_events, cloud, database, singing, transcript
from app.config import (
    APP_HOST,
    APP_PORT,
    AUDIO_DIR,
    FFMPEG_PATH,
    FFPROBE_PATH,
    MAX_FILE_BYTES,
    RENDER_DIR,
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


@asynccontextmanager
async def lifespan(_: FastAPI):
    global extraction_lock, transcription_lock, event_detection_lock, render_lock
    import asyncio

    extraction_lock = asyncio.Lock()
    transcription_lock = asyncio.Lock()
    event_detection_lock = asyncio.Lock()
    render_lock = asyncio.Lock()
    database.init_db()
    interrupted = database.recover_interrupted_tasks()
    if interrupted:
        logger.warning("已将 %s 个中断任务标记为失败", interrupted)
    logger.info("声见服务已启动，数据库初始化完成")
    yield


app = FastAPI(title="声见", version="0.1.0", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def find_executable(configured_path: str) -> bool:
    return Path(configured_path).is_file() or shutil.which(configured_path) is not None


def get_project_or_404(project_id: str) -> dict:
    project = database.get_project(project_id)
    if project is None:
        raise HTTPException(status_code=404, detail="未找到该项目，它可能已被移除。")
    return project


def invalidate_rendered_video(project_id: str) -> None:
    path = RENDER_DIR / f"{project_id}.mp4"
    if path.exists():
        try:
            path.unlink()
        except OSError:
            logger.warning("无法删除过期字幕视频：%s", path)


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
    subtitle_items = transcript.build_subtitle_items(segments, events)
    result["subtitle_item_count"] = len(subtitle_items)
    result["has_subtitle_items"] = len(subtitle_items) > 0
    render_path = RENDER_DIR / f"{result['id']}.mp4"
    result["render_available"] = render_path.is_file()
    result["rendered_video_url"] = (
        f"/api/projects/{result['id']}/video-with-subtitles"
        if result["render_available"]
        else None
    )
    result["latest_render_task"] = database.get_latest_task(
        result["id"], "render_video"
    )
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
        database.replace_segments(project_id, [])
        database.replace_events(project_id, [])
        invalidate_rendered_video(project_id)
        logger.info("音频任务成功：%s", task_id)
    except MediaError as error:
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
    audio_path = AUDIO_DIR / audio_filename
    database.set_task_running(task_id)
    logger.info("转写任务开始运行：%s", task_id)
    try:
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
        database.replace_segments(project_id, segments)
        invalidate_rendered_video(project_id)
        database.complete_transcription(task_id, project_id)
        logger.info("转写任务成功：%s，共 %s 段", task_id, len(segments))
    except cloud.CloudError as error:
        logger.error("转写任务失败：%s，%s", task_id, error.message)
        database.fail_transcription(task_id, project_id, error.message)
    except Exception:
        logger.exception("转写任务出现未预期错误：%s", task_id)
        database.fail_transcription(task_id, project_id, "语音转写失败，请稍后重试。")


def run_render_video(task_id: str, project_id: str) -> None:
    project = database.get_project(project_id)
    if project is None:
        logger.error("字幕视频任务找不到项目：%s", project_id)
        return
    segments = database.list_segments(project_id)
    events = database.list_events(project_id)
    cues = transcript.build_export_cues(segments, events)
    if not cues:
        database.fail_render_task(task_id, project_id, "还没有可导出的字幕或声音事件。")
        return
    video_path = VIDEO_DIR / project["video_filename"]
    if not video_path.is_file():
        database.fail_render_task(task_id, project_id, "原视频文件不存在，无法导出。")
        return

    database.set_task_running(task_id)
    output_path = RENDER_DIR / f"{project_id}.mp4"
    ass_path = RENDER_DIR / f"{task_id}.ass"
    logger.info("字幕视频任务开始运行：%s", task_id)
    try:
        ass_path.write_text(transcript.cues_to_ass(cues), encoding="utf-8")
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
        logger.info("字幕视频任务成功：%s", task_id)
    except Exception:
        logger.exception("字幕视频任务失败：%s", task_id)
        database.fail_render_task(task_id, project_id, "字幕视频导出失败，请稍后重试。")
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
        latest_task = database.get_latest_task(project_id, "extract_audio")
        if latest_task and latest_task["status"] in {"queued", "running"}:
            raise HTTPException(status_code=409, detail="音频提取任务正在进行，请稍候。")
        task = database.create_task(project_id, "extract_audio")
        database.set_project_processing(project_id)
    background_tasks.add_task(run_audio_extraction, task["id"], project_id)
    logger.info("音频任务已排队：%s", task["id"])
    return serialize_project(get_project_or_404(project_id))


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
    items = transcript.build_subtitle_items(
        database.list_segments(project_id), database.list_events(project_id)
    )
    return {"items": items}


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
    invalidate_rendered_video(project_id)
    return updated


@app.post("/api/projects/{project_id}/render-video", status_code=202)
async def request_render_video(
    project_id: str, background_tasks: BackgroundTasks
) -> dict:
    project = get_project_or_404(project_id)
    segments = database.list_segments(project_id)
    events = database.list_events(project_id)
    if not transcript.build_export_cues(segments, events):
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


@app.get("/api/projects/{project_id}/video-with-subtitles")
def download_rendered_video(project_id: str) -> FileResponse:
    get_project_or_404(project_id)
    path = RENDER_DIR / f"{project_id}.mp4"
    if not path.is_file():
        raise HTTPException(status_code=404, detail="还没有导出字幕视频。")
    return FileResponse(
        path,
        media_type="video/mp4",
        filename=f"shengjian-{project_id[:8]}-subtitled.mp4",
    )


@app.post("/api/projects/{project_id}/transcribe", status_code=202)
async def request_transcription(project_id: str, background_tasks: BackgroundTasks) -> dict:
    project = get_project_or_404(project_id)
    audio_filename = project.get("audio_filename")
    if not audio_filename or not (AUDIO_DIR / audio_filename).is_file():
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
    segments = database.list_segments(project_id)
    events = database.list_events(project_id)
    cues = transcript.build_export_cues(segments, events)
    if not cues:
        raise HTTPException(status_code=404, detail="还没有字幕，请先进行语音转写或声音事件识别。")
    return Response(
        content=transcript.cues_to_srt(cues),
        media_type="application/x-subrip",
        headers={
            "Content-Disposition": f'attachment; filename="shengjian-{project_id[:8]}.srt"'
        },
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
