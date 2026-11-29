# 声见

面向听障用户的视频无障碍制作平台。第一阶段完成本地媒体流程（上传 MP4、预览、后台提取 16 kHz 单声道 WAV）；第二阶段在此之上接入**真实语音字幕**与**本地声音事件提示**，并提供逐句编辑与 SRT 导出。

## 第二阶段功能

- **语音转文字**：华为云 OBS 私有桶 + SIS 录音文件识别（异步任务）。逐句保存 `start_ms`、`end_ms`、`text`，不使用模拟文字冒充识别结果。
- **任务持久化**：提交成功后立即保存云端任务ID；服务重启时自动恢复仍可查询的云端任务，不重复提交。
- **字幕编辑**：修改文字与起止时间；保存时校验开始时间早于结束时间、范围不超过视频时长；刷新页面后修改仍在。
- **播放同步**：视频播放时按 `currentTime` 匹配当前时间段，显示对白与［掌声］等声效标签，并高亮对应列表行。
- **声音事件**：本地 YAMNet（521 类）逐窗口分类，按窗口步长映射到视频时间轴，经阈值、最短时长与相邻合并规则生成片段。第一版只启用掌声、笑声、敲门声、警报声、音乐五类中文标签。
- **导出**：分别下载对白 SRT、声效 SRT，以及按全部起止时间切分并合并重叠区间的联合 SRT（UTF-8，`00:00:01,200` 格式）。

本阶段仍不做登录、多用户、说话人区分与字幕烧录；模型未配置或加载失败时界面会显示具体原因，不会用预设事件冒充模型输出。

## 项目目录

```text
shengjian/
├─ app/
│  ├─ config.py          # 路径、限制、华为云与 YAMNet 配置
│  ├─ database.py        # SQLite 增量迁移、项目/任务/字幕/声效表
│  ├─ integrations.py    # OBS 上传、SIS 识别、YAMNet 推理
│  ├─ subtitles.py       # 时间格式、对白/声效/合并 SRT
│  ├─ sound_events.py    # 类别映射、窗口分数到时间片段
│  ├─ main.py            # FastAPI 接口、后台任务与重启恢复
│  └─ media.py           # FFprobe 校验与 FFmpeg 音频提取
├─ static/
│  ├─ index.html         # 上传与历史项目首页
│  ├─ project.html       # 视频、字幕、声音事件工作区
│  ├─ styles.css
│  ├─ app.js
│  └─ project.js         # 任务轮询、编辑保存、播放同步、导出
├─ tests/
│  └─ test_app.py        # API、迁移、时间格式、SRT 合并与回归测试
├─ storage/              # 首次运行自动创建，已被 Git 忽略
│  ├─ videos/
│  ├─ audio/
│  ├─ models/yamnet/     # YAMNet 权重缓存
│  └─ shengjian.db
├─ .env.example
├─ requirements.txt
└─ README.md
```

## 环境准备（Windows + VS Code）

### 1. Python

建议使用 Python 3.11（已验证 3.12 可运行同一份依赖）。安装时勾选 **Add Python to PATH**：

```powershell
py -3.11 --version
```

### 2. FFmpeg 与 FFprobe

```powershell
winget install --id Gyan.FFmpeg -e
ffmpeg -version
ffprobe -version
```

也可以手动安装，并把同时包含 `ffmpeg.exe`、`ffprobe.exe` 的 `bin` 目录加入 PATH，或在 `.env` 中填写完整路径。

### 3. 虚拟环境与依赖

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

`requirements.txt` 中包含 `tensorflow-cpu`（数百 MB）与 `tensorflow-hub`。首次安装请保持网络稳定；若 PowerShell 禁止激活脚本，可执行 `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`。

### 4. 本地配置

```powershell
Copy-Item .env.example .env
```

媒体与数据库默认即可运行。语音识别需要在 `.env` 中填入真实的华为云配置（见下一节）；声音检测无需云端凭据。

## 华为云语音识别配置

