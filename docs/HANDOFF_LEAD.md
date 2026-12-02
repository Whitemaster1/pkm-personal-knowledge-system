# PKM 主管总控交接文档（HANDOFF_LEAD）

> 本文件供新任「主管总控」对话无缝接班使用，汇总了项目目标、运行环境、M0~M3 已交付基线、当前工作区待提交改动、用户已敲定的全部架构与体验偏好、团队分工与后续路线（M4~M9）。

---

## 一、项目定位与运行环境

- **项目名称**：基于 Django 的个人知识管理系统（PKM）设计与实现（本科毕业设计 + FDE 工程实践练手，注重 API 契约、多用户隔离、可观测性、离线评测、配置分离与容器化多环境部署）。
- **项目根目录**：`d:\antigravity space\pkm`（Git 分支：`main`）
- **本地运行环境**：
  - 后端：`d:\antigravity space\pkm\backend\.venv\Scripts\python.exe`（官方 Python 3.12.10 独立虚拟环境 + Django 5.2.19 + DRF 3.18.3 + SimpleJWT + drf-spectacular + django-simpleui + pytest）
  - 前端：`d:\antigravity space\pkm\frontend`（Node 24 / npm 11，Vue 3 + TypeScript + Vite 6 + Pinia + Vue Router + Element Plus + `md-editor-v3` + 本地打包 `katex` / `highlight.js`）
  - 容器工具：Docker 29（供 M9 多环境模拟部署）
- **本地演示体验账号**：`demo_pkm_01` / `DemoPass1234!`（本地开发库 `db.sqlite3` 已注册，自带 3 篇《上手指南》示例笔记）。
- **常用启动命令**：
  - 后端：`Set-Location "d:\antigravity space\pkm\backend"; .\.venv\Scripts\python.exe manage.py runserver 127.0.0.1:8000 --noreload`
  - 前端：`Set-Location "d:\antigravity space\pkm\frontend"; npm run dev -- --port 5173`（Vite 已配置 `/api` 与 `/media` 代理到 `127.0.0.1:8000`）

---

## 二、已提交里程碑（M0 ~ M3）

| Commit | 阶段 | 核心交付 |
|---|---|---|
| `6aede2a` | **M0** | Python 3.12 `.venv`、Django 5.2 配置分离（`settings/{base,dev,prod}.py`）、Swagger `/api/docs/`、`/api/health/`、`OwnerScopedViewSet` 基类、Vue 3 TS 骨架、`TEAM_CHARTER.md`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md` |
| `e8c5879` | **M1** | 多用户注册/登录/JWT 自动单飞刷新、个人资料与偏好（`UserProfile.auto_tag_on_save`）、修改密码、前端路由守卫、`seed_onboarding_notes` 可插拔新手笔记钩子 |
| `f8bd849` / `2d6c0dc` / `49b5188` | **M2** | 树形分类（单次查询内存组树、防自环/成环、上限 10 层、删除含子分类默认 `400` 阻断/`?strategy=promote` 防重名）、用户级 `iexact` 唯一标签、笔记 CRUD（软删除、`expected_updated_at` 乐观锁 `409` + `server_note`、多用户 `404`/`400` 严格隔离）、3 篇带公式与 `[[双链]]` 的《上手指南》、PC/手机双端工作台（19 项 pytest 通过） |
| `23a8fca` | **M2 UI 改版** | Notion/语雀式两栏极简工作台（去掉厚重顶栏与中间独立列表栏，左暖灰 `#F7F7F5` 可折叠侧栏 + 右纯白 `#FFFFFF` 居中沉浸画布，手机端单栏 + 左侧抽屉）+ 全站弹簧回弹按钮（`cubic-bezier(0.34, 1.56, 0.64, 1)`） |
| `000d980` | **M3** | 后端 `apps/attachments/`（10MB 上限、白名单禁 SVG/HTML/脚本、Pillow 验真并 `seek(0)`、UUID 路径、`ScopedNoteField`、`transaction.on_commit` 清理磁盘文件，全量 **26 项 pytest 通过**）；前端 `md-editor-v3` + 本地打包 `katex`/`highlight.js`（零外网 CDN）、2.2s 防抖自动保存 + 按 `user_id + note_id` 隔离的 `localStorage` 草稿恢复横幅、`onUploadImg` 粘贴/拖拽传图、`AttachmentDrawer` 附件抽屉及层叠隔离修复 |

---

## 三、当前工作区未提交改动（已实测通过，待用户确认提交）

工作区当前有 **5 个已修改且未提交的前端体验优化文件**（以及本交接文件 `docs/HANDOFF_LEAD.md`）：
- `frontend/src/layouts/WorkbenchLayout.vue`
- `frontend/src/components/workbench/SidebarNav.vue`
- `frontend/src/components/workbench/NoteEditorPanel.vue`
- `frontend/src/components/workbench/AttachmentDrawer.vue`
- `frontend/src/styles/main.css`

**改动内容**：
1. **独立区块滚轮隔离**：给 `<MdEditor>` 传入 `:scroll-auto="false"` 解除源码/预览联动，桌面端锁定外层画布不滚，并给侧栏、源码区、预览区、抽屉加 `overscroll-behavior: contain`（已实测鼠标悬停源码区或预览区滚轮时，其余区块位移均为 `0px`）；
2. **柔和圆弧区块风格**：PC 端外层极浅灰底 `#F0F2F5` + `10px` 边距，侧栏与画布 `16px` 圆弧卡片、编辑器容器 `14px` 圆角、侧栏各模块 `12px` 圆角、全站弹窗/抽屉/按钮统一大圆角与细圆角滚动条。

