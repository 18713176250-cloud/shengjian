# 声见

面向听障用户的视频无障碍制作平台。当前版本支持上传 MP4、预览视频、提取音频，并在本机用 YAMNet 识别敲门、喇叭、猫叫等声音事件，区分说话、唱歌与音乐；语音转写按需调用华为云 SIS，唱歌段会加 ♪ 标记。字幕编辑器可拖拽调整字幕位置、时间、样式和声音事件，并导出影院版、竖屏版、纯字幕版和无障碍网页放映包。

## 功能与限制

- 仅接受 `.mp4` 文件，并通过 FFprobe 检查真实封装格式，而非只检查扩展名。
- 单文件最大 100 MB，视频最长 180 秒，必须同时包含视频流和音轨。
- 上传文件以 UUID 重命名，用户文件名仅用于界面展示，不参与存储路径或命令拼接。
- FFmpeg 后台提取第一条音轨，输出 16 kHz、单声道、16 位 PCM WAV。
- YAMNet 在本机识别声音事件，覆盖敲门、开关门、门铃、汽车喇叭、火车鸣笛、猫叫、狗叫、掌声、笑声、咳嗽、婴儿哭声、警报、警笛、电话铃声、玻璃碎裂、雷声、雨声等类别。音效与背景音乐事件会进入字幕校对列表，并与语音字幕一起导出。
- 事件被归类为 `speech`（说话）、`singing`（唱歌）、`music`（音乐）或 `sound`（音效）。唱歌覆盖字幕段达到阈值时，该段文本前后自动加 `♪`，显示为 `♪歌词♪`；背景音乐事件默认显示为 `[♪背景音乐♪]`；导出的 SRT 和字幕视频同样包含。
- 对白与歌词按阅读节奏自动分屏：每屏 8–12 个字，最多两行；长句优先在标点处断开，再按字数均衡切分。
- 声音事件不长时间占用字幕位：短音效最多停留 4 秒，并在下一条对白开始时消失；超过 8 秒的长事件（如背景音乐）只在开始时和结束前各提示一次，每次 4 秒。编辑器预览、SRT、导出视频和放映包使用同一套显示窗口。
- 项目页只保留一个“开始转写”按钮：首次点击会先提取音频，再自动识别声音并调用 SIS 转写；完成后自动进入字幕编辑器。已转写项目从首页或项目地址打开时直接进入编辑器。
- 字幕编辑器支持选择字幕、拖动位置、缩放字号、时间轴缩放与帧吸附、增删改、字体/颜色/描边/背景、字幕主题、声音章节、声音搜索、声效词典与声音情绪曲线配置。
- SRT 从字幕工程生成，会反映编辑器中的文本、时间与样式调整；导出视频和放映包使用同一份字幕工程。
- 同一份字幕工程可导出：影院版（完整字幕与声音事件）、竖屏传播版（1080×1920，自动裁剪与模糊背景）、纯字幕版（只保留对白与声效）、无障碍网页放映包（视频、字幕、事件时间轴、章节、搜索、主题、情绪曲线同页）。
- 声音情绪曲线由音频能量、过零率和事件时间轴生成，可在编辑器中配置显示/隐藏、颜色、高度和位置。
- 无障碍放映包为本地 zip：解压后双击 `index.html` 即可播放，支持按事件类型筛选、字幕搜索、点击事件跳转、音乐/唱歌标记开关和主题切换。
- 支持全局声效词典，把“敲门声”等标签替换成机构或个人的表达习惯。
- SQLite 保存项目、任务、字幕、声音事件、字幕工程和声效词典；重启后历史项目仍在。
- 重启时将未完成的任务标记为失败，可在项目页重新执行。
- 不登录，不做说话人分离。

## 最终成品

