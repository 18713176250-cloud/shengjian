# 声见 · 部署与运维文档（AI 开发者空间 + ECS）

> 适用：把「声见」部署/维护在华为云「AI 开发者空间（DevSpace）」与「ECS」两套环境。代码仓库 `https://github.com/18713176250-cloud/shengjian`。

## 0. 两套环境分工

| 环境 | 定位 | 角色 |
|---|---|---|
| **AI 开发者空间（持久化版）** | openEuler 22.03 LTS / arm64，无 Docker，裸装 Python | **赛题要求的"应用运行在 AI 开发者空间"的正式部署**；本地 YAMNet + 云 OBS/SIS 全功能 |
| **对外演示入口** | DevBridge 匿名隧道 → 映射空间 `:8000` | 别人点开 = 真正用空间里的服务（临时，≤720h，会掉需重建） |
| **ECS（117.78.1.240）** | Ubuntu / x86_64 / Docker | 备用/独立部署；7×24 常驻、匿名公网（但不体现"用空间"） |

> 原则：空间=服务本体（合规）；匿名隧道=空间的公网门；ECS=备用兜底。

## 1. AI 开发者空间（DevSpace）

### 1.1 入口与版本（⚠️ 必选持久化版）
- 入口：`https://devstation.developer.huaweicloud.com/aidevspace`
- 页面两个按钮：**进入体验版**（临时，关机即弃、环境清空）/ **进入持久化版**（关机不丢，**选这个**）。
- 选错体验版会出现"项目莫名消失、隧道 404/502"。

### 1.2 环境规格
- openEuler 22.03 LTS，**aarch64 (arm64)**，root + 免密 sudo，Python 3.11.16，dnf 包管理，**无 Docker**。

### 1.3 首次部署（持久化版，一次性）
```bash
# 系统依赖（ffmpeg 抽音/渲染 + 中文字体防豆腐块）
sudo dnf install -y git ffmpeg google-noto-sans-cjk-ttc-fonts

# 拉代码（github 直连可能卡，用 codeload tarball 备用）
git clone https://github.com/18713176250-cloud/shengjian.git ~/shengjian
# 备用： curl -L https://codeload.github.com/18713176250-cloud/shengjian/tar.gz/refs/heads/main -o s.tar.gz && tar -xf s.tar.gz

cd ~/shengjian && python3 -m venv .venv && source .venv/bin/activate

# ⚠️ arm64 依赖关键：全程 --no-deps，绝不 pip install -r requirements.txt
pip install tensorflow-aarch64==2.16.1            # arm64 版 TF（不是通用 tensorflow）
pip install tensorflow-hub==0.16.1 tf-keras==2.16.0 --no-deps
pip install numpy==1.26.4 "protobuf<5"            # 与 TF2.16 兼容
# setuptools 新版删了 pkg_resources，会使 tensorflow_hub 导入失败 → 降级
pip install "setuptools<81"
# 应用依赖（安全清单）
pip install "fastapi==0.115.6" "uvicorn[standard]==0.34.0" "python-multipart==0.0.20" \
  "python-dotenv==1.0.1" "httpx==0.28.1" "huaweicloudsdkcore==3.1.224" \
  "huaweicloudsdksis==3.1.224" "esdk-obs-python==3.26.6" "qrcode"

# YAMNet 模型（走 hf-mirror 下到 storage/models/yamnet/v1）
python scripts/download_yamnet.py
```

### 1.4 `.env` 要点
- 凭证用**本机 `.env` 里的真实值**（平台自动注入的 `HW_ACCESS_KEY/HW_SECRET_KEY` 是**无效占位**）：
  - `HUAWEICLOUD_ACCESS_KEY` / `HUAWEICLOUD_SECRET_KEY`（或 `HUAWEI_AK/HUAWEI_SK`，两种名都认）
  - `HUAWEICLOUD_PROJECT_ID`、`HUAWEICLOUD_REGION=cn-north-4`
  - `OBS_BUCKET=shengjian`、`OBS_ENDPOINT=obs.cn-north-4.myhuaweicloud.com`
- ffmpeg：**`FFMPEG_PATH=ffmpeg`、`FFPROBE_PATH=ffprobe`**（**不要**用 Windows 的 `C:/...`）。
- SIS 端点由 SDK 按 region 解析（`SIS_ENDPOINT` 不生效，可留空）。

### 1.5 启动 / 停止 / 健康
```bash
# 启动（会自动先修 SIS hosts 再起服务）
source .venv/bin/activate && bash scripts/run.sh
# 后台启动
nohup bash scripts/run.sh > /tmp/shengjian.log 2>&1 &
# 健康检查（ffmpeg/ffprobe/yamnet/render 全 true 才行）
curl -s localhost:8000/api/health
# 停止：按端口找 PID 再 kill（别用 pkill -f app.main，会误杀执行脚本的 shell）
ss -ltnp | grep :8000
```