**已通过的验证**：`npm run type-check`、`npm run build`（4348 模块）及内置浏览器桌面/移动端独立滚轮与折叠实测均通过。**尚未提交 Git**，等用户在新主管窗口确认后即可提交（如 `style(M3): isolate scroll per pane and apply soft rounded corners`）。

---

## 四、用户已敲定的核心偏好与架构红线（务必遵守）

1. **沟通与节奏**：全程简体中文思考、沟通、编写文档与代码注释；用户明确表示 **“不赶时间，愿意沉淀做好这个系统”**——涉及新模块或大改动前必须先出清晰方案给用户确认再动手。
2. **前端审美基调**：Notion / 语雀极简两栏、去掉厚重顶栏、柔和圆弧区块、全站弹簧回弹按钮、独立区块滚轮互不干扰、PC + 手机双端响应式、不放首页统计图表。
3. **PDF 导出**：采用前端专用打印样式页 + 浏览器另存为 PDF；后端负责单篇 `.md` 与全量 `.zip` 导出。
4. **AI 后台状态文案（前端强制）**：严格使用 **`后台处理中` / `处理完成` / `处理失败`**（失败带重试按钮），且当 `/api/health/` 返回 `ai_configured == false` 时隐藏；未配 API Key 时系统优雅降级不报错。
5. **混合拍照识图路由（M8）**：**后端服务器**运行免费 `RapidOCR`（用户端零安装）；默认先免费识常规印刷字，当置信度偏低/检测到数学公式特征或用户手动勾选「含公式/手写」时升级调用云端 Vision LLM 输出带 LaTeX 的 Markdown；手机端拍照零必填默认入「未分类收件箱」，笔记页提供折叠「对照原图」与一键「AI 高精度重识」。
6. **RAG、自动标签与可观测性（M7~M9）**：OpenAI 兼容协议（`.env` 配置）、Markdown 结构分块 + ChromaDB（`owner_id` 隔离）+ BM25 混合检索 RRF 融合；SSE 流式问答支持多轮追问、按分类/标签范围筛选、引用角标与「查看检索过程」面板；已有标签优先的自动打标签；语义关联推荐联动双链；`backend/scripts/eval_rag.py` 离线评测脚本（Recall@5 / MRR 对比）。
7. **Docker 多环境模拟部署（M9）**：`docker-compose.lite.yml`（SQLite + 无 AI Key 降级）、`docker-compose.prod.yml`（Nginx + Gunicorn + MySQL 8）、干净 Linux 容器自动化测试服务，配合 `/api/health/` 验收。
8. **安全红线**：绝不硬编码敏感信息；所有私有资源继承 `OwnerScopedViewSet` 并验证外键归属；不可逆高风险操作前须先征得用户同意。

---

## 五、团队与模块对话分工

项目下已建好 6 个长期模块对话（详见 `TEAM_CHARTER.md`），且用户熟悉按需使用 `/teamwork` 推进复杂阶段：
- 前任主管（M0~M3 归档）：`93e5a7e9-6b31-4e2a-9a0f-4b3762c9885a`
- 模块 1（认证与隔离）：`0cb45923-0aec-457c-9cf7-4fd84f77264f`
- 模块 2（笔记核心与双端编辑器）：`cd1ba915-bed5-4112-be75-a23e20e33e51`
- 模块 3（搜索与知识图谱）：`900e6082-817d-4b69-8738-b089f5862ff7`
- 模块 4（分享、导出与批量导入）：`af23ec34-5791-49ca-8fbe-db4018ea93a3`
- 模块 5（AI 引擎：RAG / 自动标签 / 混合 OCR）：`091a4929-5dba-441c-b506-cdb156586ff2`
- 模块 6（后台管理与 Docker 多环境部署）：`ee6b0095-a4b0-45c6-9d08-b30d9481222f`

---

## 六、下一步待办路线（M4 ~ M9）

1. **立即待确认**：待用户确认后提交当前工作区 5 个前端圆角/独立滚轮优化文件（连同本交接文档）。
2. **M4（模块 3 主责）**：全文搜索（标题加权 + 关键词高亮 + 分类/标签/收藏筛选）、`[[` 双链输入联想下拉 + 保存自动解析维护 `NoteLink` + 点击未建词条一键新建、反向链接面板、ECharts 力导向知识图谱（点击跳转）。
3. **M5（模块 2）**：收藏视图完善、回收站（恢复/彻底删除/清空/`purge_trash` 定时清理命令）、版本历史（内容变更自动快照、diff 对比与回滚）。
4. **M6（模块 4）**：公开分享链接（过期时间/访问密码/bleach 防 XSS 渲染）、MD/ZIP 导出、打印样式转 PDF、批量导入 `.md`/`.zip`/`.pdf`。
5. **M7（模块 5）**：AI 底座与无 Key 优雅降级、Markdown 结构分块、ChromaDB（按 `owner_id` 隔离）、后台异步处理状态、混合检索 RAG 多轮追问/范围筛选/引用溯源与「查看检索过程」面板。
6. **M8（模块 5）**：已有标签优先自动打标签、侧边栏语义关联推荐（一键插双链）、混合拍照识图路由（RapidOCR + 公式自动/手动升级 Vision LLM + 对照原图 + AI 重识）。
7. **M9（模块 5 & 6）**：`eval_rag.py` 离线评测脚本、SimpleUI Admin 中文深度美化、Docker 多环境模拟（Lite/Prod/Linux 容器测试）、全量测试与毕设参考文档 `docs/`。
