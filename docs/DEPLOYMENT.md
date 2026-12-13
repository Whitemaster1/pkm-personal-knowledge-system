# PKM 个人知识管理系统部署与运维手册

本文档面向毕业设计答辩演示与多环境工程部署，详细说明本地开发环境搭建、Docker 三套编排方案（Lite / Prod / Test）、Nginx 反代与 SSE 流式关键配置、SimpleUI 后台兼容设置、健康检查及常见排障方法。

---

## 一、环境前置要求

| 组件 | 最低/推荐版本 | 用途说明 |
|---|---|---|
| **Python** | `3.12.x`（实测 `3.12.10`） | 后端 Django 5.2 + DRF + ChromaDB + RapidOCR 运行环境 |
| **Node.js & npm** | `Node 24.x`（实测 `v24.22.1`） | 前端 Vue 3 + TypeScript + Vite 6 开发与打包 |
| **Docker & Compose** | Docker `24+` / Compose `v2+`（实测 `29.6.1` / `v5.3.0`） | Lite / Prod / Test 容器化构建与编排 |
| **MySQL**（可选） | `8.0`（UTF8MB4） | 生产模拟环境数据库（由 `docker-compose.prod.yml` 自动拉起） |

> **硬件与资源建议**：`rapidocr-onnxruntime` 与 `chromadb` 均为轻量级 CPU 推理与嵌入式向量库，建议为容器或宿主机预留至少 `2 GB` 可用内存与 `2 GB` 磁盘空间。

---

## 二、本地开发环境启动（Windows / Linux）

### 2.1 后端环境准备与启动

在仓库 `backend/` 目录下配置 `.env`（可从 `backend/.env.example` 复制）：

```powershell
cd "d:\antigravity space\pkm\backend"
Copy-Item .env.example .env -ErrorAction SilentlyContinue
```

若尚未安装依赖，可通过虚拟环境安装 `requirements/dev.txt`：

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements/dev.txt
```

执行数据库迁移、创建管理员账号并启动开发服务：

```powershell
.\.venv\Scripts\python.exe manage.py migrate
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 0.0.0.0:8000
```

- 默认使用 `config.settings.dev` 与本地 `backend/db.sqlite3`。
- `DEBUG=True` 时，Django 会直接托管 `/static/` 与 `/media/`。
- 启动后可访问：
  - 前端开发服务代理目标：`http://127.0.0.1:8000`
  - SimpleUI 中文后台：`http://127.0.0.1:8000/admin/`
  - OpenAPI 文档：`http://127.0.0.1:8000/api/docs/`
  - 健康检查：`http://127.0.0.1:8000/api/health/`

### 2.2 前端开发服务启动

```powershell
cd "d:\antigravity space\pkm\frontend"
npm install
npm run dev
```

`frontend/vite.config.ts` 已配置 `server.proxy`，自动将 `/api` 和 `/media` 请求转发至 `http://127.0.0.1:8000`。开发模式下在浏览器访问 `http://127.0.0.1:5173` 即可。

### 2.3 `.env` 核心变量说明（开发模式）

| 变量名 | 默认值 | 说明 |
|---|---|---|
| `DJANGO_SECRET_KEY` | `dev-insecure-change-me-in-prod` | Django 签名密钥，生产环境必须替换为高强度随机串 |
| `DEBUG` | `False`（`dev.py` 强制 `True`） | 开发模式开启调试与本地 `/media/` 静态路由 |
| `ALLOWED_HOSTS` | `127.0.0.1,localhost`（`dev.py` 为 `[*]`） | 允许访问的 Host 列表 |
| `DATABASE_URL` | 未设时 `dev.py` 用 SQLite | 切换 MySQL 时格式为 `mysql://user:pass@host:3306/db` |
| `LLM_API_KEY` | `""` | OpenAI 兼容接口密钥；留空时核心功能与本地 RapidOCR 仍可用 |
| `LLM_BASE_URL` | `""` | 自定义 OpenAI 兼容中转地址（如 DeepSeek、SiliconFlow、Ollama） |
| `LLM_MODEL` | `""`（默认回落 `gpt-4o-mini`） | 对话与自动打标模型名称 |
| `EMBEDDING_MODEL` | `""`（默认回落 `text-embedding-3-small`） | 向量检索模型名称 |
| `VISION_MODEL` | `""`（默认回落 `LLM_MODEL`） | 混合拍照识图升级使用的多模态视觉模型 |
| `CHROMA_PERSIST_DIR` | `backend/chroma_data` | ChromaDB 本地向量持久化目录 |
| `AI_INDEX_SYNC` | `False` | 是否同步执行索引（测试或特殊环境使用） |