### 1.6 注意事项（空间）
- **必须持久化版**；体验版关机清空，项目会丢。
- **SIS 401 / SIS.0035**：内网客户端只允许走 VPC 端点。`scripts/fix_sis_hosts.py`（run.sh 自动调用）把 `sis-ext.cn-north-4.myhuaweicloud.com` 指向其**公网 IP**（DoH 动态解析，兜底 119.3.251.87），让 SIS 走公网即通。`/etc/hosts` **易失**，pod/容器重启后需再跑（run.sh 已内置）。
- **持久化 ≠ 一直在线**：关机后环境/数据保留，但服务进程停；重开要 `bash scripts/run.sh` 启动。
- **空间直连 URL（`...workspace.developer.huaweicloud.com`）需登录**，匿名 401，不能当公开演示链接。
- **对外演示用 DevBridge 匿名隧道**（allowAnonymous、≤720h）映射 `:8000`；隧道会掉，掉了重建（服务在持久空间不丢、不必重装）。
- **项目隐私**：`/api/projects` 匿名可列全部项目。对外**只发放映页** `/watch/<作品id>`、不发首页；测试项目要删（**无 DELETE API**，直接清库+文件，SQLite 需 `PRAGMA foreign_keys=ON` 才级联）。
- 空间**计费**，演示结束按需停机。

## 2. ECS（117.78.1.240:8000）

### 2.1 环境
- 华为云 ECS（Ubuntu / x86_64）+ Docker；EIP `117.78.1.240`；容器 `shengjian:8000`。
- 代码 `/root/shengjian`；数据卷 `/opt/shengjian/storage`、`/opt/shengjian/evaluation`。
- 安全组：放行 **8000**（演示期源 `0.0.0.0/0`）、**22**（收紧到本机出口 IP）。

### 2.2 部署 / 更新
```bash
# 代码更新后：必须重建镜像 + 重建容器（容器跑的是镜像里 COPY 的代码）
cd /root/shengjian && git pull
docker build -t shengjian .
docker run -d --name shengjian --restart no -p 8000:8000 \
  --add-host sis-ext.cn-north-4.myhuaweicloud.com:119.3.251.87 \
  --env-file .env \
  -v /opt/shengjian/storage:/app/storage \
  -v /opt/shengjian/evaluation:/app/evaluation \
  shengjian
# 模型
docker exec shengjian python scripts/download_yamnet.py
```

### 2.3 `.env` / 容器要点
- `APP_HOST=0.0.0.0`（否则容器只监听回环，宿主机连不上）。
- **删掉** Windows 专属项：`FFMPEG_PATH/FFPROBE_PATH`（用镜像内置 ffmpeg/ffprobe）、`APP_DATABASE_PATH`（用 /app/storage）。
- `--add-host` 指 SIS 公网 IP 解决 `SIS.0035`；OBS 仍走内网。
- Dockerfile 需装 `fonts-noto-cjk` + `deploy/fonts/99-cjk-alias.conf`（否则字幕豆腐块）。

### 2.4 注意事项（ECS）
- **改代码必须 rebuild 镜像/重建容器**，光 `git pull` 不生效（容器跑镜像内代码）。小改可临时 `docker cp` + `docker restart`（下次重建会丢）。
- `deb.debian.org` 跨境慢 → 用华为云 apt 镜像；`docker.io` 拉取超时 → 配 `registry-mirrors`；构建用 **tmux** 防 SSH 断线杀。
- **境外 VPN 会导致本机访问 ECS 公网失败**（关 VPN 再访问）；**服务器内 `curl 自己 IP` 不经安全组**，不能证明外网放行。
- 演示结束按需停容器 / 删 ECS / 释放 EIP（**计费**）。

### 2.5 访问 / 运维
- 演示：`http://117.78.1.240:8000`（关 VPN；安全组放行 8000）
- 健康：`curl http://117.78.1.240:8000/api/health`
- 登录：`ssh root@117.78.1.240`（密码/密钥）

## 3. 改东西后的上线流程（三环境）
1. 本地：改代码 → 自测 → `git commit` + `git push`（走本机代理 7890）。
2. **本机**：重启 uvicorn；前端 `player_template.html` `/watch` 每次读文件（刷新即生效）。
3. **空间**：`git pull` → `bash scripts/run.sh`（依赖/模型变了才重装）。
4. **ECS**：`git pull` → `docker build` → 重建容器。
5. 数据（`storage/`：歌词库、.db、评测、放映包、视频）**不走 git**，需单独传；成片/放映包是**快照**，改了要**重新导出/生成**。

## 4. 常见坑速查
| 症状 | 原因 | 解法 |
|---|---|---|
| 字幕全是黑方块 | 服务器缺中文字体 | 装 fonts-noto-cjk + fontconfig 别名（容器字体 6→36） |
| 转写 401"未开通" | 实为内网 `SIS.0035`，代码误报 | `--add-host`(ECS)/`fix_sis_hosts.py`(空间) 指 SIS 公网 IP |
| 字幕错字成片/放映包不变 | 歌词库没同步 / 成品是快照 | 同步 `storage/lyrics/*.timed.json` 并重转；重新导出 |
| 改完没生效 | git≠部署 / 容器跑镜像代码 | 对应环境 pull+重建/重启 |
| arm64 装不上 TF / hub 报 sobol | 装了通用 tensorflow 2.21 | 用 tensorflow-aarch64 + 全程 `--no-deps` |
| tensorflow_hub 导入失败 pkg_resources | 新版 setuptools 去掉 pkg_resources | `pip install "setuptools<81"` |
| 别人能看到历史项目 | 匿名 `/api/projects` 列全部 | 对外只发 `/watch/<id>`；删测试项目 |

## 5. 安全与计费
- AK/SK 明文在 `.env`（.gitignore 排除、不进 git）；长期建议轮换/临时凭证。
- 匿名隧道=公开（任何人可访问），演示完关闭；空间与 ECS 均计费，结束按需停机/释放。