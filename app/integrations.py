from __future__ import annotations

import csv
import logging
import os
import threading
import uuid
import wave
from pathlib import Path
from typing import Any, Protocol

from app import config
from app.sound_events import DEFAULT_THRESHOLDS, build_events

logger = logging.getLogger(__name__)


class IntegrationError(Exception):
    def __init__(self, message: str, status_code: int = 503) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code


class ObsStorage(Protocol):
    def upload(self, local_path: Path, object_name: str) -> str: ...


class SisService(Protocol):
    def submit(self, audio_url: str) -> str: ...

    def collect(self, job_id: str) -> dict[str, Any]: ...


class SoundEventDetector(Protocol):
    async def detect(self, audio_path: Path) -> list[dict[str, Any]]: ...


def cloud_config_missing() -> list[str]:
    missing = []
    if not config.HUAWEICLOUD_ACCESS_KEY:
        missing.append("HUAWEICLOUD_ACCESS_KEY")
    if not config.HUAWEICLOUD_SECRET_KEY:
        missing.append("HUAWEICLOUD_SECRET_KEY")
    if not config.HUAWEICLOUD_PROJECT_ID:
        missing.append("HUAWEICLOUD_PROJECT_ID")
    if not config.OBS_BUCKET:
        missing.append("OBS_BUCKET")
    return missing


def transcribe_available() -> bool:
    return not cloud_config_missing()


def _describe_sdk_error(error: Exception) -> str:
    status = getattr(error, "status_code", None)
    message = getattr(error, "error_msg", None) or getattr(error, "message", None)
    if message is None:
        message = str(error)
    if status:
        return f"HTTP {status}：{message}"
    return str(message)


def cached_module_dir(cache_dir: Path | None) -> Path | None:
    """查找 TF Hub 缓存中已下载的 SavedModel 目录，供离线回退使用。"""
    if cache_dir is None or not cache_dir.is_dir():
        return None
    for child in sorted(cache_dir.iterdir()):
        if not child.is_dir():
            continue
        if (child / "saved_model.pb").is_file() or (child / "variables").is_dir():
            return child
    return None


class HuaweiObsStorage:
    """使用 OBS 对象存储 SDK 上传到私有桶，返回 SIS 可读取的 obs:// 地址。"""

    def __init__(
        self,
        access_key: str,
        secret_key: str,
        endpoint: str,
        bucket: str,
    ) -> None:
        self._bucket = bucket
        self._endpoint = endpoint
        try:
            from obs import ObsClient
        except ImportError as error:
            raise IntegrationError(
                "未安装 OBS 对象存储 SDK（esdk-obs-python），无法上传音频。"
            ) from error
        self._client = ObsClient(
            access_key_id=access_key,
            secret_access_key=secret_key,
            server=endpoint,
        )

    def upload(self, local_path: Path, object_name: str) -> str:
        try:
            response = self._client.putFile(self._bucket, object_name, str(local_path))
        except Exception as error:
            raise IntegrationError(
                f"上传音频到 OBS 失败：{_describe_sdk_error(error)}。请检查桶名、区域和访问权限。"
            ) from None
        status = int(getattr(response, "status", 0) or 0)
        if status >= 300:
            reason = getattr(response, "errorMessage", "") or getattr(response, "reason", "")
            raise IntegrationError(
                f"上传音频到 OBS 失败（HTTP {status}）：{reason or '请检查桶权限与区域配置。'}"
            )
        logger.info("音频已上传到 obs://%s/%s", self._bucket, object_name)
        return f"obs://{self._bucket}/{object_name}"

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            logger.debug("关闭 OBS 客户端时出现问题", exc_info=True)


