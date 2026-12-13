import logging
import threading
import time
from pathlib import Path

from obs import ObsClient

from huaweicloudsdkcore.auth.credentials import BasicCredentials
from huaweicloudsdkcore.exceptions import exceptions
from huaweicloudsdksis.v1.model import PostTranscriberJobs, TranscriberConfig
from huaweicloudsdksis.v1.model.collect_transcriber_job_request import CollectTranscriberJobRequest
from huaweicloudsdksis.v1.model.push_transcriber_jobs_request import PushTranscriberJobsRequest
from huaweicloudsdksis.v1.region.sis_region import SisRegion
from huaweicloudsdksis.v1.sis_client import SisClient

from app.config import (
    HUAWEI_AK,
    HUAWEI_PROJECT_ID,
    HUAWEI_REGION,
    HUAWEI_SK,
    OBS_BUCKET,
    OBS_ENDPOINT,
    OBS_OBJECT_PREFIX,
    OBS_PRESIGN_EXPIRE_SECONDS,
    SIS_MAX_QUERY_FAILURES,
    SIS_MODEL,
    SIS_POLL_INTERVAL_SECONDS,
    SIS_TIMEOUT_SECONDS,
    SIS_VOCABULARY_ID,
)

logger = logging.getLogger(__name__)

_obs_client: ObsClient | None = None
_obs_client_lock = threading.Lock()


def get_obs_client() -> ObsClient:
    """共享 ObsClient 单例：签名是本地计算，函数实例复用同一连接池更高效。"""
    global _obs_client
    if _obs_client is None:
        with _obs_client_lock:
            if _obs_client is None:
                _obs_client = ObsClient(
                    access_key_id=HUAWEI_AK,
                    secret_access_key=HUAWEI_SK,
                    server=f"https://{OBS_ENDPOINT}",
                )
    return _obs_client


class CloudError(Exception):
    def __init__(self, message: str, status_code: int = 502) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def is_cloud_configured() -> bool:
    return all([HUAWEI_AK, HUAWEI_SK, HUAWEI_PROJECT_ID, OBS_BUCKET])


def _ensure_configured() -> None:
    if not is_cloud_configured():
        raise CloudError(
            "华为云 SIS/OBS 未配置，请检查 .env 中的 HUAWEI_AK、HUAWEI_SK、HUAWEI_PROJECT_ID、OBS_BUCKET。",
            503,
        )


def _client_error(error: exceptions.ClientRequestException) -> CloudError:
    if error.status_code == 401:
        return CloudError(
            "华为云 SIS 服务未开通或未授权，请在控制台开通“语音交互服务 SIS”后重试。",
            503,
        )
    if error.status_code == 403:
        return CloudError(
            "华为云 SIS 权限不足，请为 AK/SK 授予录音文件识别权限。", 502
        )
    return CloudError(
        f"调用 SIS 失败（{error.status_code}）：{error.error_msg}", 502
    )


# ---------------------------------------------------------------------------
# OBS 通用操作（预签名、上传、下载、删除）
# ---------------------------------------------------------------------------

def presign_put_url(object_key: str, content_type: str) -> str:
    """生成 PUT 预签名 URL。

    注意：Content-Type 必须同时出现在签名（headers 参数）与实际请求头中，
    否则 OBS 服务端重建 canonical 串时会因 Content-Type 不一致而拒绝（403）。
    """
    _ensure_configured()
    signed = get_obs_client().createSignedUrl(
        method="PUT",
        bucketName=OBS_BUCKET,
        objectKey=object_key,
        expires=OBS_PRESIGN_EXPIRE_SECONDS,
        headers={"Content-Type": content_type},
    )
    if getattr(signed, "status", 200) >= 300 or not signed.signedUrl:
        raise CloudError(f"生成上传预签名失败：{signed.errorMessage}", 502)
    return signed.signedUrl


def presign_get_url(object_key: str) -> str:
    """生成 GET 预签名 URL，用于视频/音频播放重定向。"""
    _ensure_configured()
    signed = get_obs_client().createSignedUrl(
        method="GET",
        bucketName=OBS_BUCKET,
        objectKey=object_key,
        expires=OBS_PRESIGN_EXPIRE_SECONDS,
    )
    if getattr(signed, "status", 200) >= 300 or not signed.signedUrl:
        raise CloudError(f"生成访问预签名失败：{signed.errorMessage}", 502)
    return signed.signedUrl


def upload_file(local_path: Path, object_key: str, content_type: str) -> None:
    _ensure_configured()
    response = get_obs_client().putFile(
        bucketName=OBS_BUCKET,
        objectKey=object_key,
        file_path=str(local_path),
        headers={"ContentType": content_type},
    )
    if response.status >= 300:
        raise CloudError(f"文件上传 OBS 失败：{response.errorMessage}", 502)


def download_object(object_key: str, destination: Path) -> Path:
    """把 OBS 对象下载到本地路径（用于函数内临时处理）。"""
    _ensure_configured()
    response = get_obs_client().getObject(
        bucketName=OBS_BUCKET,
        objectKey=object_key,
        downloadPath=str(destination),
    )
    if response.status >= 300:
        raise CloudError(f"从 OBS 下载文件失败：{response.errorMessage}", 502)
    return destination


