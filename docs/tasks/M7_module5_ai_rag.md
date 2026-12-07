# 工单 M7：AI 底座、结构分块与混合检索 RAG

- **阶段**：M7
- **承接模块**：`[模块5] AI 引擎（RAG / 自动标签 / 混合 OCR）`（`conversationId`: `091a4929-5dba-441c-b506-cdb156586ff2`）
- **前置必读**：[TEAM_CHARTER.md](../../TEAM_CHARTER.md)、[API_CONTRACTS.md](../API_CONTRACTS.md)、[MODULE_STATUS.md](../MODULE_STATUS.md)、[HANDOFF_LEAD.md](../HANDOFF_LEAD.md)

---

## 一、工作流程要求

1. 接单后，先阅读前置必读文档与既有 `apps/ai/`、`apps/notes/`、`frontend/` 相关代码，遵循契约要求、审美基调与文件边界。
2. 严格遵守本工单的**多用户隔离、无 Key 优雅降级、UI 文案规范与文件边界**。
3. 完成后汇报修改文件与实测结果，等待主管跨模块验收与进度看板更新。

---

## 二、业务目标与硬性约束

### 1. 后端能力（Django 5.2 + DRF + OpenAI 兼容 + ChromaDB）
- **`AIQueryLog` 模型（`backend/apps/ai/models.py` + 迁移）**：
  - 字段：`owner`（`ForeignKey(User, on_delete=CASCADE, related_name="ai_query_logs")`）、`question`（`TextField`）、`answer`（`TextField(blank=True, default="")`）、`scope_json`（`JSONField(default=dict)`）、`retrieved_chunks`（`JSONField(default=list)`）、`citations`（`JSONField(default=list)`）、`model_name`（`CharField(max_length=120, blank=True, default="")`）、`latency_ms`（`PositiveIntegerField(default=0)`）、`retrieval_ms`（`PositiveIntegerField(default=0)`）、`feedback`（`SmallIntegerField(default=0)`，枚举 `-1 / 0 / 1`）、`created_at`（`DateTimeField(auto_now_add=True)`）。
  - 索引：`(owner, -created_at)`。
- **信号解耦挂载（`apps/ai/signals.py` + `apps/ai/apps.py`）**：
  - 在 `AiConfig.ready()` 注册接收 `Note` 的 `post_save` 与 `post_delete` 信号（**禁止修改 `backend/apps/notes/`**）；
  - 通过 `transaction.on_commit` 触发索引或删除向量：当 `is_deleted=True` 或被物理删除时清理该笔记在 ChromaDB 的向量分块；当 `ai_configured == false` 时静默跳过且**绝不将笔记标为 `failed`**；当 `AI_INDEX_SYNC=True` 时同步执行（供测试确定性验证），否则提交后台线程池异步执行。
- **OpenAI 兼容客户端与无 Key 优雅降级（`services/client.py`）**：
  - 基于 `settings.LLM_API_KEY`、`LLM_BASE_URL`、`LLM_MODEL`、`EMBEDDING_MODEL`、`AI_REQUEST_TIMEOUT` 封装统一 OpenAI 兼容客户端；
  - `GET /api/ai/status/` 对所有登录用户永远返回 `200 OK`，包含配置状态与当前用户活跃笔记索引统计；
  - 未配置 `LLM_API_KEY` 时，`POST /api/ai/ask/` 与 `POST /api/notes/{id}/reindex/` 返回 `503 Service Unavailable`（`code: "ai_not_configured"`）。
- **Markdown 结构分块（`services/chunker.py`）**：
  - 按 Markdown 标题层级（`#` ~ `######`）与段落边界切分，生成 `section_path` 面包屑（如 `"第一章 > 核心公式"`）与平滑字符窗口重叠；
  - 保护 fenced code block 与 `$$...$$` 块级公式不被从中间强行截断。
- **ChromaDB 强隔离存储与索引状态机（`services/vector_store.py` & `services/indexer.py`）**：
  - 从 `settings.CHROMA_PERSIST_DIR` 初始化 `PersistentClient`（支持测试覆写至临时目录）；
  - 所有写入与检索必须携带 `owner_id` 与 `note_id` 元数据并在 `where` 条件强制过滤 `owner_id == user.id`；
  - 索引执行期间维护 `Note.index_status`（`pending` -> `processing` -> `completed` / `failed`）与 `index_error`。
