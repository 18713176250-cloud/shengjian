"""一次性脚本：为 OBS 桶设置 CORS 规则（浏览器直传必需）。

用法：先在 .env.function 里填好 HUAWEI_AK / HUAWEI_SK / OBS_BUCKET，
然后运行：python scripts/set_cors.py
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

# 先加载 .env.function（真实凭据所在），再让 app.config 读取
load_dotenv(Path(__file__).resolve().parents[1] / ".env.function", override=True)

from obs import CorsRule, ObsClient  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import HUAWEI_AK, HUAWEI_SK, OBS_BUCKET, OBS_ENDPOINT  # noqa: E402


def main() -> None:
    if not (HUAWEI_AK and HUAWEI_SK and OBS_BUCKET):
        print("请先在 .env.function 中填写 HUAWEI_AK、HUAWEI_SK、OBS_BUCKET")
        sys.exit(1)

    client = ObsClient(
        access_key_id=HUAWEI_AK,
        secret_access_key=HUAWEI_SK,
        server=f"https://{OBS_ENDPOINT}",
    )

    from obs import CorsRule

    cors_rule = CorsRule(
        id="shengjian-direct-upload",
        allowedOrigin=["*"],
        allowedMethod=["GET", "PUT", "HEAD"],
        allowedHeader=["*"],
        maxAgeSecond=3600,
    )

    response = client.setBucketCors(OBS_BUCKET, [cors_rule])
    print("setBucketCors status:", response.status)
    if response.status < 300:
        print("CORS 配置成功，浏览器直传可用了。")
    else:
        print("失败：", response.reason, getattr(response, "errorMessage", ""))


if __name__ == "__main__":
    main()