---

## 三、Docker 多环境部署方案（`deploy/`）

`deploy/` 目录下包含完整的 8 个容器构建、入口、反代与编排文件：

| 文件 | 角色 | 说明 |
|---|---|---|
| `deploy/Dockerfile.backend` | 后端镜像 | 基于 `python:3.12-slim`，安装 `libgomp1`、`libglib2.0-0`、`libgl1`（适配 RapidOCR/OpenCV），按 `ARG REQUIREMENTS_FILE` 安装依赖，清理宿主机 `.venv`/`.env`/`db.sqlite3`，准备 `/app/data`、`/app/media`、`/app/chroma_data`、`/app/staticfiles` |
| `deploy/Dockerfile.frontend` | 前端镜像 | 两阶段构建：`node:24-alpine` 执行 `npm ci && npm run build`；`nginx:1.27-alpine` 托管 `/usr/share/nginx/html` 并载入 `deploy/nginx.conf` |
| `deploy/entrypoint.sh` | 容器入口脚本 | 纯 **LF** 换行符；若 `DATABASE_URL` 为 `mysql://` 则最多等待 60 秒端口连通；非测试命令自动执行 `migrate --noinput` 与 `collectstatic --noinput`；默认以 Gunicorn 启动（`2 workers`、`4 threads`、`120s timeout`）；自定义命令透传 `exec "$@"` |
| `deploy/nginx.conf` | 反向代理配置 | 监听 `80` 端口，`client_max_body_size 20M`；`/api/ai/ask/` 关闭代理缓冲；`/media/` 共享卷直出；`/api/`、`/admin/`、`/static/` 反代至 `backend:8000` |
| `deploy/docker-compose.lite.yml` | 单机轻量演示编排 | `backend`（SQLite 独立卷 `/app/data/db.sqlite3`）+ `frontend`（暴露 `8080:80`） |
| `deploy/docker-compose.prod.yml` | 生产模拟编排 | `mysql:8.0`（UTF8MB4）+ `backend` + `frontend`（暴露 `80:80`），强制环境变量注入，无硬编码密钥 |
| `deploy/docker-compose.test.yml` | 干净 Linux 测试环境 | 使用 `requirements/dev.txt` 与 `config.settings.dev` 在隔离容器内跑 `check`、`makemigrations --check` 与 `pytest -v` |
| `deploy/.env.prod.example` | 生产环境变量模板 | 提供 `prod` 编排所需的变量占位与注释 |

### 3.1 方案 A：Lite 单机轻量演示版（`docker-compose.lite.yml`）

适合答辩现场、个人笔记本单机快速拉起完整系统，使用 SQLite 持久化卷且允许 `LLM_API_KEY` 留空优雅降级：

```powershell
# 启动（在仓库根目录执行）
docker compose -f deploy/docker-compose.lite.yml up -d --build

# 查看服务状态与健康检查
docker compose -f deploy/docker-compose.lite.yml ps
curl http://127.0.0.1:8080/api/health/

# 如需创建后台管理员账号
docker compose -f deploy/docker-compose.lite.yml exec backend python manage.py createsuperuser

# 停止并清理（保留数据卷用 down；彻底清空测试卷用 down -v）
docker compose -f deploy/docker-compose.lite.yml down -v
```

- 访问前端：`http://127.0.0.1:8080`
- 访问后台：`http://127.0.0.1:8080/admin/`
- 持久化卷：`lite_sqlite_data`、`lite_media_data`、`lite_chroma_data`、`lite_static_data`。

### 3.2 方案 B：Prod 生产模拟版（`docker-compose.prod.yml` + MySQL 8.0）

`docker-compose.prod.yml` 对所有核心密钥强制使用 `${VAR:?... is required}` 校验，**严禁硬编码密码**。启动前必须先复制并修改环境变量文件：

```powershell
Copy-Item deploy/.env.prod.example deploy/.env.prod
# 请务必编辑 deploy/.env.prod，替换 DJANGO_SECRET_KEY、MYSQL_PASSWORD、MYSQL_ROOT_PASSWORD 等占位符
```

启动与管理：

```powershell
# 1. 配置语法预检
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod config

# 2. 启动 MySQL 8.0 + 后端 Gunicorn + 前端 Nginx（80 端口）
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod up -d --build

# 3. 确认 MySQL 与 Backend 均为 healthy 状态
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod ps

# 4. 创建后台管理员
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod exec backend python manage.py createsuperuser

# 5. 停止服务
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod down
```

