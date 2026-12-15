#!/usr/bin/env bash
# 「声见」从零一键部署脚本（干净 Linux 机器）
# 覆盖：系统依赖(ffmpeg/中文字体) + Python 依赖(arm64 自动用 tensorflow-aarch64) + YAMNet 模型 + .env
# 支持: openEuler(dnf) / Debian·Ubuntu(apt) × aarch64(arm64) / x86_64
# Windows 用户请按 README 手动步骤。
#
# 用法（干净机器）：
#   git clone https://github.com/18713176250-cloud/shengjian.git && cd shengjian
#   bash scripts/setup.sh      # 装环境（约几分钟）
#   # 编辑 .env 填华为云凭证
#   bash scripts/run.sh        # 修 SIS hosts + 启动，访问 http://127.0.0.1:8000
set -euo pipefail
cd "$(dirname "$0")/.."

ARCH="$(uname -m)"
echo "[setup] 架构: $ARCH"

# 1) 系统依赖：git + ffmpeg/ffprobe + 中文字体（防字幕豆腐块）
if command -v dnf >/dev/null 2>&1; then
  echo "[setup] dnf 安装 ffmpeg + Noto CJK"
  sudo dnf install -y git ffmpeg google-noto-sans-cjk-ttc-fonts 2>/dev/null \
    || sudo dnf install -y git ffmpeg-free google-noto-sans-cjk-fonts 2>/dev/null \
    || echo "[setup][warn] ffmpeg/字体安装可能未完全成功，请检查 'dnf install ffmpeg'"
elif command -v apt-get >/dev/null 2>&1; then
  echo "[setup] apt 安装 ffmpeg + fonts-noto-cjk"
  sudo apt-get update
  sudo apt-get install -y git ffmpeg fonts-noto-cjk
else
  echo "[setup][warn] 未识别包管理器，请手动安装 git / ffmpeg / 中文字体"
fi
echo "[setup] ffmpeg: $(command -v ffmpeg || echo '缺失!')  ffprobe: $(command -v ffprobe || echo '缺失!')"

# 2) 虚拟环境 + 基础工具
python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -m pip install --upgrade pip -i https://repo.huaweicloud.com/repository/pypi/simple/
python -m pip install -i https://repo.huaweicloud.com/repository/pypi/simple/ "setuptools<81"

PIP="python -m pip install -i https://repo.huaweicloud.com/repository/pypi/simple/"
APP_DEPS=(
  "fastapi==0.115.6" "uvicorn[standard]==0.34.0" "python-multipart==0.0.20"
  "python-dotenv==1.0.1" "httpx==0.28.1" "huaweicloudsdkcore==3.1.224"
  "huaweicloudsdksis==3.1.224" "esdk-obs-python==3.26.6" "qrcode"
)

# 3) Python 依赖：arm64 走已验证的安全组合；x86_64 直接按 requirements
if [ "$ARCH" = "aarch64" ] || [ "$ARCH" = "arm64" ]; then
  echo "[setup] arm64：安装 tensorflow-aarch64 安全组合（切勿装通用 tensorflow）"
  $PIP "tensorflow-aarch64==2.16.1"
  $PIP --no-deps "tensorflow-hub==0.16.1" "tf-keras==2.16.0"
  $PIP "numpy==1.26.4" "protobuf<5"
  $PIP "${APP_DEPS[@]}"
else
  echo "[setup] x86_64：按 requirements.txt 安装"
  $PIP -r requirements.txt
fi

# 4) YAMNet 模型（声音事件识别需要；走 hf-mirror）
python scripts/download_yamnet.py || echo "[setup][warn] YAMNet 模型下载失败，可稍后重试: python scripts/download_yamnet.py"

# 5) .env（首次从模板生成；Linux 下修正 ffmpeg 路径为系统命令）
if [ ! -f .env ] && [ -f .env.example ]; then
  cp .env.example .env
  sed -i '/^FFMPEG_PATH=/d;/^FFPROBE_PATH=/d;/^APP_DATABASE_PATH=/d' .env || true
  printf 'FFMPEG_PATH=ffmpeg\nFFPROBE_PATH=ffprobe\n' >> .env
  echo "[setup] 已生成 .env（请填写 HUAWEICLOUD_ACCESS_KEY/SECRET_KEY/PROJECT_ID/OBS_BUCKET 等）"
fi

echo ""
echo "[setup] === 完成 ==="
echo "下一步："
echo "  1) 编辑 .env，填华为云凭证（AK/SK、PROJECT_ID、OBS_BUCKET）"
echo "  2) bash scripts/run.sh   # 自动修 SIS hosts 并启动服务"
echo "  3) 打开 http://127.0.0.1:8000 ，curl /api/health 应为 status ok + yamnet_available true"