- **页面实时字幕**：只在项目页视频上叠加，用于校对预览，不单独作为交付物。
- **影院版 MP4**：完整字幕 + 声音事件，保留原分辨率。
- **竖屏传播版 MP4**：1080×1920，自动裁剪主体、模糊背景、字幕放大，适合短视频平台。
- **纯字幕版 MP4**：只保留对白、歌声和音效，适合二次剪辑。
- **无障碍放映包（zip）**：解压后双击 `index.html`，包含视频、字幕、声音事件时间轴、声音章节、搜索、主题切换和声音情绪曲线。
- **附带交付物**：SRT 文件，内容与字幕工程一致。

## 声音事件与唱歌判定

YAMNet 以约 0.96 秒窗口、0.48 秒步长输出 521 类 AudioSet 分数，代码把连续同标签帧合并为事件区间。默认阈值：

| 类别 | 默认阈值 | 最短事件 |
| --- | --- | --- |
| 音效 | 0.35 | 600 ms |
| 说话 | 0.40 | 600 ms |
| 唱歌 | 0.25 | 600 ms |
| 音乐 | 0.32 | 600 ms |

阈值、最短时长和区间合并间隔都可以在 `.env` 调整。真实录音通常比系统合成铃声更容易被识别；如果漏检，可先调低对应标签阈值，例如：

```dotenv
YAMNET_LABEL_THRESHOLDS={"敲门声":0.25,"猫叫":0.25,"汽车喇叭":0.3}
YAMNET_LABEL_MIN_MS={"敲门声":300}
```

字幕段的唱歌覆盖率（唱歌事件与字幕段重叠时长 / 字幕段时长）达到 `TRANSCRIPT_SINGING_OVERLAP_RATIO`（默认 0.35）时，文本前加 `♪`。

## 项目目录

```text
shengjian/
├─ app/
│  ├─ __init__.py
 │  ├─ config.py          # 路径、限制、FFmpeg、华为云与 YAMNet 配置
 │  ├─ cloud.py           # OBS 上传签名与 SIS 录音文件转写
 │  ├─ database.py        # SQLite/MySQL 项目/任务/字幕/声音事件
 │  ├─ integrations.py    # OBS、SIS、声音事件检测的接口约定
 │  ├─ audio_events.py    # YAMNet 加载、WAV 读取、事件聚合
 │  ├─ transcript.py      # 错字纠正、标点清理、唱歌 ♪ 标记
 │  ├─ subtitle_project.py # 字幕工程、主题、ASS 生成与声音章节
 │  ├─ emotion.py         # 声音情绪曲线分析
 │  ├─ package_builder.py # 无障碍网页放映包生成
 │  ├─ media.py           # FFprobe 校验与 FFmpeg 音频提取
 │  └─ main.py            # FastAPI 接口、静态页面与后台任务
 ├─ static/
 │  ├─ index.html         # 上传与历史项目首页
 │  ├─ project.html       # 视频预览与一键转写入口
 │  ├─ editor.html        # 字幕编辑器
 │  ├─ editor.css         # 编辑器样式
 │  ├─ editor.js          # 时间轴、拖动、样式、导出与词典
 │  ├─ player_template.html # 放映包模板
 │  ├─ styles.css         # 响应式中文界面样式
 │  ├─ app.js             # 上传进度、拖放与历史列表
 │  └─ project.js         # 一键转写流程、进度轮询与编辑器跳转
 ├─ scripts/
 │  ├─ test_sis.py        # 命令行验证 OBS/SIS 链路
 │  ├─ e2e_check.py       # 上传、提取、事件识别的端到端检查
 │  └─ make_test_video.ps1 # 生成带语音和铃声的测试 MP4
 ├─ tests/
 │  ├─ test_app.py        # API、数据库、转写与事件流程测试
 │  ├─ test_audio_events.py # 事件聚合、WAV 读取与转写后处理测试
 │  └─ test_subtitle_project.py # 字幕工程、ASS 与章节测试
 ├─ Dockerfile            # 安装 Python 依赖、FFmpeg 与 YAMNet 的应用镜像
 ├─ docker-compose.yml    # ECS 单机应用与 HTTPS 入口
 ├─ Caddyfile             # 反向代理及自动 HTTPS
 ├─ .env.ecs.example      # ECS 公网部署配置模板
 ├─ .env.function.example # 函数计算 + RDS 部署配置模板
 ├─ .dockerignore         # 排除密钥、本地数据和开发文件
├─ storage/              # 首次运行自动创建，已被 Git 忽略
│  ├─ videos/            # UUID 命名的原始 MP4
│  ├─ audio/             # UUID 命名的 WAV
│  ├─ renders/           # 影院版、竖屏版、纯字幕版 MP4
│  ├─ packages/          # 无障碍放映包 zip 与解压目录
│  ├─ emotion/           # 声音情绪曲线缓存
│  ├─ models/yamnet/     # 本地 YAMNet SavedModel
│  └─ shengjian.db       # 本地 SQLite 数据库
 ├─ .env.example          # 不含凭据的本地及华为云配置示例
├─ .gitignore
├─ requirements.txt
└─ README.md
```

