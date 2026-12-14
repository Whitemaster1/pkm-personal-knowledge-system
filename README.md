# 基于 Django 的个人知识管理系统（PKM）

PC + 手机双端响应式个人知识管理系统（毕业设计 & 全栈工程实践项目）。系统面向个人知识沉淀、结构化整理与智能检索，覆盖笔记创作、双向链接图谱、版本回溯、安全分享与本地/云端混合 AI 知识引擎，支持本地开发运行与 Docker 多环境容器化部署。

## 线上演示

系统已容器化部署在云服务器上，无需本地安装任何环境，浏览器直接打开即可体验：

| 入口 | 地址 / 账号 |
|---|---|
| 前端系统 | <http://121.41.21.70/> |
| 演示账号 | `demo_pkm_01` / `DemoPass1234`（预置 3 篇上手指南） |
| 管理后台 | <http://121.41.21.70/admin/> |
| 健康检查 | <http://121.41.21.70/api/health/> |

部署方式与验收路径见 [`docs/delivery/`](docs/delivery/)（含图文部署说明与运行截图），
一键复现命令见 [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)。

---

## 核心功能矩阵（M1 ~ M9）

| 模块 / 里程碑 | 核心能力 |
|---|---|
| **M1 认证与隔离** | JWT 登录与令牌轮换刷新、个人中心资料维护、密码修改、基于 `OwnerScopedViewSet` 的严格多用户隔离、新用户注册自动初始化 3 篇《上手指南》示例笔记 |
| **M2 笔记与结构** | 多级树形分类（最多 10 层、防成环校验）、彩色标签、笔记 CRUD、基于 `updated_at` 的并发编辑乐观锁保护 |
| **M3 编辑器与附件** | `md-editor-v3` 实时预览与本地 KaTeX/Highlight 零 CDN 渲染、防抖自动保存与草稿恢复、剪贴板粘贴传图与附件管理抽屉 |
| **M4 搜索与图谱** | 全文关键词检索与高亮筛选、`[[标题]]` 自动联想与双链解析、反向链接与悬空双链自动补全、ECharts 交互式知识图谱 |
| **M5 收藏、回收站与版本** | 星标收藏同步、回收站软删除/恢复/彻底清空及 `purge_trash` 清理命令、SHA-256 变更判重版本快照、行级 Diff 对比与事务级可逆回滚 |
| **M6 分享、导出与导入** | 高熵 Token 公开分享（支持密码保护、过期时间与 Bleach XSS 清洗）、Markdown/ZIP 打包导出、打印转 PDF、`.md`/`.zip`/`.pdf` 批量导入 |
| **M7 AI 混合检索 RAG** | OpenAI 兼容接口 + 无 Key 优雅降级、Markdown 结构分块（保护代码块/LaTeX 公式）、ChromaDB（`owner_id` 隔离）+ BM25 + RRF（`k=60`）混合检索、SSE 流式问答与检索过程可观测面板 |
| **M8 智能打标与混合 OCR** | 已有标签优先 AI 自动打标、语义关联推荐（联动双链）、RapidOCR 本地优先 + 置信度/公式检测自动升级 Vision LLM 混合拍照识图、原图对照与手动高精度重识 |
| **M9 评测、后台与部署** | `eval_rag.py` 离线/在线 RAG 检索对比评测、SimpleUI 中文分组管理后台与批量运维 Actions、Docker Lite/Prod/Test 多环境编排与 Nginx SSE 反代配置 |

---

## 技术栈

- **后端**：Python 3.12 + Django 5.2 LTS + Django REST Framework + SimpleJWT + drf-spectacular + django-simpleui
- **AI / RAG / OCR**：OpenAI 兼容接口 + ChromaDB（按 `owner_id` 强隔离）+ 纯 Python Okapi BM25 + RRF（`k=60`）+ `rapidocr-onnxruntime` 混合拍照识图
- **前端**：Vue 3.5 + TypeScript 5.7 + Vite 6 + Pinia + Element Plus + `md-editor-v3`（本地 KaTeX / Highlight.js）+ ECharts 6
- **数据库与部署**：SQLite（本地开发 / Lite 版）/ MySQL 8.0 UTF8MB4（Prod 生产模拟）+ Nginx 1.27 + Gunicorn + WhiteNoise + Docker Compose

