import logging
import time
from pathlib import Path
from typing import Callable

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
    SIS_MAX_QUERY_FAILURES,
    SIS_MODEL,
    SIS_POLL_INTERVAL_SECONDS,
    SIS_TIMEOUT_SECONDS,
    SIS_VOCABULARY_ID,
)

logger = logging.getLogger(__name__)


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


def _upload_and_sign(local_path: Path, object_key: str) -> str:
    client = ObsClient(
        access_key_id=HUAWEI_AK,
        secret_access_key=HUAWEI_SK,
        server=f"https://{OBS_ENDPOINT}",
    )
    try:
        response = client.putFile(
            bucketName=OBS_BUCKET,
            objectKey=object_key,
            file_path=str(local_path),
        )
        if response.status == 403:
            raise CloudError(
                "OBS 拒绝访问：请确认桶属于当前账号、区域一致，且 AK/SK 具有对象上传与签名权限。",
                502,
            )
        if response.status >= 300:
            raise CloudError(f"音频上传 OBS 失败：{response.errorMessage}", 502)
        signed = client.createSignedUrl(
            method="GET",
            bucketName=OBS_BUCKET,
            objectKey=object_key,
            expires=3600,
        )
        return signed.signedUrl
    finally:
        client.close()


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


def audio_object_key(project_id: str, filename: str) -> str:
    return f"{OBS_OBJECT_PREFIX}/{project_id}/{filename}"


def wait_transcription(job_id: str, object_key: str | None = None) -> list[dict]:
    """续查已提交的 SIS 任务（服务重启后恢复用），不重复提交、不重复计费。"""
    _ensure_configured()
    client = _build_sis_client()
    try:
        segments = _wait_job(client, job_id)
        logger.info("SIS 转写完成（续查）：%s，共 %s 段", job_id, len(segments))
        return segments
    except exceptions.ClientRequestException as error:
        logger.error("SIS 客户端错误：%s %s", error.status_code, error.error_code)
        raise _client_error(error) from None
    except exceptions.ServerResponseException as error:
        logger.error("SIS 服务端错误：%s", error.status_code)
        raise CloudError(f"SIS 服务异常（{error.status_code}）：{error.error_msg}", 502) from None
    finally:
        if object_key:
            _delete_object(object_key)


def transcribe_wav(
    local_path: Path,
    project_id: str,
    *,
    on_submitted: Callable[[str], None] | None = None,
) -> list[dict]:
    _ensure_configured()
    if not local_path.is_file():
        raise CloudError("音频文件不存在，请先提取音频。", 404)

    object_key = audio_object_key(project_id, local_path.name)
    logger.info("开始上传音频到 OBS：%s", object_key)
    data_url = _upload_and_sign(local_path, object_key)

    client = _build_sis_client()
    try:
        job_id = _submit_job(client, data_url)
        if on_submitted:
            on_submitted(job_id)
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