1. 在华为云控制台确认 **SIS 录音文件识别** 已开通，并准备一个 **OBS 私有桶**。不要把桶改为公开访问。
2. OBS 与 SIS 必须在**同一区域**（`HUAWEICLOUD_REGION`、`OBS_ENDPOINT`、`SIS_ENDPOINT` 保持一致）。
3. 创建具备 OBS 对象上传权限与 SIS 调用权限的 AK/SK，填写：

```dotenv
HUAWEICLOUD_ACCESS_KEY=你的AK
HUAWEICLOUD_SECRET_KEY=你的SK
HUAWEICLOUD_PROJECT_ID=你的项目ID
HUAWEICLOUD_REGION=cn-north-4
OBS_BUCKET=你的私有桶名
OBS_ENDPOINT=https://obs.cn-north-4.myhuaweicloud.com
SIS_ENDPOINT=https://sis.cn-north-4.myhuaweicloud.com
```

凭据只从环境变量或 `.env` 读取，不下发前端、不写入日志、不进入提交包。缺少任一必填项时，“生成字幕”接口会返回 503 并说明缺少哪些配置。

识别流程：后端上传 WAV 到 OBS → 提交 SIS 异步任务（保存云端任务ID）→ 按 `SIS_POLL_INTERVAL_SECONDS` 轮询结果 → 将逐句时间戳（毫秒）写入字幕表。`SIS_TIMEOUT_SECONDS` 控制总超时，查询失败连续超过 `SIS_MAX_QUERY_FAILURES` 次任务失败，可手动重试。

## 声音事件检测（YAMNet）

- 模型：`https://tfhub.dev/google/yamnet/1`，521 类，输入 16 kHz 单声道浮点波形（WAV 的 int16 采样值除以 32768）。
- 首次检测会下载并缓存权重到 `storage/models/yamnet`；离线环境可将模型解压后填写 `YAMNET_LOCAL_MODEL_DIR`。
- 时间换算：窗口 960 ms、步长 480 ms，逐窗口保留分类分数，不使用整段视频单一最高类别。
- 可调参数：`YAMNET_MERGE_GAP_MS`（合并间隔）；`YAMNET_SCORE_THRESHOLD` 与 `YAMNET_MIN_EVENT_MS` 留空时使用按类别内置的默认值（敲门声最短 150 ms，避免短促敲门被过滤）；按标签覆盖用 `YAMNET_LABEL_THRESHOLDS` / `YAMNET_LABEL_MIN_MS`（JSON）。分类分数不等于准确率，需用真实样本调试误报与漏报。
- 中文映射：Applause/Clapping→掌声，Laughter→笑声，Knock→敲门声，Alarm/Alarm clock/Siren→警报声，Music 系列→音乐。

## 启动与使用

```powershell
python -m app.main
```

访问 `http://127.0.0.1:8000`。项目页流程：

1. 上传 MP4 → 自动校验格式、时长与音轨。
2. 点击“提取音频”，等待 WAV 就绪。
3. 点击“生成字幕”，界面显示排队、识别中、成功或失败的真实状态；失败显示原因并可重试。
4. 点击“检测声音”，生成［掌声］等事件片段。
5. 在列表中修改文字、标签或时间，点击“保存修改”；播放视频可看到同步提示。
6. 下载对白 SRT、声效 SRT 或合并 SRT。

## 数据与任务状态

- 项目状态：`ready` → `extracting` → `audio_ready` / `failed`（仅表示媒体与音频流程）。
- 任务状态：`queued` → `running` → `succeeded` / `failed`，每次点击新增任务记录。
- 语音识别任务额外保存 `cloud_task_id` 与 `attempts`；重启后若云端任务仍在，自动继续查询。
- 声音检测与字幕失败只写入任务错误，不覆盖项目状态。
- 数据库升级通过 `ALTER TABLE` 增量迁移，保留原有项目与音频。清空全部数据需先停止服务再删除 `storage`，操作不可恢复。

## API 概览

