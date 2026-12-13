# 里程碑 M9 工单：RAG 离线评测、SimpleUI 中文深度美化、Docker 多环境部署与工程文档

> 负责模块：**模块 5（AI 引擎 · 离线评测收尾）** & **模块 6（后台管理、运维部署与工程文档）**  
> 关联基准：`TEAM_CHARTER.md`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`

---

## 一、背景与总体原则

M9 是 PKM 项目的收官里程碑，包含 4 个核心交付子项：
1. **R1（模块 5）**：`backend/scripts/eval_rag.py` 离线/在线 RAG 检索对比评测脚本与配套单元测试；
2. **R2（模块 6）**：SimpleUI Django Admin 中文深度美化、分组菜单及 5 个业务 App 后台管理体验增强；
3. **R3（模块 6）**：Docker 多环境模拟部署（Lite 单机轻量版、Prod 生产模拟版、干净 Linux 测试容器及 Nginx SSE 反代兼容修复）；
4. **R4（模块 6）**：工程参考文档（完善 `README.md`，新增 `docs/DEPLOYMENT.md`、`docs/ARCHITECTURE_AND_EVAL.md`）与全量回归验收。

**协作与交付红线**：
- 严禁在当前阶段执行 `git commit`，所有改动保留在工作区供主管统一验收与提交。
- 严禁修改数据库模型字段或产生新的迁移文件；严禁修改 M1~M8 已冻结的前端页面、接口契约与核心业务逻辑。
- 严禁伪造测试、评测数值或容器运行输出；所有写入文档的实测数据必须来自真实运行输出。

---

## 二、详细需求规格

### R1：RAG 离线检索评测脚本（模块 5）

1. **新增文件**：
   - `backend/scripts/eval_rag.py`
   - `backend/scripts/eval_rag_dataset.json`（也可内嵌默认语料路径并支持通过 `--dataset` 加载外置 JSON）
2. **评测语料集设计**：
   - 至少 **15 篇**模拟个人知识库中英文混合笔记文档（覆盖机器学习与深度学习、Django/DRF 工程、Vue 3 前端、算法与数据结构、数学/LaTeX 公式、Docker/Linux 运维排障等典型主题）；
   - 至少 **15 条**高质量评测查询，涵盖：
     - 精确关键词/术语查询（突出 BM25 强项）
     - 同义表述/自然语言语义改写查询（突出向量检索强项）
     - 跨概念/中英混杂综合查询（突出混合 RRF 融合优势）
   - 每条查询明确标注标准相关文档 ID 集合 `relevant_doc_ids`。
3. **检索策略对比**：
   - 复用工程既有的 `apps.ai.services.chunker` 与 `apps.ai.services.bm25`（如 `BM25Document`、`BM25Index`、`tokenize_mixed`）以及与线上 `apps/ai/services/rag.py` 一致的 RRF 融合公式（$score = \sum \frac{1}{k + rank}$，$k = 60$）；
   - 同等分块与 `top_k` 条件下面向 **文档级去重命中** 对比以下 3 种策略：
     1. `vector_only`（纯向量余弦相似度检索）
     2. `bm25_only`（纯 BM25 关键词检索）
     3. `hybrid_rrf`（向量 + BM25 RRF $k=60$ 混合检索）
4. **双模式嵌入与 CLI 规范**：
   - `--mode offline`（默认）：零外部 API Key 依赖，采用确定性中文/英文分词+字符 n-gram+领域同义词簇哈希投影嵌入模型，保证离线任意环境 100% 可复现；报告中必须显式标明「离线确定性模拟向量模式（Offline Deterministic Embedding）」以免与真实云端模型混淆；
   - `--mode openai`：加载 Django/环境变量并调用 `apps.ai.services.client.embed_texts` 使用真实 Embedding 模型完成对比（未配置 `LLM_API_KEY` 时给出清晰退出码非 0 的友好提示）；
   - 支持参数：`--mode offline|openai`、`--top-k <int>`（默认 `5`）、`--dataset <path>`、`--output-json <path>`、`--output-md <path>`；
   - 计算指标：`Recall@1`、`Recall@3`、`Recall@5`（或对应 `--top-k`）、`MRR`（Mean Reciprocal Rank）、`Avg Latency (ms)`；
   - 标准输出默认使用 UTF-8 编码打印结构化 Markdown 对比表格（兼容 Windows GBK 控制台与管道重定向）。
5. **单元测试覆盖**（写入 `backend/tests/test_m9_eval_admin_deploy.py`）：
   - 验证 `Recall@K`、`MRR` 计算函数边界与精确性；
   - 验证 `eval_rag.py --mode offline` 子进程/函数入口在无 API Key 环境下退出码为 `0`，正确输出 3 种策略结果且指标均位于 `[0.0, 1.0]` 合法区间，并支持 `--output-json` / `--output-md` 写出。

---

### R2：SimpleUI Admin 中文深度美化与业务管理增强（模块 6）

1. **`backend/config/settings/base.py`（仅允许补充/完善 SimpleUI 配置段）**：
   - 保持 `SIMPLEUI_HOME_INFO = False`、`SIMPLEUI_ANALYSIS = False`（不请求外网广告/统计脚本，确保离线与容器内高速加载）；
   - 启用 `SIMPLEUI_HOME_QUICK = True`、`SIMPLEUI_HOME_ACTION = True`，设置干净美观的内置主题 `SIMPLEUI_DEFAULT_THEME = "admin.lte.css"`（或 SimpleUI 自带静态内置主题）；
   - 配置 `SIMPLEUI_CONFIG` 中文自定义菜单（`system_keep: False`，按业务领域组织 4 个清晰分组）：
     - **用户与权限**：用户（`auth/user/`）、用户组（`auth/group/`）、用户资料（`accounts/userprofile/`）
     - **笔记与知识库**：笔记（`notes/note/`）、分类（`notes/category/`）、标签（`notes/tag/`）、双链关系（`notes/notelink/`）、历史版本（`notes/noteversion/`）
     - **AI 与识图引擎**：AI 问答日志（`ai/aiquerylog/`）、OCR 识别记录（`ai/noteocrrecord/`）
     - **分享与附件**：公开分享（`sharing/noteshare/`）、附件文件（`attachments/attachment/`）
2. **`backend/config/urls.py`（仅允许设置 `admin.site` 中文标题）**：
   - 设置：
     - `admin.site.site_header = "PKM 个人知识管理系统后台"`
     - `admin.site.site_title = "PKM 管理后台"`
     - `admin.site.index_title = "系统运维与数据总览"`
3. **`backend/config/settings/prod.py`（容器与 SimpleUI 兼容补丁）**：
   - 将 `X_FRAME_OPTIONS = "DENY"` 修正为 `X_FRAME_OPTIONS = "SAMEORIGIN"`，确保 SimpleUI 多标签 iframe 工作区在 `prod` 配置下正常加载而非空白被拒；
   - 增加 `USE_X_FORWARDED_HOST = env.bool("USE_X_FORWARDED_HOST", default=True)` 与按环境变量开启的 `SECURE_PROXY_SSL_HEADER` 支持（默认兼容本地 HTTP Docker Nginx 反代）。
4. **完善 5 个业务 App 的 `admin.py`**：
   - `backend/apps/accounts/admin.py`、`notes/admin.py`、`attachments/admin.py`、`sharing/admin.py`、`ai/admin.py`：
   - 保留并确保 `list_select_related` 防止列表页 N+1 查询；
   - 补充清晰中文列（如 `@admin.display(description="...")`：用户笔记统计、友好文件大小显示 `KB`/`MB`、笔记正文字符数、OCR 置信度百分比格式化、分享有效状态等）；
   - 增加实用、幂等且安全的自定义后台管理动作（Actions）：
     - `NoteAdmin`：批量标记为已收藏 / 取消收藏、批量软删除（进入回收站并同步 `deleted_at`） / 批量恢复、批量重置向量索引状态为待处理（`pending`）；
     - `NoteShareAdmin`：批量停用选中的公开分享；
   - 所有只读时间戳、哈希、token 保持只读，不得破坏数据安全。
5. **Admin 自动化测试与浏览器实测**：
   - 在 `backend/tests/test_m9_eval_admin_deploy.py` 中使用超级用户登录 Test Client 遍历 `/admin/` 及所有 10 个核心业务模型 changelist/change 页，断言均返回 `200 OK`、包含中文标题且无报错，同时测试自定义 Actions 生效；
   - 使用真实浏览器实测 `/admin/` 登录、SimpleUI 侧边栏分组展示与点击进入业务模型列表页渲染正常（结束前清理临时超级用户或还原 `db.sqlite3`）。

---

### R3：Docker 多环境模拟部署（模块 6）

新增 `deploy/` 目录及以下全部编排与运行文件（注意 shell 脚本必须使用 **LF** 换行符）：

1. **`deploy/Dockerfile.backend`**：
   - 基于 `python:3.12-slim`；
   - 安装必要的最小系统依赖（包括 `gcc` / `default-libmysqlclient-dev` 或 PyMySQL 纯 Python 运行所需，以及 `rapidocr-onnxruntime` / `opencv` 在 slim Linux 所需的共享库如 `libgomp1`、`libglib2.0-0`、`libgl1` 等，具体按 Debian 12/13 包名兼容处理并清理 apt 缓存）；
   - 安装 `backend/requirements/prod.txt`；
   - 复制 `backend/` 代码，准备 `/app/media`、`/app/chroma_data`、`/app/staticfiles` 目录，支持在构建阶段或启动阶段执行 `collectstatic --noinput`；
   - 使用 `deploy/entrypoint.sh` 启动。
2. **`deploy/entrypoint.sh`**（LF 换行符）：
   - 通过 Python socket/等待逻辑检查 MySQL（当 `DATABASE_URL` 指向 `mysql` 时最多等待 30~60 秒）；
   - 自动执行 `python manage.py migrate --noinput` 与 `python manage.py collectstatic --noinput`（仅非 test 命令时）；
   - 若传入自定义命令行参数（如 test 容器执行 `pytest`）则 `exec "$@"`，否则默认启动 Gunicorn（`config.wsgi:application --bind 0.0.0.0:8000 --workers ${GUNICORN_WORKERS:-2} --threads ${GUNICORN_THREADS:-4} --timeout ${GUNICORN_TIMEOUT:-120}`，适配 SSE 流式输出与 OCR 处理）。
3. **`deploy/Dockerfile.frontend`**：
   - 多阶段构建：第一阶段 `node:24-alpine` 拷贝 `frontend/package*.json` 与源码并执行 `npm ci && npm run build`；
   - 第二阶段 `nginx:1.27-alpine` 拷贝 `dist/` 至 `/usr/share/nginx/html` 并挂载/复制 `deploy/nginx.conf`。
4. **`deploy/nginx.conf`**：
   - 监听 `80`，`client_max_body_size 20M;`；
   - 前端 SPA 静态托管与 `try_files $uri $uri/ /index.html;`；
   - `/api/ai/ask/` 独立匹配：`proxy_http_version 1.1; proxy_set_header Connection ""; proxy_buffering off; proxy_cache off; chunked_transfer_encoding on; proxy_read_timeout 300s;` 确保 SSE 实时流式推送不被 Nginx 缓冲；
   - `/api/`、`/admin/`、`/static/` 代理至 `backend:8000`，完整透传 `Host`、`X-Real-IP`、`X-Forwarded-For`、`X-Forwarded-Proto`；
   - `/media/` 由 Nginx `alias /var/www/media/;` 挂载后端共享卷直接提供静态下载与原图对照访问（`DEBUG=False` 生产模式必需）。
5. **三套 Docker Compose 编排文件与环境变量模板**：
   - `deploy/docker-compose.lite.yml`：**单机轻量版**（`backend` + `frontend`，使用 SQLite 持久化卷、`LLM_API_KEY=""` 无 Key 优雅降级、`DJANGO_SETTINGS_MODULE=config.settings.prod`、`ports: ["8080:80"]`），配置 `/api/health/` `healthcheck`；
   - `deploy/docker-compose.prod.yml`：**生产模拟版**（`db` MySQL 8.0 UTF8MB4 + `backend` + `frontend`），从 `.env.prod`（或环境变量）读取密钥与数据库连接，严禁硬编码密码，挂载 `mysql_data`、`media_data`、`chroma_data`、`static_data` 卷并配置健康检查依赖（`condition: service_healthy`）；
   - `deploy/docker-compose.test.yml`：**干净 Linux 容器自动化测试环境**（运行 `python manage.py check`、`python manage.py makemigrations --check --dry-run` 与 `pytest -v`）；
   - `deploy/.env.prod.example`：完整生产环境变量示例模板。
6. **验证与诚实性约束**：
   - 三个 Compose 文件必须全部执行 `docker compose -f ... config` 语法检查并退出码 `0`；
   - 在 `backend/tests/test_m9_eval_admin_deploy.py` 中补充测试覆盖：`config.settings.prod` 配置加载与 `/api/health/` 状态检查、`nginx.conf` SSE 无缓冲与 `/media/` 配置校验、`entrypoint.sh` LF 换行符校验；
   - **关于实机容器启动**：仅在检测到宿主 Docker Desktop 引擎已运行时执行真实构建/启动/健康检查实测并在完成后销毁容器与测试卷；**若本机 Docker Desktop 引擎未运行，严禁伪造容器启动日志**，必须如实标明「Docker 引擎未启动，已完成 `docker compose config` 静态校验与 `settings.prod` 单元测试，容器实机启动待启动 Docker Desktop 后执行」。

---

### R4：毕设工程参考文档与全量验收（模块 6）

1. **完善根目录 `README.md`**：
   - 同步 M1~M9 已完成功能矩阵、技术栈、本地开发快速启动、Docker Lite/Prod/Test 一键启动指令、默认演示账号说明及文档索引。
2. **新增 `docs/DEPLOYMENT.md`**：
   - 详细说明本地 Windows/Linux 开发启动、Docker Lite 单机版、Docker Prod MySQL 生产模拟版、干净 Linux 测试容器运行方法、SSE 反代与媒体卷架构设计、环境变量表与常见问题排障。
3. **新增 `docs/ARCHITECTURE_AND_EVAL.md`**：
   - 面向毕业设计与答辩参考的工程级文档：
     - 系统总体架构（Mermaid 分层/部署架构图）、Django 多 App 模块划分与 `OwnerScopedViewSet` 隔离机制；
     - 核心数据库实体与关键业务设计（双链解析、可逆版本 Diff、混合拍照识图升级策略、SSE RAG 流式问答）；
     - **RAG 检索对比实验与实测结果**（基于本次真实运行 `eval_rag.py --mode offline` 的实测数据表格、图表解读、参数设置与可复现 CLI 命令，注明离线模拟嵌入边界）；
     - 全量自动化测试与质量保障总结（标注真实跑通的测试总数与覆盖模块）。

---

## 三、文件操作权限边界（严格执行）

| 类别 | 允许路径 |
|---|---|
| **允许修改** | `backend/config/settings/base.py`（仅 SimpleUI 配置段）、`backend/config/settings/prod.py`（容器/SimpleUI 兼容补丁）、`backend/config/urls.py`（仅 `admin.site` 中文标题）、`backend/apps/accounts/admin.py`、`backend/apps/notes/admin.py`、`backend/apps/attachments/admin.py`、`backend/apps/sharing/admin.py`、`backend/apps/ai/admin.py`、`README.md` |
| **允许新增** | `backend/scripts/eval_rag.py`、`backend/scripts/eval_rag_dataset.json`（可选）、`backend/tests/test_m9_eval_admin_deploy.py`、`deploy/` 目录下全部容器与脚本文件、`docs/DEPLOYMENT.md`、`docs/ARCHITECTURE_AND_EVAL.md` |
| **严禁修改** | `backend/apps/*/models.py`、`backend/apps/*/migrations/`、`backend/apps/*/views.py`、`backend/apps/*/serializers.py`、`backend/apps/*/urls.py`、`backend/apps/ai/services/`、`backend/requirements/`、`frontend/` 全部代码与配置文件、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`、`TEAM_CHARTER.md` |

---

## 四、强制验收清单

交付前必须全部实测通过（并留存真实命令输出供 Victory Auditor 独立核验）：
1. `backend\.venv\Scripts\python.exe manage.py check` -> 0 issues
2. `backend\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` -> `No changes detected`
3. `backend\.venv\Scripts\python.exe -m pytest -v` -> 全部测试（既有 94 项 + M9 新增测试）100% 通过
4. `backend\.venv\Scripts\python.exe scripts/eval_rag.py --mode offline` -> 退出码 0 并真实生成 3 种策略对比结果（同步实录于 `docs/ARCHITECTURE_AND_EVAL.md`）
5. `cd frontend && npm run type-check && npm run build` -> 退出码 0
6. `docker compose -f deploy/docker-compose.lite.yml config`、`docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod.example config`、`docker compose -f deploy/docker-compose.test.yml config` -> 全部退出码 0（若 Docker 引擎可用则再实机测试启动与 `/api/health/` 后清理）
7. 浏览器实测 `/admin/` SimpleUI 中文登录、分组菜单展开及业务模型列表页渲染无 500/空白，完成后清理临时超级用户、测试进程、媒体与向量缓存，保持 `backend/db.sqlite3` 洁净状态。
