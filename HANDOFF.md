# shengjian 部署交接文档（HANDOFF）

> 交接日期：2026-12-11 ｜ 分支：`tiff` ｜ 交接对象：接手部署与演示的同学

## 一、代码改动清单（5 个提交）

| 提交 | 内容 |
| --- | --- |
| `d420ed8` | ECS 部署配置：Dockerfile、docker-compose（app+Caddy HTTP 80）、Caddyfile、`.env.ecs.example` |
| `d9eb75b` | **函数化改造（核心，11 文件 +694 行）** |
| `565210e` | 安全修复：误提交的 RDS 密码移出仓库，`.gitignore` 补 `.env.function` |
| `45e06a6` | Dockerfile 修复：uvicorn 显式绑 `0.0.0.0:8000`（原绑 127.0.0.1 导致端口映射失败） |
| `799579e` | `scripts/set_cors.py`：API 方式配置 OBS 桶跨域（控制台 UI 找不到跨域规则时的备选） |

**`d9eb75b` 核心改造明细：**

- `app/database.py`：SQLite / MySQL 双后端（环境变量 `APP_DB_BACKEND=sqlite|mysql`），SQL 统一 `?` 占位符、MySQL 运行时翻译 `%s`，MySQL 版 DDL（VARCHAR 主键 + utf8mb4），自写连接池（自动重连）
- `app/main.py`：local / obs 双存储模式（`APP_STORAGE_MODE=local|obs`）；obs 模式下上传改为预签名两步直传 OBS（`POST /api/uploads/presign` → 前端 PUT → `POST /api/uploads/confirm`）；视频/音频播放接口 302 重定向 OBS 预签名 URL；新增 `GET /api/config` 供前端判断上传模式
- `app/cloud.py`：OBS 预签名 PUT/GET、上传/下载/删除对象、ObsClient 单例复用
- `static/app.js`：按 `upload_mode` 分支的两步直传（带进度）；`static/project.js`：轮询 1.5s → 4s
- `tests/test_app.py`：+3 测试（共 21 个全绿）；`requirements.txt`：+PyMySQL
- `.env.function.example`：函数部署配置模板

## 二、已建好的云资源（区域：华北-北京四 cn-north-4）

| 资源 | 关键信息 |
| --- | --- |
| RDS for MySQL（试用） | 内网 `192.168.0.213:3306`，管理员账号 `root`，库 `shengjian`，密码已重置（见交接清单） |
| OBS 桶 | `shengjian-media-8k2f`（标准存储、私有、播放走预签名 URL 302） |
| SWR 镜像 | `swr.cn-north-4.myhuaweicloud.com/shengjian-org/shengjian:v1` |
| FunctionGraph 函数 | `shengjian`（容器镜像 http，监听 8000 / 2048MB / 600s）——已建但**暂不使用**，保留为答辩亮点，勿删 |
| AK/SK | `credentials.csv`（`HUAWEI_AK` / `HUAWEI_SK`） |

## 三、交接物品清单（要从前任手里拿到的东西）

1. 华为云账号登录方式（或 IAM 子账号）
2. **RDS 新密码**（重置后的，当面/私下交付，不进任何文件）
3. `credentials.csv`（AK/SK）
4. `HUAWEI_PROJECT_ID`：控制台「我的凭证 → 项目列表」→ 华北-北京四行的 32 位十六进制 ID
5. 项目根目录的 **`.env.function`**（真实配置文件，未入库，直接拷贝）
6. GitHub 仓库协作者权限：`github.com/18713176250-cloud/shengjian`（Public），分支 `tiff`
7. 应用演示密码（`APP_DEMO_PASSWORD` 的值，16 位以上）

## 四、接下来要做什么（按顺序）

1. **验证 OBS 跨域规则（CORS）**
   - 控制台：桶详情 → 「基础配置」→ 子项「跨域规则」→ 确认存在规则（允许来源 `*`、方法 GET/PUT/HEAD、允许头 `*`）
   - 或跑脚本：填好 `.env.function` 的 AK/SK 后执行 `python scripts/set_cors.py`，输出 `setBucketCors status: 200` 即成功
2. **领免费 ECS/Flexus**
   - 免费试用页每天 0 点放名额（选北京四）；领不到可用积分兑代金券购买（2核4G、Ubuntu 22.04、系统盘 40GB、北京四）
3. **ECS 部署**
   ```bash
   curl -fsSL https://get.docker.com | sh
   # SWR 控制台「生成登录指令」后执行 docker login
   docker pull swr.cn-north-4.myhuaweicloud.com/shengjian-org/shengjian:v1
   git clone -b tiff <仓库地址> && cd shengjian
   cp .env.function.example .env.function   # 填入交接清单里的全部真实值
   # 安全组：放行 TCP 80（访问）与 22（SSH，限管理 IP）
   docker compose --env-file .env.function up -d
   ```
   环境变量必须包含：`APP_DB_BACKEND=mysql`、`APP_STORAGE_MODE=obs`、`MYSQL_HOST=192.168.0.213`、`MYSQL_USER=root`、`MYSQL_PASSWORD=<新密码>`、`MYSQL_DATABASE=shengjian`、`APP_STORAGE_MODE=obs`、`OBS_BUCKET=shengjian-media-8k2f`、`HUAWEI_AK/SK/PROJECT_ID/REGION`、`APP_DEMO_USERNAME=judge`、`APP_DEMO_PASSWORD`
4. **验证**
   - `curl http://127.0.0.1:8000/api/health` → 必须返回 `"ffmpeg_available": true`
   - 浏览器打开 `http://EIP` → Basic 认证输入 judge/密码 → 走通「上传 → 提取音频 → 转写 → 导出 SRT」
5. **交付评委**：把 ECS 公网 IP 发给比赛方

## 五、关键坑位（务必先读）

1. **FunctionGraph 没有免费的函数 URL**：HTTP 唯一触发器是 APIG，基础版 **¥2960/月起**——不要再尝试用函数做公网入口；函数/SWR 镜像保留，答辩可讲「函数化改造」架构
2. **OBS V2 签名**：PUT 预签名必须把 `Content-Type` 纳入签名且前端 XHR 发送同值头（代码已处理，勿改动相关逻辑）
3. **仓库是 Public 且 git 历史里有旧密码**（旧密码已重置作废）——今后凭据只允许出现在两个地方：本地 `.env.function` 和云控制台环境变量
4. **数据库连通前提**：ECS 必须与 RDS 同 VPC（内网 `192.168.0.213` 才可达）；函数/容器实例同理
5. **转码依赖**：`/api/health` 返回 `ffmpeg_available: false` 说明镜像内 ffmpeg 异常，勿交付

---

架构一句话：FastAPI 双模式应用（SQLite/MySQL × 本地盘/OBS），演示部署 = ECS(从 SWR 拉镜像) + RDS for MySQL + OBS + SIS 转写，全链路无本地状态。