## 快速开始（一键）

在干净机器上从零跑通：

```bash
python scripts/setup.py --run
```

脚本会自动：创建虚拟环境 → 安装依赖 → 下载 YAMNet 模型 → 创建 .env → 启动服务。

浏览器访问 `http://127.0.0.1:8000`。

## 公网部署

### Docker（HF Spaces / 任意容器平台）

```bash
docker build -t shengjian .
docker run -p 7860:7860 -e HUAWEICLOUD_ACCESS_KEY=... -e HUAWEICLOUD_SECRET_KEY=... \
  -e HUAWEICLOUD_PROJECT_ID=... -e OBS_BUCKET=... shengjian
```

Dockerfile 已配置端口 7860（HF Spaces 自动识别）。推送至 HuggingFace 仓库即可获得公网链接。

### 华为云 ECS（比赛加分）

1. 创建 ECS（Ubuntu 22.04，4 核 8G+），安全组开放 7860
2. 安装 Docker：`curl -fsSL https://get.docker.com | sh`
3. 构建并运行容器，通过环境变量传入华为云凭据

## Windows + VS Code 环境准备

### 1. Python

使用 Python 3.12（本机已验证）。安装时勾选 **Add Python to PATH**：

```powershell
py -3.12 --version
```

### 2. FFmpeg 与 FFprobe

安装后建议把 `ffmpeg.exe`、`ffprobe.exe` 放到固定目录，例如 `C:\ffmpeg\bin`，避免移动下载目录后失效。也可以在 `.env` 中分别设置两个可执行文件的完整路径：

```dotenv
FFMPEG_PATH=C:/ffmpeg/bin/ffmpeg.exe
FFPROBE_PATH=C:/ffmpeg/bin/ffprobe.exe
```

验证：

```powershell
C:\ffmpeg\bin\ffmpeg.exe -version
C:\ffmpeg\bin\ffprobe.exe -version
```

### 3. 创建虚拟环境并安装依赖

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

依赖包含 TensorFlow 与 tensorflow-hub，安装包较大；YAMNet 推理在本机 CPU 上运行，首次加载模型约需数秒到十几秒。

### 4. YAMNet 模型

项目默认从 `storage/models/yamnet/<版本>/saved_model.pb` 加载离线模型，本机已包含该目录。若模型被删除，把 YAMNet SavedModel 解压到该位置，或在 `.env` 设置：

```dotenv
YAMNET_LOCAL_MODEL_DIR=D:/models/yamnet
```

模型目录必须同时包含 `saved_model.pb`、`variables/` 和 `assets/yamnet_class_map.csv`。没有本地模型时声音事件接口会返回 503。

### 5. 华为云 SIS 与 OBS

1. 在华为云创建 **私有** OBS 桶，区域与 SIS 一致（例如 `cn-north-4`），把桶名填入 `OBS_BUCKET`。
2. 准备具备 OBS 对象上传/签名和 SIS 录音文件识别权限的 AK/SK，填入 `.env`。
3. 可选：在 SIS 控制台创建热词表，把 ID 填入 `SIS_VOCABULARY_ID`，可显著改善人名、地名、专有名词的识别。
4. 当前 `OBS_BUCKET` 为空时，转写按钮会禁用并提示云未配置；声音事件识别不受影响。

