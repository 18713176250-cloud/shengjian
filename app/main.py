import asyncio
import base64
import logging
import re
import secrets
import shutil
import tempfile
import uuid
from contextlib import asynccontextmanager
from pathlib import Path

import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from app import cloud, database
from app.config import (
    APP_HOST,
    APP_DEMO_PASSWORD,
    APP_DEMO_USERNAME,
    APP_ENV,
    APP_PORT,
    APP_STORAGE_MODE,
    AUDIO_DIR,
    FFMPEG_PATH,
    FFPROBE_PATH,
    MAX_DURATION_SECONDS,
    MAX_FILE_BYTES,
    OBS_AUDIO_PREFIX,
    OBS_PRESIGN_EXPIRE_SECONDS,
    OBS_VIDEO_PREFIX,
    STATIC_DIR,
    VIDEO_DIR,
)
from app.media import MediaError, extract_audio, probe_media

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)
extraction_lock = None
transcription_lock = None

VIDEO_KEY_PATTERN = re.compile(
    rf"^{re.escape(OBS_VIDEO_PREFIX)}/[0-9a-f]{{8}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{4}}-[0-9a-f]{{12}}\.mp4$"
)


@asynccontextmanager
async def lifespan(_: FastAPI):
    global extraction_lock, transcription_lock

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
        if is_obs_storage():
            with tempfile.TemporaryDirectory() as tmp:
                wav_local = Path(tmp) / audio_filename
                asyncio.run(
                    asyncio.to_thread(
                        cloud.download_object,
                        f"{OBS_AUDIO_PREFIX}/{audio_filename}",
                        wav_local,
                    )
                )
                segments = cloud.transcribe_wav(wav_local, project_id)
        else:
            segments = cloud.transcribe_wav(AUDIO_DIR / audio_filename, project_id)
        database.replace_segments(project_id, segments)
        database.complete_transcription(task_id, project_id)
        logger.info("转写任务成功：%s，共 %s 段", task_id, len(segments))
    except cloud.CloudError as error:
        logger.error("转写任务失败：%s，%s", task_id, error.message)
        database.fail_transcription(task_id, project_id, error.message)
    except Exception:
        logger.exception("转写任务出现未预期错误：%s", task_id)
        database.fail_transcription(task_id, project_id, "语音转写失败，请稍后重试。")


@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "ffmpeg_available": find_executable(FFMPEG_PATH),
        "ffprobe_available": find_executable(FFPROBE_PATH),
    }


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
    return database.update_segment(project_id, segment_id, text, start_ms, end_ms)


def format_srt_timestamp(milliseconds: int) -> str:
    hours, remainder = divmod(milliseconds, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d},{millis:03d}"


@app.get("/api/projects/{project_id}/subtitles.srt")
def download_project_subtitles(project_id: str) -> Response:
    get_project_or_404(project_id)
    segments = database.list_segments(project_id)
    if not segments:
        raise HTTPException(status_code=404, detail="还没有字幕，请先进行语音转写。")
    blocks = []
    for index, segment in enumerate(segments, start=1):
        blocks.append(
            f"{index}\n{format_srt_timestamp(segment['start_ms'])} --> "
            f"{format_srt_timestamp(segment['end_ms'])}\n{segment['text']}\n"
        )
    return Response(
        content="\n".join(blocks),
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
