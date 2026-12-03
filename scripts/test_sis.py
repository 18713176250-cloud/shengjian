import os
import sys
import time
from pathlib import Path

from dotenv import load_dotenv
from obs import ObsClient

from huaweicloudsdkcore.auth.credentials import BasicCredentials
from huaweicloudsdkcore.exceptions import exceptions
from huaweicloudsdksis.v1.model import PostTranscriberJobs, TranscriberConfig
from huaweicloudsdksis.v1.model.collect_transcriber_job_request import CollectTranscriberJobRequest
from huaweicloudsdksis.v1.model.push_transcriber_jobs_request import PushTranscriberJobsRequest
from huaweicloudsdksis.v1.region.sis_region import SisRegion
from huaweicloudsdksis.v1.sis_client import SisClient

sys.stdout.reconfigure(encoding="utf-8")
load_dotenv()

ak = os.getenv("HUAWEI_AK", "")
sk = os.getenv("HUAWEI_SK", "")
project_id = os.getenv("HUAWEI_PROJECT_ID", "")
region = os.getenv("HUAWEI_REGION", "cn-north-4")
bucket = os.getenv("OBS_BUCKET", "shengjian")
obs_endpoint = os.getenv("OBS_ENDPOINT", "obs.cn-north-4.myhuaweicloud.com")

if not all([ak, sk, project_id]):
    raise SystemExit("请先在 .env 填 HUAWEI_AK / HUAWEI_SK / HUAWEI_PROJECT_ID")

wav_files = sorted(Path("storage/audio").glob("*.wav"), key=lambda p: p.stat().st_mtime)
if not wav_files:
    raise SystemExit("storage/audio 下没有 WAV，请先提取一次音频")
local_wav = wav_files[-1]
object_key = f"shengjian-test/{local_wav.name}"

print("识别文件:", local_wav.name)
print("区域:", region, "| 模型: chinese_16k_media")

obs = ObsClient(access_key_id=ak, secret_access_key=sk, server=f"https://{obs_endpoint}")
up = obs.putFile(bucketName=bucket, objectKey=object_key, file_path=str(local_wav))
print("上传 OBS:", up.status)
if up.status >= 300:
    print("上传失败:", up.errorMessage)
    raise SystemExit(1)

signed = obs.createSignedUrl(method="GET", bucketName=bucket, objectKey=object_key, expires=3600)
obs.close()
print("签名 URL 已生成（不打印内容）")

credentials = BasicCredentials(ak, sk, project_id)
client = SisClient.new_builder().with_credentials(credentials).with_region(SisRegion.value_of(region)).build()

try:
    body = PostTranscriberJobs(
        data_url=signed.signedUrl,
        config=TranscriberConfig(
            audio_format="auto",
            _property="chinese_16k_media",
            add_punc="yes",
            digit_norm="yes",
            need_word_info="no",
        ),
    )
    submit = client.push_transcriber_jobs(PushTranscriberJobsRequest(body=body))
    job_id = submit.job_id
    print("任务提交成功, job_id:", job_id)

    result = None
    for attempt in range(40):
        result = client.collect_transcriber_job(CollectTranscriberJobRequest(job_id=job_id))
        print(f"轮询 {attempt + 1}: status={result.status}")
        if result.status in ("FINISHED", "ERROR"):
            break
        time.sleep(3)

    print("最终状态:", result.status)
    print("音频时长(ms):", result.audio_duration)
    segments = result.segments or []
    print("分段数:", len(segments))
    for seg in segments[:8]:
        text = seg.result.text if seg.result else ""
        print(f"  [{seg.start_time} - {seg.end_time}] {text}")
except exceptions.ClientRequestException as exc:
    print("客户端错误:")
    print("  status_code:", exc.status_code)
    print("  error_code:", exc.error_code)
    print("  error_msg:", exc.error_msg)
    raise SystemExit(1)
except exceptions.ServerResponseException as exc:
    print("服务端错误:")
    print("  status_code:", exc.status_code)
    print("  error_msg:", exc.error_msg)
    raise SystemExit(1)