# 声见

面向听障用户的视频无障碍制作平台。当前版本支持上传和预览 MP4、提取音频、调用华为云 SIS 生成带时间戳的语音转写字幕，并在网页中校对字幕、导出 SRT。

视频、提取后的 WAV 和项目数据库保存在本机。使用语音转写时，WAV 会上传到配置的华为云 OBS，再由 SIS 识别；未配置云端凭据时，本地上传、预览和音频提取仍可使用，但不能转写。当前不提供用户登录、说话人识别、声音事件识别或字幕烧录。

## 功能与限制

- 仅接受 `.mp4` 文件，并通过 FFprobe 检查真实封装格式，而非只检查扩展名。
- 单文件最大 100 MB，视频最长 180 秒，必须同时包含视频流和音轨。
- 上传文件以 UUID 重命名，用户文件名仅用于界面展示，不参与存储路径或命令拼接。
- FFmpeg 后台提取第一条音轨，输出 16 kHz、单声道、16 位 PCM WAV。
- SQLite 保存项目、任务和字幕片段；重启后历史项目仍在。
- 配置华为云 AK、SK、项目 ID 和 OBS 桶后，可提交 SIS 语音转写任务，并将结果保存为带时间戳的字幕片段。
- 字幕可在项目页逐段校对，支持导出 SRT；重新转写会覆盖当前字幕。
- 重启时将未完成的提取或转写任务标记为失败；提取音频可重试，转写可在保留已有 WAV 的情况下重试。
- 当前没有说话人识别、声音事件检测、视频字幕预览或字幕烧录功能。

## 项目目录

```text
shengjian/
├─ app/
│  ├─ __init__.py
│  ├─ config.py          # 本地路径、限制和 FFmpeg 配置
│  ├─ database.py        # SQLite 表结构及项目/任务操作
│  ├─ integrations.py    # OBS、SIS、声音事件检测的 Protocol 接口
│  ├─ cloud.py           # 华为云 OBS 上传与 SIS 转写
│  ├─ main.py            # FastAPI 接口、静态页面和后台任务
│  └─ media.py           # FFprobe 校验与 FFmpeg 音频提取
├─ static/
│  ├─ index.html         # 上传与历史项目首页
│  ├─ project.html       # 视频预览、音频提取、转写与字幕校对页面
│  ├─ styles.css         # 响应式中文界面样式
│  ├─ app.js             # 上传进度、拖放与历史列表
│  └─ project.js         # 项目加载、任务提交、状态轮询与字幕校对
├─ tests/
│  └─ test_app.py        # 媒体校验及 API 流程测试
├─ Dockerfile            # 安装 Python 依赖及 FFmpeg 的应用镜像
├─ docker-compose.yml    # ECS 单机应用与 HTTPS 入口
├─ Caddyfile             # 反向代理及自动 HTTPS
├─ .env.ecs.example      # ECS 公网部署配置模板
├─ .dockerignore         # 排除密钥、本地数据和开发文件
├─ storage/              # 首次运行自动创建，已被 Git 忽略
│  ├─ videos/            # UUID 命名的原始 MP4
│  ├─ audio/             # UUID 命名的 WAV
│  └─ shengjian.db       # 本地 SQLite 数据库
├─ .env.example          # 不含凭据的本地及华为云配置示例
├─ .gitignore
├─ requirements.txt
└─ README.md
```

## Windows + VS Code 环境准备

### 1. Python

建议使用 Python 3.11.9。安装时勾选 **Add Python to PATH**。在 VS Code 中打开本项目，再打开一个新的 PowerShell 终端：

```powershell
py -3.11 --version
```

### 2. FFmpeg 与 FFprobe

可以使用 Windows 包管理器安装：

```powershell
winget install --id Gyan.FFmpeg -e
```

安装后关闭并重新打开 VS Code 终端，让 PATH 生效，然后检查：

```powershell
ffmpeg -version
ffprobe -version
```

两条命令都应显示版本信息。如果手动安装，请将同时包含 `ffmpeg.exe` 和 `ffprobe.exe` 的 `bin` 目录加入系统 PATH；也可以在 `.env` 中分别设置两个可执行文件的完整路径。

### 3. 创建虚拟环境并安装依赖

在 VS Code 的 PowerShell 终端执行：

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

如果 PowerShell 禁止激活脚本，可在确认本机执行策略后，仅为当前用户设置：