---

## 项目目录结构

```text
pkm/
├── backend/                     # Django 5.2 + DRF 后端工程
│   ├── apps/
│   │   ├── accounts/            # 用户认证、UserProfile 与 Admin 配置
│   │   ├── common/              # OwnerScopedViewSet 隔离基类、分页与健康检查
│   │   ├── notes/               # 笔记、分类、标签、双链、图谱、回收站、版本快照
│   │   ├── attachments/         # 图片与文件附件上传管理
│   │   ├── sharing/             # 公开分享、导出与批量导入
│   │   └── ai/                  # 分块、BM25、ChromaDB、RAG SSE、智能打标与混合 OCR
│   ├── config/                  # Django 路由与多环境配置（base / dev / prod）
│   ├── requirements/            # 分层依赖清单（base.txt / dev.txt / prod.txt）
│   ├── scripts/                 # RAG 离线/在线对比评测脚本与中英文评测集
│   │   ├── eval_rag.py
│   │   └── eval_rag_dataset.json
│   ├── tests/                   # Pytest 全量自动化测试套件
│   ├── .env.example             # 本地开发环境变量模板
│   └── manage.py
├── frontend/                    # Vue 3 + TypeScript + Vite 前端工程
├── deploy/                      # Docker 多环境部署与反向代理配置（M9）
│   ├── Dockerfile.backend       # Python 3.12 + RapidOCR 依赖 + Gunicorn 镜像
│   ├── Dockerfile.frontend      # Node 24 构建 + Nginx 1.27 静态托管镜像
│   ├── nginx.conf               # SSE 无缓冲反代、/media/ 共享卷直出与 SPA 路由
│   ├── entrypoint.sh            # LF 入口脚本：MySQL 等待、migrate、collectstatic
│   ├── docker-compose.lite.yml  # 单机轻量演示版（SQLite 持久卷，端口 8080）
│   ├── docker-compose.prod.yml  # 生产模拟版（MySQL 8.0 + 后端 + Nginx，端口 80）
│   ├── docker-compose.test.yml  # 干净 Linux 容器自动化测试环境
│   └── .env.prod.example        # 生产环境变量配置模板
├── docs/                        # 工程设计、契约、部署与评测文档
│   ├── API_CONTRACTS.md         # 前后端 REST & SSE 接口契约
│   ├── ARCHITECTURE_AND_EVAL.md # 系统架构、核心机制与 RAG 对比评测报告
│   ├── DEPLOYMENT.md            # 本地开发与 Docker 多环境部署运维指南
│   ├── MODULE_STATUS.md         # 里程碑与模块进度看板
│   ├── designs/                 # M2~M8 详细设计文档
│   └── tasks/                   # 阶段性工程任务工单
├── TEAM_CHARTER.md              # 团队协作宪章与模块边界规范
└── README.md
```

---

## 本地开发快速启动

### 1. 环境准备

- Python 3.12（后端已配置或可通过 `python -m venv backend\.venv` 创建虚拟环境）
- Node.js 24+ 与 npm
- 可选：`backend\.env`（参考 `backend\.env.example` 复制创建；未配置 `LLM_API_KEY` 时系统自动优雅降级，核心笔记、全文搜索、图谱、分享与本地 RapidOCR 均可正常运行）

### 2. 启动后端与创建管理员

```powershell
cd "d:\antigravity space\pkm\backend"
.\.venv\Scripts\python.exe manage.py migrate
# 可选：创建后台管理超级用户（用于登录 SimpleUI 管理后台）
.\.venv\Scripts\python.exe manage.py createsuperuser
.\.venv\Scripts\python.exe manage.py runserver 0.0.0.0:8000
```

- 健康检查接口：`http://127.0.0.1:8000/api/health/`
- Swagger API 文档：`http://127.0.0.1:8000/api/docs/`
- ReDoc API 文档：`http://127.0.0.1:8000/api/redoc/`

### 3. 启动前端开发服务

```powershell
cd "d:\antigravity space\pkm\frontend"
npm install
npm run dev
```

访问 `http://127.0.0.1:5173`（Vite 已配置将 `/api` 和 `/media` 代理至 `127.0.0.1:8000`）。

### 4. 新用户演示引导说明

