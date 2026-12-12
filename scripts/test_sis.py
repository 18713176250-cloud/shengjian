import sys
import time
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config  # noqa: E402

from obs import ObsClient  # noqa: E402
from huaweicloudsdkcore.auth.credentials import BasicCredentials  # noqa: E402
from huaweicloudsdkcore.exceptions import exceptions  # noqa: E402
from huaweicloudsdksis.v1.model import PostTranscriberJobs, TranscriberConfig  # noqa: E402
from huaweicloudsdksis.v1.model.collect_transcriber_job_request import (  # noqa: E402
    CollectTranscriberJobRequest,
)
from huaweicloudsdksis.v1.model.push_transcriber_jobs_request import (  # noqa: E402
    PushTranscriberJobsRequest,
)
from huaweicloudsdksis.v1.region.sis_region import SisRegion  # noqa: E402
from huaweicloudsdksis.v1.sis_client import SisClient  # noqa: E402


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv(config.BASE_DIR / ".env")

    ak = config.HUAWEI_AK
    sk = config.HUAWEI_SK
    project_id = config.HUAWEI_PROJECT_ID
    region = config.HUAWEI_REGION
    bucket = config.OBS_BUCKET
    obs_endpoint = config.OBS_ENDPOINT
    model = config.SIS_MODEL

    if not all([ak, sk, project_id]):
        raise SystemExit("请先在 .env 填 HUAWEICLOUD_ACCESS_KEY / HUAWEICLOUD_SECRET_KEY / HUAWEICLOUD_PROJECT_ID")
    if not bucket:
        raise SystemExit("请先在 .env 填 OBS_BUCKET（私有桶，区域需与 SIS 一致）")

    wav_files = sorted(
        config.AUDIO_DIR.glob("*.wav"), key=lambda path: path.stat().st_mtime
    )
    if not wav_files:
        raise SystemExit("storage/audio 下没有 WAV，请先提取一次音频")
    local_wav = wav_files[-1]
    object_key = f"{config.OBS_OBJECT_PREFIX}/shengjian-test/{local_wav.name}"

    print("识别文件:", local_wav.name)
    print("区域:", region, "| 模型:", model)

    obs = ObsClient(
        access_key_id=ak,
        secret_access_key=sk,
        server=f"https://{obs_endpoint}",
    )
    upload = obs.putFile(
        bucketName=bucket, objectKey=object_key, file_path=str(local_wav)
    )
    print("上传 OBS:", upload.status)
    if upload.status >= 300:
        print("上传失败:", upload.errorMessage)
        return 1

    signed = obs.createSignedUrl(
        method="GET", bucketName=bucket, objectKey=object_key, expires=3600
    )
    obs.close()
    print("签名 URL 已生成（不打印内容）")

    credentials = BasicCredentials(ak, sk, project_id)
    client = (
        SisClient.new_builder()
        .with_credentials(credentials)
        .with_region(SisRegion.value_of(region))
        .build()
    )

    try:
        body = PostTranscriberJobs(
            data_url=signed.signedUrl,
            config=TranscriberConfig(
                audio_format="auto",
                _property=model,
                add_punc="yes",
                digit_norm="yes",
                need_word_info="no",
            ),
        )
        submit = client.push_transcriber_jobs(PushTranscriberJobsRequest(body=body))
        job_id = submit.job_id
        print("任务提交成功, job_id:", job_id)

        result = None
        for attempt in range(60):
            result = client.collect_transcriber_job(
                CollectTranscriberJobRequest(job_id=job_id)
            )
            print(f"轮询 {attempt + 1}: status={result.status}")
            if result.status in ("FINISHED", "ERROR"):
                break
            time.sleep(config.SIS_POLL_INTERVAL_SECONDS)

        print("最终状态:", result.status if result else "UNKNOWN")
        if result is not None:
            print("音频时长(ms):", result.audio_duration)
        segments = result.segments or [] if result else []
        print("分段数:", len(segments))
        for segment in segments[:8]:
            text = segment.result.text if segment.result else ""
            print(f"  [{segment.start_time} - {segment.end_time}] {text}")
    except exceptions.ClientRequestException as exc:
        print("客户端错误:")
        print("  status_code:", exc.status_code)
        print("  error_code:", exc.error_code)
        print("  error_msg:", exc.error_msg)
        return 1
    except exceptions.ServerResponseException as exc:
        print("服务端错误:")
        print("  status_code:", exc.status_code)
        print("  error_msg:", exc.error_msg)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())