class HuaweiSisService:
    """华为云 SIS 录音文件识别：提交异步任务并查询逐句结果。"""

    def __init__(
        self,
        access_key: str,
        secret_key: str,
        project_id: str,
        endpoint: str,
        audio_property: str,
    ) -> None:
        self._audio_property = audio_property
        try:
            from huaweicloudsdkcore.auth.credentials import BasicCredentials
            from huaweicloudsdksis.v1 import SisClient
        except ImportError as error:
            raise IntegrationError(
                "未安装华为云 SIS SDK，无法调用语音识别服务。"
            ) from error
        self._client = (
            SisClient.new_builder()
            .with_credentials(BasicCredentials(access_key, secret_key, project_id))
            .with_endpoint(endpoint)
            .build()
        )

    def submit(self, audio_url: str) -> str:
        try:
            from huaweicloudsdksis.v1 import (
                PostTranscriberJobs,
                PushTranscriberJobsRequest,
                TranscriberConfig,
            )

            request = PushTranscriberJobsRequest(
                body=PostTranscriberJobs(
                    config=TranscriberConfig(
                        audio_format="wav",
                        _property=self._audio_property,
                        add_punc="yes",
                    ),
                    data_url=audio_url,
                )
            )
            response = self._client.push_transcriber_jobs(request)
        except IntegrationError:
            raise
        except Exception as error:
            raise IntegrationError(
                f"提交华为云语音识别任务失败：{_describe_sdk_error(error)}。"
                "请确认 SIS 服务已开通、区域与 OBS 一致。"
            ) from None
        job_id = getattr(response, "job_id", None)
        if not job_id:
            raise IntegrationError("华为云语音识别任务未返回任务ID，请稍后重试。")
        logger.info("已提交华为云语音识别任务：%s", job_id)
        return str(job_id)

    def collect(self, job_id: str) -> dict[str, Any]:
        try:
            from huaweicloudsdksis.v1 import CollectTranscriberJobRequest

            response = self._client.collect_transcriber_job(
                CollectTranscriberJobRequest(job_id=job_id)
            )
        except Exception as error:
            raise IntegrationError(
                f"查询语音识别结果失败：{_describe_sdk_error(error)}。"
            ) from None

        segments = []
        for segment in getattr(response, "segments", None) or []:
            result = getattr(segment, "result", None)
            text = str(getattr(result, "text", "") or "").strip()
            if not text:
                continue
            start_ms = int(getattr(segment, "start_time", 0) or 0)
            end_ms = int(getattr(segment, "end_time", start_ms) or start_ms)
            segments.append({"start_ms": start_ms, "end_ms": end_ms, "text": text})
        return {
            "status": str(getattr(response, "status", "") or "").lower(),
            "segments": segments,
            "audio_duration_ms": int(getattr(response, "audio_duration", 0) or 0),
        }

    def close(self) -> None:
        try:
            self._client.close()
        except Exception:
            logger.debug("关闭 SIS 客户端时出现问题", exc_info=True)


class TranscriptionPipeline:
    def __init__(
        self,
        storage: ObsStorage,
        sis: SisService,
        object_prefix: str,
    ) -> None:
        self._storage = storage
        self._sis = sis
        self._prefix = object_prefix.strip("/")

    def submit(self, audio_path: Path, project_id: str) -> str:
        object_name = f"{self._prefix}/{project_id}/{uuid.uuid4()}.wav"
        audio_url = self._storage.upload(audio_path, object_name)
        return self._sis.submit(audio_url)

    def collect(self, job_id: str) -> dict[str, Any]:
        return self._sis.collect(job_id)


def create_transcription_pipeline() -> TranscriptionPipeline:
    missing = cloud_config_missing()
    if missing:
        raise IntegrationError(
            "尚未配置华为云语音识别服务：缺少 "
            + "、".join(missing)
            + "。请在 .env 中填入凭据后重启服务。"
        )
    storage = HuaweiObsStorage(
        config.HUAWEICLOUD_ACCESS_KEY,
        config.HUAWEICLOUD_SECRET_KEY,
        config.OBS_ENDPOINT,
        config.OBS_BUCKET,
    )
    sis = HuaweiSisService(
        config.HUAWEICLOUD_ACCESS_KEY,
        config.HUAWEICLOUD_SECRET_KEY,
        config.HUAWEICLOUD_PROJECT_ID,
        config.SIS_ENDPOINT,
        config.SIS_AUDIO_PROPERTY,
    )
    return TranscriptionPipeline(storage, sis, config.OBS_OBJECT_PREFIX)