### 6. 本地配置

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
| `APP_MODEL_DIR` | `storage/models` | 本地模型根目录 |
| `APP_MAX_FILE_BYTES` | `104857600` | 100 MB 上传限制 |
| `APP_MAX_DURATION_SECONDS` | `180` | 3 分钟时长限制 |
| `FFMPEG_PATH` | `ffmpeg` | FFmpeg 命令或完整路径 |
| `FFPROBE_PATH` | `ffprobe` | FFprobe 命令或完整路径 |
| `HUAWEICLOUD_ACCESS_KEY` | 空 | 华为云 AK |
| `HUAWEICLOUD_SECRET_KEY` | 空 | 华为云 SK |
| `HUAWEICLOUD_PROJECT_ID` | 空 | 华为云项目 ID |
| `HUAWEICLOUD_REGION` | `cn-north-4` | 区域，必须与 OBS 一致 |
| `OBS_BUCKET` | 空 | 私有 OBS 桶名 |
| `OBS_ENDPOINT` | `obs.cn-north-4.myhuaweicloud.com` | OBS 端点，可带或不带协议 |
| `OBS_OBJECT_PREFIX` | `shengjian/audio` | 对象键前缀 |
| `SIS_AUDIO_PROPERTY` | `chinese_16k_media` | SIS 领域模型 |
| `SIS_VOCABULARY_ID` | 空 | 热词表 ID |
| `SIS_TIMEOUT_SECONDS` | `900` | 转写总超时 |
| `SIS_POLL_INTERVAL_SECONDS` | `5` | 轮询间隔 |
| `SIS_MAX_QUERY_FAILURES` | `5` | 连续查询失败上限 |
| `YAMNET_SCORE_THRESHOLD` | `0.35` | 音效默认阈值 |
| `YAMNET_MIN_EVENT_MS` | `600` | 事件最短时长 |
| `YAMNET_MERGE_GAP_MS` | `500` | 同标签事件合并间隔 |
| `YAMNET_LABEL_THRESHOLDS` | 空 | 按标签覆盖阈值（JSON） |
| `YAMNET_LABEL_MIN_MS` | 空 | 按标签覆盖最短时长（JSON） |
| `TRANSCRIPT_SINGING_OVERLAP_RATIO` | `0.35` | 唱歌覆盖率阈值 |
| `TRANSCRIPT_CORRECTIONS` | 空 | 额外错字替换表（JSON） |
| `APP_ENV` | `development` | 运行环境；设为 `production` 时必须配置演示账号密码 |
| `APP_DEMO_USERNAME` / `APP_DEMO_PASSWORD` | 空 | 可选的 HTTP Basic 访问保护；生产环境必填 |
| `APP_DB_BACKEND` | `sqlite` | 数据库后端：`sqlite` 或 `mysql`（函数/RDS 部署） |
| `APP_STORAGE_MODE` | `local` | 媒体存储：`local` 或 `obs`（函数部署必需） |

启用转写前，请在华为云准备有 OBS 上传和 SIS 调用权限的凭据及 OBS 桶，并按实际账号填写 `.env`。不要将真实密钥提交到版本库。发起转写后，音频会离开本机并上传至该 OBS 桶供 SIS 识别；当前实现不会自动删除 OBS 中的音频副本，请按需要配置桶的生命周期规则或手动清理。不配置这些凭据时，转写按钮不可用。

旧的 `HUAWEI_AK` / `HUAWEI_SK` / `HUAWEI_PROJECT_ID` / `HUAWEI_REGION` 键仍兼容，优先使用 `HUAWEICLOUD_*`。

### 7. 启动

```powershell
python -m app.main
```

浏览器访问 `http://127.0.0.1:8000`。也可以用：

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

