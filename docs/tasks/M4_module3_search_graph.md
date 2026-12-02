# 工单 M4：全文搜索、双向链接与知识图谱

- **阶段**：M4
- **承接模块**：`[模块3] 搜索与知识图谱`（`conversationId`: `900e6082-817d-4b69-8738-b089f5862ff7`）
- **前置必读**：[TEAM_CHARTER.md](../../TEAM_CHARTER.md)、[API_CONTRACTS.md](../API_CONTRACTS.md)、[MODULE_STATUS.md](../MODULE_STATUS.md)、[HANDOFF_LEAD.md](../HANDOFF_LEAD.md)

---

## 一、工作流程要求

1. 接单后，**先阅读前置必读文档与既有 `apps/notes/`、`frontend/` 相关代码，输出简洁清晰的 M4 详细设计方案**（包含 `NoteLink` 模型、双链解析/补全逻辑、搜索排序高亮算法、前端组件与交互细节、涉及文件清单），**等用户确认后再动手写代码**。
2. 严格遵守本工单的**契约要求、审美基调与文件边界**。
3. 完成后汇报修改文件与实测结果，提醒用户回到主管对话做跨模块验收与进度看板更新。

---

## 二、业务目标与硬性约束

### 1. 后端能力（Django 5.2 + DRF）
- **`NoteLink` 模型（`backend/apps/notes/models.py` + 迁移）**：
  - 字段：`source`（`ForeignKey(Note, on_delete=CASCADE, related_name="outgoing_links")`）、`target`（`ForeignKey(Note, on_delete=CASCADE, null=True, blank=True, related_name="incoming_links")`）、`target_title`（`CharField(max_length=200)`）、`created_at`（`DateTimeField(auto_now_add=True)`）；
  - 约束：`UniqueConstraint(fields=["source", "target_title"], name="uniq_notelink_source_title")`；适当索引 `(target)`、`(target_title)`。
- **双链解析与悬空补全（`backend/apps/notes/services/links.py`）**：
  - 笔记新建/更新保存时解析 Markdown 正文中的 `[[标题]]`（跳过 fenced code block 与行内代码，去除首尾空白，忽略空标题与自链，去重后同步 `NoteLink`）；
  - 仅关联**同一 `owner`** 且 `is_deleted=False` 的目标笔记（同名多篇取最新 `updated_at`）；目标不存在时 `target=None` 但保留 `target_title`；
  - 新建或重命名笔记时，自动将同用户下 `target__isnull=True` 且 `target_title__iexact=note.title` 的悬空 `NoteLink` 补全 `target=note`；
  - 在 `onboarding.py` 生成新手《上手指南》后触发双链同步，保证新注册用户立即拥有真实双链与图谱数据。
- **全文搜索（`backend/apps/notes/services/search.py`）**：
  - 实现 `GET /api/search/`，支持 `q`、`category`、`include_children`、`tag`、`is_favorite` 与标准分页；
  - 兼容 SQLite 与 MySQL：标题命中权重高于正文命中，同权重按 `-updated_at` 倒序；
  - 返回字段严格对齐 `API_CONTRACTS.md`（包含 HTML 转义后再包裹 `<mark>` 的 `title_highlighted` 与 `snippet`）。
- **反向链接、图谱与标题联想（`backend/apps/notes/services/graph.py` & 视图）**：
  - `GET /api/notes/titles/?q=`：轻量返回当前用户未删除笔记 `[{id, title}]`（最多 50 条，供 `[[` 联想）；
  - `GET /api/notes/{id}/backlinks/`：严格校验归属与未软删除（越权或已删除返 `404`），返回 `{note_id, backlinks, outlinks}`；
  - `GET /api/graph/`：支持 `?category=` 与 `?include_isolated=`，返回 `{nodes, links}`（仅包含当前用户未删除笔记的有效节点与去重无自环边）。

### 2. 前端能力（Vue 3 + TypeScript + Element Plus + ECharts）
- **保持极简圆弧与独立滚轮基调**：延续工作台柔和圆角、全站弹簧回弹按钮、独立区块 `overscroll-behavior: contain`、PC + 手机双端响应式。
- **侧栏入口与路由**：
  - 在 `SidebarNav.vue` 增加「全文搜索」与「知识图谱」入口；
  - 新增 `SearchView.vue`（或工作台集成搜索视图）与 `GraphView.vue`，并在 `frontend/src/router/index.ts` 注册受保护路由。
- **全文搜索视图**：
  - 关键词防抖搜索 + 分类/标签/收藏筛选；
  - 展示高亮标题与摘要片段（安全渲染 `<mark>`，禁止直接渲染未转义 HTML），点击直达对应笔记。
- **`[[` 双链闭环（`NoteEditorPanel.vue` 等）**：
  - 源码编辑时输入 `[[` 触发轻量标题联想浮层（支持键盘上下键/回车/鼠标选择插入 `[[标题]]`）；
  - 预览区点击 `[[标题]]`：目标笔记存在时直接切换打开；目标尚未创建时提示并支持一键新建该标题笔记并打开；
  - 编辑区集成可折叠「反向链接与出链」面板，支持点击跳转。
- **ECharts 力导向知识图谱（`GraphView.vue`）**：
  - 使用主管已预装的 `echarts` 渲染力导向图，支持缩放拖拽、分类着色、节点大小随连接度 `degree` 变化、悬停高亮邻接关系、点击节点直达对应笔记。

---

## 三、文件边界与禁止越权

- **允许新建与修改**：
  - 后端：`backend/apps/notes/`（`models.py`、迁移、`serializers.py`、`views.py`、`urls.py`、`admin.py`、`services/links.py`、`services/search.py`、`services/graph.py`、`services/onboarding.py`）、`backend/tests/test_search_links_graph.py`
  - 前端：`frontend/src/api/`（新增 search/graph 等接口）、`frontend/src/views/{Search,Graph}*`、`frontend/src/components/workbench/`（搜索/双链/图谱相关组件及 `SidebarNav.vue`、`NoteEditorPanel.vue` 联动）、`frontend/src/stores/`、`frontend/src/router/index.ts`、`frontend/src/styles/`
- **禁止修改**：
  - `backend/config/`、`backend/apps/accounts/`、`backend/apps/common/`、`backend/apps/attachments/`、`frontend/package.json`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`

---

## 四、验收标准

```powershell
# 后端
Set-Location "d:\antigravity space\pkm\backend"
.\.venv\Scripts\python.exe manage.py check
.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run
.\.venv\Scripts\python.exe -m pytest -v

# 前端
Set-Location "d:\antigravity space\pkm\frontend"
npm run type-check
npm run build
```

其中 `backend/tests/test_search_links_graph.py` 必须覆盖：
1. `[[双链]]` 解析（含代码块忽略、防自链）、保存同步与悬空双链自动补全；
2. 反向链接与知识图谱过滤软删除笔记；
3. 全文搜索标题权重优先、筛选组合、HTML 转义防 XSS 高亮；
4. **跨用户越权隔离**（用户 A 搜索/图谱/标题联想/反向链接均无法看到或访问用户 B 数据，访问他人 `backlinks` 返回 `404`）。