- 启动顺序：`mysql`（`mysqladmin ping` 探活）-> `backend`（`entrypoint.sh` 等待端口 + `migrate` + `collectstatic` + `/api/health/` 探活）-> `frontend`（依赖 `backend` healthy 后对外暴露 `80` 端口）。
- MySQL 默认强制使用 `--character-set-server=utf8mb4 --collation-server=utf8mb4_unicode_ci`，完整支持中文、Emoji 与 LaTeX 符号存储。

### 3.3 方案 C：干净 Linux 容器自动化测试环境（`docker-compose.test.yml`）

用于在无宿主机残留、纯 Linux 环境下验证后端静态检查、迁移一致性和完整 `pytest` 套件：

```powershell
docker compose -f deploy/docker-compose.test.yml up --build --abort-on-container-exit --exit-code-from backend-test
docker compose -f deploy/docker-compose.test.yml down -v
```

`entrypoint.sh` 会自动识别 `sh`/`pytest`/`manage.py check|makemigrations` 等测试命令并跳过 `migrate` 与 `collectstatic`，直接通过 `exec "$@"` 执行容器内检查与测试。

> **关于 Compose 静态检查与宿主机引擎状态**：三条 `docker compose -f ... config` 配置校验可在无需 Docker 守护进程的情况下验证 YAML 语法与变量替换（已实测全部退出码 `0`）；若在 Windows 宿主机执行 `up --build`，需先启动 **Docker Desktop**（确保 `docker info` 正常返回，不报 `dockerDesktopLinuxEngine` 管道未找到错误）。

---

## 四、Nginx 反代、SSE 流式与 SimpleUI 关键配置解析

### 4.1 `/api/ai/ask/` SSE 实时流式推送防缓冲

AI 知识库问答接口（`POST /api/ai/ask/`）通过 `StreamingHttpResponse`（`text/event-stream`）依次推送 `trace`、`delta` 与 `done`/`error` 事件。若 Nginx 开启默认代理缓冲，会导致前端打字机效果卡顿甚至等待整个响应结束后才一次性吐出。

`deploy/nginx.conf` 对 `/api/ai/ask/` 配置了独立精准匹配块：

```nginx
location /api/ai/ask/ {
    proxy_pass http://backend:8000;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_set_header Host $http_host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header X-Forwarded-Proto $scheme;
    proxy_buffering off;
    proxy_cache off;
    chunked_transfer_encoding on;
    proxy_read_timeout 300s;
    add_header X-Accel-Buffering no;
}
```

- `proxy_http_version 1.1` 与 `Connection ""`：启用 HTTP/1.1 长连接转发；
- `proxy_buffering off;`、`proxy_cache off;` 与 `X-Accel-Buffering: no`：彻底关闭 Nginx 缓冲，保证每个 `delta` token 帧即时到达浏览器；
- `proxy_read_timeout 300s;`：适配长篇回答生成，防止默认 60s 超时断开流。

### 4.2 `/media/` 共享卷直出与上传大小限制

- 在生产配置 `config/settings/prod.py` 中 `DEBUG = False`，Django 的 `urlpatterns` 不会再挂载 `static(settings.MEDIA_URL, ...)`。
- 因此 `docker-compose.lite.yml` 与 `docker-compose.prod.yml` 均将后端媒体卷（`/app/media`）以**只读共享卷**挂载至前端 Nginx 容器的 `/var/www/media:ro`，由 `nginx.conf` 中的 `location /media/ { alias /var/www/media/; expires 7d; }` 直接返回附件、笔记插图与拍照识图原图。
- `client_max_body_size 20M;` 保证单文件 `10 MB` 上传（后端 `MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024`）及 `.zip`/`.pdf` 批量导入请求不会在 Nginx 层被 `413 Request Entity Too Large` 拦截。

### 4.3 `/admin/`、`/static/` 与 SimpleUI 兼容性配置

- `nginx.conf` 将 `/api/`、`/admin/` 与 `/static/` 统一代理至 `backend:8000`（并透传 `Host $http_host`、`X-Real-IP`、`X-Forwarded-For`、`X-Forwarded-Proto`）；同时 `prod.py` 按需挂载 `WhiteNoiseMiddleware` 配合 `collectstatic` 托管 Admin 与 SimpleUI 静态资源。
- **SimpleUI iframe 兼容性**：SimpleUI 工作区通过同源 `<iframe>` 加载各个模型的管理页面。Django 默认安全策略或部分生产模板会把 `X_FRAME_OPTIONS` 设为 `"DENY"`，这会导致 SimpleUI 菜单点击后右侧内容区全部空白。`config/settings/prod.py` 已显式设定：
  - `X_FRAME_OPTIONS = "SAMEORIGIN"`
  - `USE_X_FORWARDED_HOST = env.bool("USE_X_FORWARDED_HOST", default=True)`
  - `ENABLE_SECURE_PROXY_SSL_HEADER`（设为 `True` 时启用 `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`）