1. 首页选择或拖入 MP4，点击“开始上传”。
2. 项目页预览原视频，点击唯一的“开始转写”按钮。服务会依次提取 16 kHz 单声道 WAV、用本机 YAMNet 识别声音事件、调用华为云 SIS 转写，并给唱歌段加 `♪`。
3. 转写完成后自动进入字幕编辑器；再次打开已转写项目时也会直接进入编辑器。
4. 在字幕工作室中可拖动字幕调整水平/垂直位置，用滑块调整背景透明度，拖动右下角圆点缩放字号；还可拖动时间轴块调整起止时间、切换主题、配置声音情绪曲线、管理声音章节和声效词典。
5. 在编辑器中点击“导出影院版 / 导出竖屏版 / 导出纯字幕版 / 生成放映包”，完成后在下方下载。放映包解压后双击 `index.html` 即可分享。

## 转写准确度

当前采用四项措施：

1. 媒体领域模型 `chinese_16k_media`，适合影视、短视频中的对白与歌声。
2. 开启 `add_punc` 与 `digit_norm`，输出带标点、数字规范化的文本。
3. 热词表 `SIS_VOCABULARY_ID`，在华为云控制台维护人名、地名、术语。
4. 本地后处理：清理重复标点与中文间多余空格、合并明显 ASR 错字，并支持 `TRANSCRIPT_CORRECTIONS` 自定义替换。

```dotenv
TRANSCRIPT_CORRECTIONS={"因该":"应该","按装":"安装"}
```

`TRANSCRIPT_CORRECTIONS` 会在内置规则基础上追加或覆盖同名项；修改后需重启服务生效。

## 数据与任务状态

项目状态：`ready` → `extracting` → `audio_ready` → `transcribing` → `transcribed`，失败为 `failed`。

任务类型：

- `extract_audio`：FFmpeg 提取音频。
- `detect_events`：YAMNet 声音事件识别，不改变项目主状态。
- `transcribe`：SIS 转写，失败时项目回到 `audio_ready`，音频保留。
- `render_video`：把最新字幕与声音事件烧录为硬字幕 MP4，不改变项目主状态。

任务状态为 `queued` → `running` → `succeeded` / `failed`。每次操作新增任务记录，不覆盖历史。

清空全部本地数据：停止服务后删除 `storage` 目录，下次启动会重建空目录和数据库。该操作不可恢复。

## 基础检查

```powershell
python -m compileall app tests
python -m unittest discover -s tests -v
node --check static/app.js
node --check static/project.js
node --check static/editor.js
```

测试使用临时数据库，不读写正式 `storage/shengjian.db`；媒体探测、音频生成、SIS 与 YAMNet 在测试中使用模拟函数，真实 FFmpeg/YAMNet 链路需用实际视频验证。

## API 概览