class YamnetSoundDetector:
    """基于 YAMNet 的本地声音事件检测。模型不可用时抛出可读的失败原因。"""

    _model: Any = None
    _class_names: list[str] | None = None
    _lock = threading.Lock()

    def __init__(self) -> None:
        self._thresholds = dict(config.YAMNET_LABEL_THRESHOLDS)

    def _load(self) -> tuple[Any, list[str]]:
        with self._lock:
            if (
                YamnetSoundDetector._model is not None
                and YamnetSoundDetector._class_names
            ):
                return (
                    YamnetSoundDetector._model,
                    YamnetSoundDetector._class_names,
                )
            try:
                import tensorflow as tf  # noqa: F401
                import tensorflow_hub as hub
            except Exception as error:
                raise IntegrationError(
                    "声音检测模型不可用：未安装 TensorFlow 或 TensorFlow Hub。"
                    "请执行 pip install -r requirements.txt 后重启服务。"
                    f"（{error}）"
                ) from None

            cache_dir: Path | None = None
            try:
                if config.YAMNET_LOCAL_MODEL_DIR:
                    handle = config.YAMNET_LOCAL_MODEL_DIR
                    model = hub.load(handle)
                else:
                    cache_dir = config.MODEL_DIR / "yamnet"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    os.environ.setdefault("TFHUB_CACHE_DIR", str(cache_dir))
                    model = hub.load(config.YAMNET_MODEL_HANDLE)
            except Exception as online_error:
                cached_module = cached_module_dir(cache_dir)
                if cached_module is None:
                    raise IntegrationError(
                        "YAMNet 模型加载失败："
                        + _describe_sdk_error(online_error).rstrip("。")
                        + "。首次运行需要联网下载模型权重；离线环境请将模型解压到本地，"
                        "并设置 YAMNET_LOCAL_MODEL_DIR。"
                    ) from None
                logger.warning(
                    "YAMNet 在线加载失败，改用本地缓存 %s：%s",
                    cached_module,
                    _describe_sdk_error(online_error),
                )
                try:
                    model = hub.load(str(cached_module))
                except Exception as local_error:
                    raise IntegrationError(
                        "YAMNet 模型加载失败："
                        + _describe_sdk_error(local_error).rstrip("。")
                        + "。请检查本地模型目录是否完整，或设置 YAMNET_LOCAL_MODEL_DIR。"
                    ) from None

            try:
                class_map_path = model.class_map_path().numpy().decode("utf-8")
                with open(class_map_path, encoding="utf-8") as handle:
                    class_names = [
                        row["display_name"] for row in csv.DictReader(handle)
                    ]
            except Exception as error:
                raise IntegrationError(
                    f"YAMNet 类别表读取失败：{_describe_sdk_error(error)}。"
                ) from None

            YamnetSoundDetector._model = model
            YamnetSoundDetector._class_names = class_names
            YamnetSoundDetector._tf = tf
            return model, class_names

    def _read_wave(self, audio_path: Path):
        import numpy as np

        with wave.open(str(audio_path), "rb") as audio:
            channels = audio.getnchannels()
            width = audio.getsampwidth()
            rate = audio.getframerate()
            frames = audio.getnframes()
            payload = audio.readframes(frames)
        if channels != 1 or width != 2 or rate != 16_000:
            raise IntegrationError(
                "声音检测要求 16 kHz、单声道、16 位 PCM 的 WAV，请重新提取音频。"
            )
        samples = np.frombuffer(payload, dtype=np.int16).astype(np.float32) / 32768.0
        if samples.size == 0:
            raise IntegrationError("音频为空，无法检测声音事件。")
        return samples, frames, rate

    def available(self) -> tuple[bool, str]:
        import importlib.util

        missing = [
            name
            for name in ("tensorflow", "tensorflow_hub")
            if importlib.util.find_spec(name) is None
        ]
        if missing:
            return False, "缺少依赖：" + "、".join(missing)
        return True, ""

    def detect(self, audio_path: Path) -> list[dict[str, Any]]:
        samples, frame_count, rate = self._read_wave(audio_path)
        model, class_names = self._load()
        tf = YamnetSoundDetector._tf
        try:
            import numpy as np

            scores, _, _ = model(tf.constant(samples, dtype=tf.float32))
            score_rows = np.asarray(scores.numpy())
        except Exception as error:
            raise IntegrationError(
                f"YAMNet 模型推理失败：{_describe_sdk_error(error)}。"
            ) from None

        total_ms = int(round(frame_count / rate * 1000))
        thresholds = dict(self._thresholds)
        if config.YAMNET_SCORE_THRESHOLD is not None:
            thresholds.update(
                {label: config.YAMNET_SCORE_THRESHOLD for label in DEFAULT_THRESHOLDS}
            )
        min_durations = dict(config.YAMNET_LABEL_MIN_MS)
        if config.YAMNET_MIN_EVENT_MS is not None:
            min_durations["敲门声"] = config.YAMNET_MIN_EVENT_MS
        events = build_events(
            score_rows,
            class_names,
            total_ms=total_ms,
            thresholds=thresholds,
            min_durations_ms=min_durations,
            merge_gap_ms=config.YAMNET_MERGE_GAP_MS,
        )
        logger.info("YAMNet 检测完成，共 %s 个声音事件", len(events))
        return events


def create_sound_detector() -> YamnetSoundDetector:
    return YamnetSoundDetector()


def sound_detection_available() -> tuple[bool, str]:
    detector = YamnetSoundDetector()
    return detector.available()