#!/usr/bin/env bash
# 启动「声见」服务（Linux / 华为云 AI 开发者空间 等非 Docker 环境）
#
# 华为云 VPC/K8s 内网调 SIS 会报 401 SIS.0035（内网客户端须走 VPC 端点）；
# /etc/hosts 在 pod / 容器重启后会重置，所以每次启动前都先修一遍（幂等）。
#   python scripts/fix_sis_hosts.py  → 把 sis-ext 指向公网 IP，让 SIS 走公网出口
#
# 用法：
#   bash scripts/run.sh          # 或 chmod +x scripts/run.sh && ./scripts/run.sh
set -euo pipefail
cd "$(dirname "$0")/.."

if ! python scripts/fix_sis_hosts.py; then
  echo "[warn] 未成功改写 /etc/hosts（可能需要 sudo）。SIS 转写可能报 401，声音事件识别不受影响。" >&2
fi

exec python -m app.main