```powershell
Set-ExecutionPolicy -Scope CurrentUser RemoteSigned
```

也可以不激活虚拟环境，直接使用 `.\.venv\Scripts\python.exe` 执行后续 Python 命令。

### 4. 本地配置

```powershell
Copy-Item .env.example .env
```

默认配置可运行本地媒体流程；云端密钥默认留空，填写华为云凭据后才能启用转写：

| 配置项 | 默认值 | 用途 |
| --- | --- | --- |
| `APP_HOST` | `127.0.0.1` | 监听地址，仅本机访问 |
| `APP_PORT` | `8000` | 服务端口 |
| `APP_DATA_DIR` | `storage` | 音视频保存目录 |
| `APP_DATABASE_PATH` | `storage/shengjian.db` | SQLite 文件 |
| `APP_MAX_FILE_BYTES` | `104857600` | 100 MB 上传限制 |
| `APP_MAX_DURATION_SECONDS` | `180` | 3 分钟时长限制 |
| `FFMPEG_PATH` | `ffmpeg` | FFmpeg 命令或完整路径 |
| `FFPROBE_PATH` | `ffprobe` | FFprobe 命令或完整路径 |
| `HUAWEI_AK` / `HUAWEI_SK` | 空 | 华为云访问密钥；启用转写时必填 |
| `HUAWEI_PROJECT_ID` | 空 | 华为云项目 ID；启用转写时必填 |
| `HUAWEI_REGION` | `cn-north-4` | SIS 所在区域 |
| `OBS_BUCKET` | `shengjian` | 用于存放待转写音频副本的 OBS 桶；启用转写时必填 |
| `OBS_ENDPOINT` | `obs.cn-north-4.myhuaweicloud.com` | OBS 服务地址 |
| `SIS_MODEL` | `chinese_16k_media` | SIS 转写模型 |
| `SIS_TIMEOUT_SECONDS` | `180` | 等待 SIS 结果的最长时间 |
| `SIS_POLL_INTERVAL_SECONDS` | `3` | 查询 SIS 任务状态的间隔 |
| `APP_ENV` | `development` | 运行环境；设为 `production` 时必须配置演示账号密码 |
| `APP_DEMO_USERNAME` / `APP_DEMO_PASSWORD` | 空 | 可选的 HTTP Basic 访问保护；生产环境必填 |

启用转写前，请在华为云准备有 OBS 上传和 SIS 调用权限的凭据及 OBS 桶，并按实际账号填写 `.env`。不要将真实密钥提交到版本库。发起转写后，音频会离开本机并上传至该 OBS 桶供 SIS 识别；当前实现不会自动删除 OBS 中的音频副本，请按需要配置桶的生命周期规则或手动清理。不配置这些凭据时，转写按钮不可用。

Windows 完整路径示例：

```dotenv
FFMPEG_PATH=C:\ffmpeg\bin\ffmpeg.exe
FFPROBE_PATH=C:\ffmpeg\bin\ffprobe.exe
```

### 5. 启动

```powershell
python -m app.main
```

终端出现启动日志后，用浏览器访问：

```text
http://127.0.0.1:8000
```

停止服务：在终端按 `Ctrl+C`。再次启动后，首页会从同一个 SQLite 数据库读取历史项目。

也可以在虚拟环境已激活时使用：

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

## 函数计算部署（FunctionGraph + RDS for MySQL + OBS）

无状态函数化方案：数据库迁移到 RDS for MySQL，视频与 WAV 全部存 OBS，函数内用自定义镜像（内置 FFmpeg）临时落盘处理后即弃。适合贴合比赛方「函数 + RDS + OBS」推荐组合。

代码已内置双模式开关，由环境变量控制，无需改代码切换：

| 环境变量 | 取值 | 说明 |
| --- | --- | --- |
| `APP_DB_BACKEND` | `sqlite` / `mysql` | 数据库后端；函数部署必须 `mysql` |
| `APP_STORAGE_MODE` | `local` / `obs` | 媒体存储；函数部署必须 `obs`（视频前端直传 OBS） |

配置模板见 `.env.function.example`。部署要点：