| 方法 | 地址 | 用途 |
| --- | --- | --- |
| `GET` | `/api/health` | 服务、FFmpeg/FFprobe、YAMNet 可用性 |
| `GET` | `/api/projects` | 历史项目列表 |
| `POST` | `/api/projects` | 上传并校验 MP4 |
| `GET` | `/api/projects/{id}` | 项目、任务与事件统计 |
| `POST` | `/api/projects/{id}/start` | 一键提取音频并转写，完成后进入编辑器 |
| `POST` | `/api/projects/{id}/extract-audio` | 创建后台提取任务 |
| `POST` | `/api/projects/{id}/detect-events` | 创建声音事件识别任务 |
| `GET` | `/api/projects/{id}/events` | 声音事件列表 |
| `GET` | `/api/projects/{id}/subtitle-items` | 合并语音字幕与声音事件的校对列表 |
| `GET` | `/api/projects/{id}/subtitle-project` | 读取字幕工程（含样式与主题） |
| `PUT` | `/api/projects/{id}/subtitle-project` | 保存字幕工程 |
| `GET` | `/api/projects/{id}/chapters` | 自动声音章节 |
| `GET` | `/api/projects/{id}/emotion` | 声音情绪曲线数据 |
| `GET` | `/api/themes` | 字幕主题列表 |
| `GET/POST/DELETE` | `/api/lexicon` | 声效词典维护 |
| `POST` | `/api/projects/{id}/export/{variant}` | 导出 cinema / vertical / subtitle_only / package |
| `GET` | `/api/projects/{id}/export/{variant}/download` | 下载对应导出文件 |
| `PATCH` | `/api/projects/{id}/events/{event_id}` | 修改声音事件文本 |
| `POST` | `/api/projects/{id}/render-video` | 创建硬字幕视频导出任务 |
| `GET` | `/api/projects/{id}/video-with-subtitles` | 下载导出的硬字幕 MP4 |
| `POST` | `/api/projects/{id}/transcribe` | 创建 SIS 转写任务（自动检测唱歌段） |
| `GET` | `/api/projects/{id}/segments` | 字幕段列表 |
| `PATCH` | `/api/projects/{id}/segments/{segment_id}` | 修改字幕文本或时间 |
| `GET` | `/api/projects/{id}/subtitles.srt` | 导出 SRT |
| `POST` | `/api/uploads/presign` | 生成 OBS 直传预签名 URL（obs 存储模式） |
| `POST` | `/api/uploads/confirm` | 确认直传完成并入库（obs 存储模式） |
| `GET` | `/api/projects/{id}/video` | 原视频播放 |
| `GET` | `/api/projects/{id}/audio` | WAV 播放 |
| `GET` | `/api/projects/{id}/audio/download` | WAV 下载 |

FastAPI 接口文档位于 `http://127.0.0.1:8000/docs`。

## 常见问题

- **“未检测到 FFprobe / FFmpeg”**：确认 `.env` 路径存在，或两条版本命令可在启动服务的同一个终端运行。
- **声音事件一直失败或返回 503**：确认 `storage/models/yamnet/<版本>/saved_model.pb` 与 `assets/yamnet_class_map.csv` 存在，或设置 `YAMNET_LOCAL_MODEL_DIR`。
- **转写按钮禁用**：检查 `HUAWEICLOUD_ACCESS_KEY`、`HUAWEICLOUD_SECRET_KEY`、`HUAWEICLOUD_PROJECT_ID`、`OBS_BUCKET` 是否齐全。
- **SIS 返回 403 / 上传失败**：确认 AK/SK 有 OBS 与 SIS 权限，桶为私有桶，区域与 `HUAWEICLOUD_REGION` 一致。
- **SIS 返回 401 / not subscribe this service**：当前华为云账号尚未开通“语音交互服务 SIS”，请在控制台开通录音文件识别服务后重试。
- **转写错字多**：优先配置热词表；其次补充 `TRANSCRIPT_CORRECTIONS`。模型无法保证 100% 准确，仍需人工校对。
- **敲门/猫叫等未识别**：降低对应标签阈值或最短时长；系统合成铃声与真实环境录音的模型分数差异较大。
- **唱歌段没有 ♪**：降低 `TRANSCRIPT_SINGING_OVERLAP_RATIO`，或通过 `YAMNET_LABEL_THRESHOLDS` 降低“唱歌”阈值。
- **首次识别很慢**：TensorFlow 首次加载模型需要数秒到十几秒，后续任务会复用已加载模型。
- **端口被占用**：修改 `.env` 的 `APP_PORT` 后重启。
- **点击“导出字幕视频”没反应**：通常是仍在运行旧服务进程，或浏览器缓存了旧脚本。停止服务后重新运行 `python -m app.main`，再按 `Ctrl+F5` 强制刷新。访问 `/api/health` 应看到 `"render_video_available": true`，`/docs` 中应存在 `/api/projects/{id}/render-video`。
- **函数部署转写失败**：确认 `APP_DB_BACKEND=mysql`、`APP_STORAGE_MODE=obs`，RDS 可达，OBS 桶与函数同 VPC。

## 后续方向

说话人分离、字幕动画（卡拉 OK 逐字高亮）、多人协作校对、批量项目管理，以及基于词级置信度的自动纠错。