| 方法 | 地址 | 用途 |
| --- | --- | --- |
| `GET` | `/api/health` | 服务、FFmpeg、云端配置与模型可用性 |
| `GET` | `/api/projects` | 历史项目列表 |
| `POST` | `/api/projects` | 上传并校验 MP4 |
| `GET` | `/api/projects/{id}` | 项目、三类任务状态与可用性 |
| `POST` | `/api/projects/{id}/extract-audio` | 创建音频提取任务 |
| `POST` | `/api/projects/{id}/transcribe` | 提交真实语音识别任务 |
| `POST` | `/api/projects/{id}/detect-sound-events` | 提交本地声音检测任务 |
| `GET` | `/api/projects/{id}/subtitles` | 逐句字幕列表 |
| `PUT` | `/api/projects/{id}/subtitles` | 校验并保存字幕编辑 |
| `GET` | `/api/projects/{id}/subtitles.srt` | 下载对白 SRT |
| `GET` | `/api/projects/{id}/sound-events` | 声音事件列表 |
| `PUT` | `/api/projects/{id}/sound-events` | 保存声音事件编辑 |
| `DELETE` | `/api/projects/{id}/sound-events/{event_id}` | 删除误识别事件 |
| `GET` | `/api/projects/{id}/sound-events.srt` | 下载声效 SRT |
| `GET` | `/api/projects/{id}/merged.srt` | 下载对白与声效合并 SRT |
| `GET` | `/api/projects/{id}/video` | 原视频播放 |
| `GET` | `/api/projects/{id}/audio` | WAV 播放 |
| `GET` | `/api/projects/{id}/audio/download` | WAV 下载 |

FastAPI 自带接口文档位于 `http://127.0.0.1:8000/docs`。

## 验收步骤

第一轮（语音字幕）：用现有约 122 秒视频完成“生成字幕 → 真实返回逐句结果 → 同步预览 → 修改保存 → 下载 SRT”。再验证无凭据（503 中文提示）、权限错误、识别失败、重复点击（409）、服务重启恢复与原音频提取回归。

第二轮（声音事件）：准备掌声、敲门声、警报声等真实短音频，检测后核对误报、漏报与时间偏差，调整阈值与最短时长，确认短促敲门声未被长时长规则过滤。

第三轮（联合）：使用对白与声效同时出现的视频，确认两类提示同时显示、可分别导出、合并 SRT 在重叠区间正确切分。

保留测试视频、实际识别结果与导出的 SRT 作为验收证据；不要预先承诺未经测试的准确率。

## 基础检查

```powershell
python -m compileall app tests
python -m unittest discover -s tests -v
node --check static/app.js
node --check static/project.js
```

测试使用临时目录与模拟的云端/模型调用，不会读取正式数据库，也不消耗华为云配额；真实识别需要按上文配置后手动验证。

## 常见问题

- **“尚未配置华为云 OBS / SIS”**：补齐 `.env` 中的 AK/SK、项目ID、桶名并重启服务。
- **SIS 提交失败（HTTP 403/404）**：检查区域是否一致、SIS 是否开通、项目ID 是否正确、AK/SK 是否有对应权限。
- **OBS 上传失败**：确认桶为私有、桶名正确、`OBS_ENDPOINT` 区域与桶一致。
- **“声音检测模型不可用”**：确认 `tensorflow-cpu`、`tensorflow-hub` 已安装；首次运行需联网下载权重，或配置 `YAMNET_LOCAL_MODEL_DIR`。
- **声音事件为空**：阈值偏高或音频中没有目标类别；用真实样本调整 `YAMNET_LABEL_THRESHOLDS` 或 `YAMNET_SCORE_THRESHOLD`。
- **“未检测到 FFprobe / FFmpeg”**：确认版本命令与启动服务使用同一终端。
- **端口被占用**：修改 `.env` 中的 `APP_PORT`。

## 官方参考

- SIS 提交录音文件识别任务：<https://support.huaweicloud.com/api-sis/sis_03_0092.html>
- SIS 获取录音文件识别结果：<https://support.huaweicloud.com/api-sis/sis_03_0093.html>
- YAMNet 声音分类教程：<https://www.tensorflow.org/hub/tutorials/yamnet>