1. **RDS for MySQL**：创建实例与库 `shengjian`，函数需能访问其内网地址（同 VPC）
2. **OBS**：创建桶；首次启动后建表语句自动执行（`APP_DB_BACKEND=mysql` 时自动建 MySQL 版表结构）
3. **SWR**：把本仓库 Dockerfile 构建为镜像并推送到 SWR（`docker build -t shengjian . && docker push`）
4. **FunctionGraph**：创建「自定义镜像」HTTP 函数，监听端口 `8000`，注入 `.env.function.example` 中的环境变量；内存建议 ≥2048MB，执行超时建议 600 秒（FFmpeg 转码耗时）
5. **上传链路**：前端向函数请求预签名地址后直传 OBS（`POST /api/uploads/presign` → PUT OBS → `POST /api/uploads/confirm`），绕开网关 10MB 级请求体限制
6. **注意**：函数实例每次调用回收临时盘，确认 `/tmp` 可用空间 ≥300MB；前端轮询已放宽至 4 秒以节约调用额度

## ECS 公网部署（单机比赛演示）

仓库提供 Docker Compose 部署：FastAPI 和 FFmpeg 运行在 ECS 容器中，Caddy 提供反向代理与 HTTPS，SQLite 和上传的媒体文件保存在 ECS 持久化磁盘目录。此方案保留当前应用架构，不需要先创建 RDS 或 Redis；它是单机演示部署，不提供多实例高可用或用户间数据隔离。

### 1. 准备 ECS、域名和网络

- 准备一台可访问公网的 Linux ECS、弹性公网 IP（EIP）和域名。
- 将域名的 DNS A 记录指向 ECS 的 EIP，并等待解析生效。
- 安全组只对公网开放 TCP `80`、`443`；SSH `22` 仅允许你的管理 IP。应用容器的 `8000` 端口不发布到公网。
- 在 ECS 安装 Docker Engine 和 Docker Compose v2，并确认 `docker compose version` 可运行。

### 2. 配置应用

在 ECS 上获取项目代码，进入项目根目录后执行：

```bash
cp .env.ecs.example .env.ecs
```

编辑 `.env.ecs`，至少将 `DOMAIN` 改为实际域名，并为 `APP_DEMO_PASSWORD` 设置至少 16 个字符的随机密码。生产环境缺少账号/密码或密码过短时，应用会拒绝启动。文件包含密钥和口令，应限制读取权限：

```bash
openssl rand -hex 24
chmod 600 .env.ecs
```

要启用语音转写，还需填写华为云 `HUAWEI_AK`、`HUAWEI_SK`、`HUAWEI_PROJECT_ID` 和 `OBS_BUCKET`。未填写时，公网用户仍可上传视频和提取音频，但 SIS 转写不可用。转写会将 WAV 上传到 OBS，音频数据不再只保存在 ECS。

### 3. 创建持久化目录并启动

```bash
mkdir -p storage
sudo chown -R 10001:10001 storage
docker compose --env-file .env.ecs up --build -d
docker compose --env-file .env.ecs ps
docker compose --env-file .env.ecs logs -f app caddy
```

Caddy 以 HTTP 方式把 `80` 端口的流量转发到应用容器；没有域名时可直接用 `http://EIP` 访问。部署成功后浏览器会提示输入 `.env.ecs` 中配置的演示用户名和密码。

更新代码后重新构建并启动：

```bash
docker compose --env-file .env.ecs up --build -d
```

停止服务但保留项目数据：

```bash
docker compose --env-file .env.ecs down
```

不要添加 `-v` 参数，否则会删除 Caddy 保存的证书数据卷。视频、WAV 和 SQLite 数据库位于 ECS 的 `storage/` 目录；请定期备份此目录和 `.env.ecs`（备份文件应妥善保护）。ECS 或其磁盘损坏时，本方案本身不提供跨机器恢复。

### 公网演示的访问范围

演示账号使用 HTTP Basic 保护首页、静态文件、API 和 `/docs`；`/api/health` 保持公开，供健康检查使用。所有评委共享同一个演示账号和项目空间，因此彼此可以看到该空间中的项目。不要上传敏感或私人视频；若要支持独立用户和私密项目，需要进一步实现用户认证、项目授权和数据隔离。

## 使用流程