def delete_object(object_key: str) -> None:
    _ensure_configured()
    response = get_obs_client().deleteObject(
        bucketName=OBS_BUCKET,
        objectKey=object_key,
    )
    if response.status >= 300 and response.status != 404:
        raise CloudError(f"删除 OBS 对象失败：{response.errorMessage}", 502)


def _upload_and_sign(local_path: Path, object_key: str) -> str:
    upload_file(local_path, object_key, "audio/wav")
    return presign_get_url(object_key)


def _build_sis_client() -> SisClient:
    credentials = BasicCredentials(HUAWEI_AK, HUAWEI_SK, HUAWEI_PROJECT_ID)
    return (
        SisClient.new_builder()
        .with_credentials(credentials)
        .with_region(SisRegion.value_of(HUAWEI_REGION))
        .build()
    )


def _submit_job(client: SisClient, data_url: str) -> str:
    config_kwargs = {
        "audio_format": "auto",
        "_property": SIS_MODEL,
        "add_punc": "yes",
        "digit_norm": "yes",
        "need_word_info": "no",
    }
    if SIS_VOCABULARY_ID:
        config_kwargs["vocabulary_id"] = SIS_VOCABULARY_ID
    body = PostTranscriberJobs(
        data_url=data_url,
        config=TranscriberConfig(**config_kwargs),
    )
    response = client.push_transcriber_jobs(PushTranscriberJobsRequest(body=body))
    return response.job_id


def _normalize_segments(raw_segments) -> list[dict]:
    normalized: list[dict] = []
    for segment in raw_segments:
        text = (segment.result.text if segment.result else "").strip()
        if not text:
            continue
        start_ms = int(segment.start_time or 0)
        end_ms = int(segment.end_time or 0)
        if end_ms <= start_ms:
            continue
        normalized.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
    return normalized


def _wait_job(client: SisClient, job_id: str) -> list[dict]:
    deadline = time.monotonic() + SIS_TIMEOUT_SECONDS
    failures = 0
    while time.monotonic() < deadline:
        try:
            result = client.collect_transcriber_job(
                CollectTranscriberJobRequest(job_id=job_id)
            )
            failures = 0
        except exceptions.ClientRequestException as error:
            if error.status_code in (401, 403):
                raise _client_error(error) from None
            failures += 1
            logger.warning(
                "轮询 SIS 任务失败（%s/%s）：%s %s",
                failures,
                SIS_MAX_QUERY_FAILURES,
                error.status_code,
                error.error_code,
            )
            if failures >= SIS_MAX_QUERY_FAILURES:
                raise CloudError(
                    f"查询 SIS 任务连续失败（{error.status_code}）：{error.error_msg}",
                    502,
                ) from None
            time.sleep(SIS_POLL_INTERVAL_SECONDS)
            continue

        if result.status == "FINISHED":
            return _normalize_segments(result.segments or [])
        if result.status == "ERROR":
            raise CloudError("SIS 识别失败，请检查音频内容后重试。", 502)
        time.sleep(SIS_POLL_INTERVAL_SECONDS)
    raise CloudError("SIS 识别超时，请稍后重试。", 504)


def _delete_object(object_key: str) -> None:
    client = ObsClient(
        access_key_id=HUAWEI_AK,
        secret_access_key=HUAWEI_SK,
        server=f"https://{OBS_ENDPOINT}",
    )
    try:
        response = client.deleteObject(bucketName=OBS_BUCKET, objectKey=object_key)
        if response.status >= 300:
            logger.warning(
                "删除 OBS 临时对象失败：%s %s", response.status, response.errorCode
            )
    except Exception:
        logger.warning("删除 OBS 临时对象异常：%s", object_key, exc_info=True)
    finally:
        client.close()


def transcribe_wav(local_path: Path, project_id: str) -> list[dict]:
    _ensure_configured()
    if not local_path.is_file():
        raise CloudError("音频文件不存在，请先提取音频。", 404)

    object_key = f"{OBS_OBJECT_PREFIX}/{project_id}/{local_path.name}"
    logger.info("开始上传音频到 OBS：%s", object_key)
    data_url = _upload_and_sign(local_path, object_key)

    client = _build_sis_client()
    try:
        job_id = _submit_job(client, data_url)
        logger.info("SIS 转写任务已提交：%s", job_id)
        segments = _wait_job(client, job_id)
        logger.info("SIS 转写完成：%s，共 %s 段", job_id, len(segments))
        return segments
    except exceptions.ClientRequestException as error:
        logger.error("SIS 客户端错误：%s %s", error.status_code, error.error_code)
        raise _client_error(error) from None
    except exceptions.ServerResponseException as error:
        logger.error("SIS 服务端错误：%s", error.status_code)
        raise CloudError(f"SIS 服务异常（{error.status_code}）：{error.error_msg}", 502) from None
    finally:
        _delete_object(object_key)