- **HTTPS 终止提示**：若在公网 Nginx/Caddy 前置终止 HTTPS，请在生产环境变量中配置 `ENABLE_SECURE_PROXY_SSL_HEADER=True`、`SECURE_SSL_REDIRECT=True`、`SESSION_COOKIE_SECURE=True`、`CSRF_COOKIE_SECURE=True` 及对应的 `https://` `CSRF_TRUSTED_ORIGINS`（`deploy/docker-compose.prod.yml`、`deploy/.env.prod.example` 与 `config/settings/prod.py` 已统一使用 `ENABLE_SECURE_PROXY_SSL_HEADER`）。

---

## 五、健康检查 `/api/health/` 说明

`GET /api/health/` 支持匿名无认证访问，同时供 Docker `healthcheck` 与运维监控探活使用。示例返回：

```json
{
  "status": "ok",
  "version": "0.1.0",
  "database": "sqlite3",
  "ai_configured": false,
  "ocr_available": true
}
```

| 字段 | 类型 | 说明 |
|---|---|---|
| `status` | `string` | 数据库连接正常返回 `"ok"`，数据库连接失败返回 `"degraded"` |
| `version` | `string` | 当前应用版本（`"0.1.0"`） |
| `database` | `string` | 当前数据库引擎后缀（如 `"sqlite3"`、`"mysql"`） |
| `ai_configured` | `boolean` | 是否配置了非空 `LLM_API_KEY` |
| `ocr_available` | `boolean` | 当前环境是否可导入 `rapidocr_onnxruntime` 本地 OCR 引擎 |

---

## 六、常见排障指南

1. **Docker 容器启动报 `exec /entrypoint.sh: no such file or directory`**
   - **原因**：在 Windows 下编辑 `deploy/entrypoint.sh` 若被转换为 `CRLF`（`\r\n`），Linux 内核解析 shebang `#!/usr/bin/env sh\r` 会失败。
   - **解决**：保持 `deploy/entrypoint.sh` 为纯 **LF** 换行符（`Dockerfile.backend` 中亦额外执行了 `sed -i 's/\r$//' /entrypoint.sh` 兜底，且自动化测试会校验纯 LF）。
2. **`docker compose -f deploy/docker-compose.prod.yml config` 报 `MYSQL_USER is required`**
   - **原因**：`prod.yml` 强制禁止硬编码密码，直接执行未指定环境变量文件会触发必选变量缺失保护。
   - **解决**：通过 `--env-file deploy/.env.prod`（或预检时 `--env-file deploy/.env.prod.example`）传入环境变量。
3. **生产模式下 `/admin/` 登录后右侧列表区空白或提示被拒绝连接**
   - **原因**：反代未透传 `Host` 或 `X_FRAME_OPTIONS` 被覆盖为 `DENY`。
   - **解决**：核对 `nginx.conf` 中 `/admin/` 的 `proxy_set_header Host $http_host;` 及 `config/settings/prod.py` 中的 `X_FRAME_OPTIONS = "SAMEORIGIN"`。
4. **拍照识图或附件图片在生产容器内上传成功但浏览器显示 404**
   - **原因**：`DEBUG=False` 时 Django 不托管 `/media/`，需确保 `frontend` 与 `backend` 共享同一个 `media_data` / `lite_media_data` 卷且挂载路径为 `/var/www/media`。
5. **未配置 `LLM_API_KEY` 时 AI 问答/识图行为说明**
   - `/api/health/` 中 `ai_configured` 为 `false`，`/api/ai/status/` 会返回未配置提示；
   - 笔记管理、全文检索、双链图谱、分享导出与**本地 RapidOCR 拍照识图**均保持完全可用；仅在涉及公式自动升级 Vision LLM 或 RAG 大模型问答时提示配置 `LLM_API_KEY`。
6. **宿主机运行 `docker info` 报 `dockerDesktopLinuxEngine` 连接失败**
   - **原因**：Docker Desktop 守护进程尚未启动。
   - **解决**：先启动 Docker Desktop 并等待左下角引擎状态变绿后，再执行 `docker compose ... up -d --build`。
