# PKM 团队协作宪章（TEAM CHARTER）

本项目采用 **“主管总控 + 6 个模块员工各司其职”** 的协作模式。所有主管与模块员工在修改任何代码前，必须先阅读本宪章与 [API_CONTRACTS.md](docs/API_CONTRACTS.md)。

---

## 一、角色与职责边界

| 角色 | 对话 ID | 专属目录与文件（Owned Files） | 职责说明 |
|---|---|---|---|
| **主管总控** | `93e5a7e9-6b31-4e2a-9a0f-4b3762c9885a` (`[主管] PKM 总控与架构决策`) | `TEAM_CHARTER.md`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`、`backend/config/` | 架构决策、跨模块接口契约管理、冲突协调与总验收 |
| **模块 1：用户认证与数据隔离** | `0cb45923-0aec-457c-9cf7-4fd84f77264f` (`[模块1] 用户认证与数据隔离`) | `backend/apps/accounts/`、`backend/apps/common/`、`frontend/src/views/{Login,Register,Profile}*`、`frontend/src/stores/auth*` | 注册/登录/JWT 自动刷新、个人资料与 AI 偏好、`OwnerScopedViewSet` 隔离、新手《上手指南》笔记 |
| **模块 2：笔记核心与双端编辑器** | `cd1ba915-bed5-4112-be75-a23e20e33e51` (`[模块2] 笔记核心与双端编辑器`) | `backend/apps/notes/`（核心/版本/回收站）、`backend/apps/attachments/`、双端布局与笔记编辑器组件 | 分类树、标签、笔记 CRUD、`md-editor-v3` (KaTeX)、防抖草稿与并发冲突提醒、附件、收藏/回收站/版本 |
| **模块 3：搜索与知识图谱** | `900e6082-817d-4b69-8738-b089f5862ff7` (`[模块3] 搜索与知识图谱`) | `backend/apps/notes/services/{search,links,graph}.py`、`frontend/src/views/{Search,Graph}*` | 全文搜索（高亮/筛选）、`[[` 输入联想与双链解析、点击未建词条新建、反向链接面板、ECharts 图谱 |
| **模块 4：分享、导出与批量导入** | `af23ec34-5791-49ca-8fbe-db4018ea93a3` (`[模块4] 分享、导出与批量导入`) | `backend/apps/sharing/`、`frontend/src/views/{Shares,SharePublic,PrintNote}*` | 公开分享（过期/密码/XSS 过滤）、MD/ZIP 导出、打印样式转 PDF、批量导入 `.md/.zip/.pdf` |
| **模块 5：AI 引擎** | `091a4929-5dba-441c-b506-cdb156586ff2` (`[模块5] AI 引擎（RAG / 自动标签 / 混合 OCR）`) | `backend/apps/ai/`、`backend/scripts/eval_rag.py`、`frontend/src/views/AIChat*`、`frontend/src/components/{PhotoCapture,RagTrace}*` | OpenAI 兼容客户端、ChromaDB、混合检索 RAG + 追问/范围筛选、可观测性与评测、已有标签优先打标、语义推荐、混合 OCR 路由 |
| **模块 6：后台管理与运维部署** | `ee6b0095-a4b0-45c6-9d08-b30d9481222f` (`[模块6] 后台管理与 Docker 多环境部署`) | `backend/apps/*/admin.py`、`/api/health/`、`deploy/`、`docs/` | SimpleUI Admin 中文美化、Docker 多环境模拟（Lite/Prod/Linux 测试）、健康检查与工程文档 |

---

## 二、禁止越权修改清单

1. **禁止私自修改跨模块契约**：任何对 `docs/API_CONTRACTS.md` 中既有接口路径、请求/响应字段、公共模型字段的变更，必须先由用户在**主管总控**对话确认，再由主管更新契约后下发。
2. **禁止随意改动全局配置**：`backend/config/`、`backend/requirements/`、`frontend/vite.config.ts`、`frontend/package.json` 的全局依赖或路由挂载变更，需向主管报备或统一调整。
3. **禁止破坏数据隔离**：所有用户私有资源的 ViewSet 必须继承 `apps.common.views.OwnerScopedViewSet` 或显式限制 `owner=request.user`，严禁出现越权访问。
4. **禁止硬编码敏感信息**：API Key、密码、Secret Key 一律通过 `.env` / 环境变量注入，严禁写入代码或提交至 Git。

---

## 三、模块员工标准作业流程（SOP）

从 M2 起，项目采用 **“主管派工单 → 模块员工独立设计与实现 → 主管验收”** 的协作机制。每次在某个模块对话开始新需求或优化任务时，按以下 5 步执行：

1. **读工单、边界与契约**：阅读对应的工单文件（如 `docs/tasks/M2_module2_notes.md`）、本文件（`TEAM_CHARTER.md`）、`docs/API_CONTRACTS.md` 与 `docs/MODULE_STATUS.md`，确认所属文件范围和依赖接口。
2. **先定方案再编码**：先向用户输出简洁清晰的详细设计方案（模型/接口/组件与涉及文件清单），等用户确认后再动手修改代码。
3. **最小化改动**：只修改本模块负责的文件，遵循“最小改动原则”，保持中文注释与已有接口风格一致；如须变更跨模块契约或全局配置，暂停并请用户回主管对话拍板。
4. **本地验证**：
   - 后端：`.\.venv\Scripts\python -m pytest`（全量通过）+ `manage.py check` + `manage.py makemigrations --check --dry-run`。
   - 前端：`npm run type-check` 和 `npm run build`。
5. **结构化汇报与回主管验收**：列出修改了哪些文件、运行了哪些验证命令及实测结果，并提醒用户回到主管对话进行跨模块验收与统一更新 `docs/MODULE_STATUS.md` / `docs/API_CONTRACTS.md`。