1. 在首页选择或拖入 MP4，点击“开始上传”。
2. 页面显示实际上传进度；服务端继续检查真实格式、时长、分辨率和音轨。
3. 校验通过后自动进入项目页，可播放原视频并查看媒体信息。
4. 点击“提取音频”，后台任务进入“已排队 / 正在后台提取”状态，页面每 1.5 秒读取一次真实状态。
5. 成功后显示 WAV 播放器和下载按钮；失败时显示中文原因，可重新提取。
6. 配置华为云后，点击“开始转写”；任务完成后可校对各段字幕并导出 SRT。

## 数据与任务状态

项目状态：

- `ready`：视频已校验，待提取音频。
- `extracting`：音频任务排队或执行中。
- `audio_ready`：音频提取成功。
- `transcribing`：语音转写任务正在执行。
- `transcribed`：语音转写完成并生成字幕片段。
- `failed`：音频提取失败或服务重启导致提取任务中断；转写失败时项目回到 `audio_ready`，可保留音频并重试。

任务状态：`queued` → `running` → `succeeded` / `failed`。每次提取或转写都会新增任务记录，不覆盖任务历史。应用使用进程内后台任务，不是可跨进程恢复的持久化任务队列；服务重启会将未完成任务标记为失败。

如需清空全部本地数据，先停止服务，再删除 `storage` 目录；下次启动会重新创建空目录和数据库。该操作不可恢复。

## 基础检查

```powershell
python -m compileall app tests
python -m unittest discover -s tests -v
node --check static/app.js
node --check static/project.js
```

其中 Python 测试使用临时目录，不读写正式的 `storage/shengjian.db`。测试中的媒体探测、音频生成和 SIS 转写使用模拟函数，用于验证 API、数据库、文件清理、字幕编辑及 SRT 导出流程；它们不能替代本机 FFmpeg 或华为云 OBS/SIS 的真实联调。

## API 概览

| 方法 | 地址 | 用途 |
| --- | --- | --- |
| `GET` | `/api/health` | 服务及 FFmpeg/FFprobe 可用性 |
| `GET` | `/api/projects` | 历史项目列表 |
| `POST` | `/api/projects` | 上传并校验 MP4 |
| `GET` | `/api/projects/{id}` | 项目与最近音频任务状态 |
| `POST` | `/api/projects/{id}/extract-audio` | 创建后台提取任务 |
| `POST` | `/api/projects/{id}/transcribe` | 创建华为云 SIS 转写任务 |
| `GET` | `/api/projects/{id}/segments` | 获取字幕片段 |
| `PATCH` | `/api/projects/{id}/segments/{segment_id}` | 修改字幕文本或时间范围 |
| `GET` | `/api/projects/{id}/subtitles.srt` | 下载 SRT 字幕 |
| `GET` | `/api/projects/{id}/video` | 原视频播放 |
| `GET` | `/api/projects/{id}/audio` | WAV 播放 |
| `GET` | `/api/projects/{id}/audio/download` | WAV 下载 |

FastAPI 自带接口文档位于 `http://127.0.0.1:8000/docs`。

## 常见问题

- **“未检测到 FFprobe / FFmpeg”**：确认两条版本命令均可在启动服务的同一个终端运行，并重新启动服务。
- **“文件的真实格式不是 MP4”**：扩展名改为 `.mp4` 不等于转码，请先用视频工具真正转换为 MP4。
- **“未检测到音轨”**：当前流程要求视频含音轨，无声视频不能进入提取步骤。
- **转写按钮不可用或提示云服务未配置**：检查 `.env` 中的 `HUAWEI_AK`、`HUAWEI_SK`、`HUAWEI_PROJECT_ID` 和 `OBS_BUCKET`，确认凭据有效且有对应服务权限，然后重启应用。
- **SIS 转写失败或超时**：确认 OBS 桶和区域配置正确、凭据权限可用，并检查网络及华为云服务状态；失败后可重新提交转写。
- **浏览器不能预览视频**：MP4 只是封装格式，内部编码也可能不受浏览器支持；音频提取仍可按任务结果判断。
- **端口被占用**：修改 `.env` 中的 `APP_PORT`，重新启动并访问对应端口。

## 已知范围与后续方向

`app/cloud.py` 已实现 OBS 音频上传和 SIS 语音转写；`app/integrations.py` 中的 `Protocol` 是接口声明，不代表声音事件检测等能力已接入。当前字幕只包含语音识别结果，不包含说话人信息或非语音声音描述，也不支持在视频中预览或烧录字幕。后续可在现有转写工作流上扩展这些无障碍功能。