系统未预置硬编码口令的公共演示账号；在前端登录页注册任意新用户后，后端会在首次注册时通过 `seed_onboarding_notes` 自动为该用户创建两级示例分类（`入门指南` / `语法与进阶`）、3 个彩色标签与 3 篇相互连通的《上手指南》示范笔记，可立即体验双链、Markdown 公式排版与知识图谱。

---

## SimpleUI 中文管理后台

启动后端后访问 `http://127.0.0.1:8000/admin/`，使用 `createsuperuser` 创建的管理员账号登录：

- **界面定制**：基于 `django-simpleui`（`admin.lte.css` 主题），禁用外网广告与统计请求（`SIMPLEUI_HOME_INFO = False`、`SIMPLEUI_ANALYSIS = False`），兼容离线与内网环境；
- **4 个中文业务分组菜单**：
  1. **用户与权限**：用户账号、权限分组、用户资料（含有效笔记数聚合统计）
  2. **笔记与知识库**：笔记管理、笔记分类、笔记标签（含色块预览）、双链关系、历史版本
  3. **AI 与识图引擎**：AI 问答日志、OCR 识别记录（含置信度百分比与视觉升级原因）
  4. **分享与附件**：公开分享（含密码保护与有效状态）、附件文件（含友好字节大小展示）
- **批量运维动作（Actions）**：支持笔记批量收藏/取消收藏、批量软删除（进入回收站）/恢复、批量重置向量索引状态为待处理（`pending`），以及公开分享链接批量停用/启用。

---

## RAG 检索对比评测（模块 5）

工程在 `backend/scripts/eval_rag.py` 提供了统一分块口径的检索策略对比评测工具（对比 `vector_only`、`bm25_only`、`hybrid_rrf` 三种策略的 `Recall@1/3/5`、`MRR` 与平均延迟）：

```powershell
cd "d:\antigravity space\pkm\backend"

# 1. 离线确定性模拟向量评测（零 API Key 依赖，100% 可复现）
.\.venv\Scripts\python.exe scripts/eval_rag.py --mode offline

# 2. 导出 JSON 与 Markdown 评测报告
.\.venv\Scripts\python.exe scripts/eval_rag.py --mode offline --output-json eval_report.json --output-md eval_report.md

# 3. 在线真实 Embedding 模型对比评测（需在 backend/.env 或环境变量配置 LLM_API_KEY）
.\.venv\Scripts\python.exe scripts/eval_rag.py --mode openai --top-k 5
```

详细实验数据与分析请参阅 [`docs/ARCHITECTURE_AND_EVAL.md`](docs/ARCHITECTURE_AND_EVAL.md)。

---

## Docker 多环境部署入口

在仓库根目录执行以下命令（详细参数、环境变量与排障说明见 [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)）：

```powershell
# 1. 单机轻量演示版（SQLite 持久化卷，无外网 AI Key 也可运行，访问 http://127.0.0.1:8080）
docker compose -f deploy/docker-compose.lite.yml up -d --build

# 2. 生产模拟版（MySQL 8.0 UTF8MB4 + Gunicorn + Nginx 80 端口，需先准备 deploy/.env.prod）
docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.prod up -d --build

# 3. 干净 Linux 容器自动化测试环境
docker compose -f deploy/docker-compose.test.yml up --build --abort-on-container-exit
```

---

## 自动化测试与构建验证

```powershell
# 后端配置与迁移一致性检查
cd "d:\antigravity space\pkm\backend"
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run

# 后端全量单元测试与集成测试
.\.venv\Scripts\python.exe -m pytest -v

# 前端类型检查与生产构建
cd "d:\antigravity space\pkm\frontend"
npm run type-check
npm run build
```

---

## 参考文档导航

- **部署与运维手册**：[`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md)
- **系统架构与 RAG 评测报告**：[`docs/ARCHITECTURE_AND_EVAL.md`](docs/ARCHITECTURE_AND_EVAL.md)
- **前后端接口契约**：[`docs/API_CONTRACTS.md`](docs/API_CONTRACTS.md)
- **模块进度看板**：[`docs/MODULE_STATUS.md`](docs/MODULE_STATUS.md)
- **团队协作宪章**：[`TEAM_CHARTER.md`](TEAM_CHARTER.md)