- **混合检索与 SSE 流式 RAG（`services/bm25.py` & `services/rag.py` + 视图）**：
  - 纯 Python 中英文混合分词 BM25（无需重型外部词典）；
  - 在 `owner=request.user` 且 `is_deleted=False`（支持 `category`、`include_children`、`tags` 筛选，他人分类/标签返 `400`）范围内并行执行向量检索与 BM25 检索，采用 RRF（`k=60`）融合排序取 `top_k`；
  - `POST /api/ai/ask/` 支持多轮 `history`（最近 10 轮）与 `stream=true/false`；`stream=true` 输出 `text/event-stream`（`Cache-Control: no-store`，依次输出 `trace`、`delta`、`done` 或 `error` 事件）；问答结束后落库 `AIQueryLog`；
  - `GET /api/ai/logs/` 分页列表、`POST /api/ai/logs/{id}/feedback/`（仅本人日志，越权或非法/超 64 位整数 pk 返 `404`）、`POST /api/notes/{id}/reindex/`（越权/软删/超 64 位 pk 返 `404`）。

### 2. 前端能力（Vue 3 + TypeScript + Element Plus）
- **保持极简圆弧与独立滚轮基调**：延续工作台柔和圆角、全站弹簧回弹按钮、独立区块 `overscroll-behavior: contain`、PC + 手机双端响应式，**禁止修改 `frontend/package.json`**。
- **侧栏入口与路由（`SidebarNav.vue` & `router/index.ts`）**：
  - 在「知识探索」分组新增「AI 问答」入口及受保护路由 `/ai`；
- **AI 问答工作台（`views/AIChatView.vue` + `components/workbench/RagTracePanel.vue`）**：
  - 复用 `WorkbenchPageShell.vue`；
  - 当 `/api/health/` 的 `ai_configured == false`（或 `/api/ai/status/` `configured == false`）时，展示极简无 Key 降级引导卡片，不报网络错误；
  - 已配置时提供：顶部知识范围筛选（分类含子分类 + 标签）、多轮追问对话流与「开启新对话」、基于 `fetch` 读取 SSE 流式逐字展示、答案内 `[1]` 引用角标点击跳转对应笔记、每条回答可折叠「查看检索过程」面板（`RagTracePanel.vue`：向量排名、BM25 排名、RRF 融合分、检索耗时与命中片段）、赞/踩反馈及历史记录查看；
- **编辑区索引状态与重试（`NoteEditorPanel.vue`）**：
  - 严格遵守既定文案：**`后台处理中` / `处理完成` / `处理失败`**；
  - 仅在 `ai_configured === true` 时展示；当状态为 `failed` 时附带「重试」按钮调用 `POST /api/notes/{id}/reindex/` 并刷新状态；`ai_configured === false` 时隐藏。

---

## 三、文件边界与禁止越权

- **允许新建与修改**：
  - 后端：`backend/apps/ai/`（`models.py`、迁移、`serializers.py`、`views.py`、`urls.py`、`admin.py`、`apps.py`、`signals.py`、`services/{__init__,client,chunker,bm25,vector_store,indexer,rag}.py`）、`backend/tests/test_ai_rag.py`
  - 前端：`frontend/src/api/ai.ts`、`frontend/src/router/index.ts`、`frontend/src/views/AIChatView.vue`、`frontend/src/components/workbench/{SidebarNav,NoteEditorPanel,RagTracePanel}.vue`、`frontend/src/styles/`（如需微调）
- **禁止修改**：
  - `backend/config/`、`backend/requirements/`、`backend/apps/accounts/`、`backend/apps/common/`、`backend/apps/notes/`、`backend/apps/attachments/`、`backend/apps/sharing/`、`frontend/package.json`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`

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

其中 `backend/tests/test_ai_rag.py` 必须覆盖（通过 mock OpenAI 客户端与隔离临时 `CHROMA_PERSIST_DIR`）：
1. 无 Key 优雅降级（`/api/ai/status/` 返回 200 `configured=false`、保存笔记不标 `failed`、`ask` 与 `reindex` 返回 `503`）；
2. Markdown 结构分块不截断 fenced code block 与 `$$` 块级公式；
3. ChromaDB 按 `owner_id` 强隔离、中英文 BM25 + RRF（`k=60`）融合排序、分类/标签范围筛选（他人分类/标签返 `400`）与软删向量清理；
4. `POST /api/ai/ask/` SSE 流式（`trace` / `delta` / `done` / 上游异常 `error`）与非流式输出、多轮 `history`、`AIQueryLog` 落库与赞踩反馈越权 `404`；
5. `POST /api/notes/{id}/reindex/` 状态转换、越权/软删除/超 64 位整数 pk 返回 `404` 及 OpenAPI Schema 零警告。
