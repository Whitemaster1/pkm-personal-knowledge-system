# 工单 M8：已有标签优先自动打标签、语义关联推荐与混合拍照识图

- **阶段**：M8
- **承接模块**：`[模块5] AI 引擎（RAG / 自动标签 / 混合 OCR）`（`conversationId`: `091a4929-5dba-441c-b506-cdb156586ff2`）
- **前置必读**：[TEAM_CHARTER.md](../../TEAM_CHARTER.md)、[API_CONTRACTS.md](../API_CONTRACTS.md)、[MODULE_STATUS.md](../MODULE_STATUS.md)、[HANDOFF_LEAD.md](../HANDOFF_LEAD.md)

---

## 一、工作流程要求

1. 接单后，先阅读前置必读文档与既有 `apps/ai/`、`apps/notes/`、`apps/attachments/`、`apps/accounts/`、`frontend/` 相关代码，遵循契约要求、审美基调与文件边界。
2. 严格遵守本工单的**多用户隔离、无 Key 优雅降级、混合 OCR 路由规则与文件边界**。
3. 完成后汇报修改文件与实测结果，等待主管跨模块验收与进度看板更新。

---

## 二、业务目标与硬性约束

### 1. 后端能力（Django 5.2 + DRF + OpenAI 兼容 + RapidOCR）
- **`NoteOCRRecord` 模型（`backend/apps/ai/models.py` + 迁移 `0002_noteocrrecord.py`）**：
  - 字段：`owner`（`ForeignKey(User, on_delete=CASCADE)`）、`note`（`OneToOneField("notes.Note", on_delete=CASCADE, related_name="ocr_record")`）、`attachment`（`ForeignKey("attachments.Attachment", on_delete=SET_NULL, null=True, blank=True, related_name="ocr_records")`）、`engine`（`"rapidocr"` / `"vision_llm"`）、`confidence`（`FloatField(default=0.0)`）、`upgraded_to_vision`（`BooleanField(default=False)`）、`upgrade_reason`（`CharField(max_length=120, blank=True, default="")`）、`raw_text`（`TextField(blank=True, default="")`）、`created_at`、`updated_at`。
- **已有标签优先自动打标签（`backend/apps/ai/services/tagging.py` + 视图）**：
  - `POST /api/notes/{id}/suggest-tags/`：校验笔记归属当前用户且未软删除（否则 `404`；非法/超 64 位 pk 返 `404`）；未配置 AI Key 返回 `503`（`code: "ai_not_configured"`）。
  - 请求体可选 `{"apply": false}`；向 LLM 提供当前用户全部已有标签名称列表，**严格优先从已有标签中选取**，仅当已有标签无法覆盖核心主题时才补充至多 2 个新标签，按 `iexact` 去重总计返回 3~5 条建议（每条含 `name, is_existing, tag_id, color`）；`apply=true` 时创建缺失标签并绑定至该笔记（注意同用户 `Tag` `iexact` 唯一性并发安全）。
  - 联动 `UserProfile.auto_tag_on_save`：在 `apps/ai/signals.py` 扩展 `post_save` 信号——当用户开启 `auto_tag_on_save`、已配置 AI Key、且当前笔记无任何标签且拥有实质正文时，在 `on_commit`（遵循 `AI_INDEX_SYNC`）异步触发自动打标并绑定，异常不阻塞笔记保存。
- **语义关联推荐（`backend/apps/ai/services/related.py` + 视图）**：
  - `GET /api/notes/{id}/related/?limit=5`：校验笔记归属且未软删除（否则 `404`）；严格限定 `owner=request.user` 且 `is_deleted=False`，排除当前笔记自身。
  - 已配置 AI 且存在向量时使用 ChromaDB 向量相似度 + BM25 混合评分（`strategy: "hybrid"`）；未配置 AI Key 或笔记尚未向量化时自动降级为纯本地中英文 BM25 相似度推荐（`strategy: "bm25_fallback"`，永远正常返回 `200 OK`）。
  - 结合 `NoteLink` 标注 `already_linked`（当前笔记出链是否已含目标笔记），返回 `{note_id, strategy, items}`。
- **混合拍照识图与 AI 高精度重识（`backend/apps/ai/services/ocr.py` + 视图）**：
  - `POST /api/notes/from-image/`（`multipart/form-data`）：
    - 校验 `image`（必填，≤ 10MB，白名单禁 SVG/HTML/脚本，Pillow 验真并 `seek(0)`）；可选 `title`、`category`（默认 `null` 即「未分类收件箱」，零必填；传入他人分类返 `400`）、`prefer_vision`（默认 `false`）；
    - **混合路由**：
      - `prefer_vision=false`：优先执行本地免费 `RapidOCR`，计算平均置信度 `confidence` 与数学公式/手写特征（如常见符号 `∑∫√≠≤≥^_{}`、多行分数/等式比例或低置信度 `< 0.72` / 文本过短）；若触发升级条件且已配置 AI Key，则自动升级调用 Vision LLM（使用 `settings.VISION_MODEL` 或回落 `effective_llm_model`）输出带 LaTeX 的 Markdown（`upgraded_to_vision=true`）；未配置 AI Key 则保留 RapidOCR 结果并附带 `warning`；
      - `prefer_vision=true`：已配置 AI Key 时直走 Vision LLM；未配置 Key 且本地 RapidOCR 可用时降级走 RapidOCR 并附带 `warning`；两者皆不可用返 `503`；
    - 事务内落库笔记、保存原图 `Attachment(is_image=True, note=note)` 与 `NoteOCRRecord`，触发 M4 `sync_note_links` / `resolve_dangling_links` 及 M7 索引信号，返回 `201 Created`（含 `note` 与 `ocr` 详情）。
  - `GET /api/notes/{id}/ocr-info/`：校验笔记归属与未软删除（否则 `404`），返回 `{has_source_image, ocr}`；
  - `POST /api/notes/{id}/reocr-vision/`：校验归属与未软删除（否则 `404`），无关联原图返 `400`，未配置 AI Key 返 `503`；调用 Vision LLM 重识原图后，通过 `record_note_version_on_update` 自动保存原稿快照确保可回滚，再更新正文、`NoteOCRRecord` 与 M4 双链，返回 `{note, ocr}`。

### 2. 前端能力（Vue 3 + TypeScript + Element Plus）
- **保持极简圆弧与独立滚轮基调**：延续工作台柔和圆角、全站弹簧回弹按钮、独立区块 `overscroll-behavior: contain`、PC + 手机双端响应式，**禁止修改 `frontend/package.json`**。
- **侧栏拍照识图入口与弹窗（`SidebarNav.vue` & `PhotoCaptureDialog.vue`）**：
  - 在工作台侧栏新增「拍照识图」入口；
  - `PhotoCaptureDialog.vue` 支持选图/拖拽/手机端调起相机（`capture="environment"`）、零必填默认入「未分类收件箱」（可选折叠指定分类/标题）、可勾选「含公式/手写（优先高精度识图）」，识别完成后直接打开新建笔记并展示引擎徽章（本地免费 RapidOCR / AI Vision 升级）。
- **编辑区 M8 交互集成（`NoteEditorPanel.vue` & `RelatedNotesPanel.vue`）**：
  - 标签属性行旁新增「AI 建议标签」按钮（当 `ai_configured === true` 时展示），点击弹窗/浮层预览推荐标签（区分「已有标签」与「新建标签」），支持一键全部应用或勾选应用；
  - 当当前笔记有关联拍照原图（`/api/notes/{id}/ocr-info/` `has_source_image === true`）时，在编辑区展示可折叠「对照原图」卡片（支持点击预览原图）与一键「AI 高精度重识」按钮（`ai_configured === true` 时可点或未配置时提示）；
  - 编辑区底部「反向链接」区域同列或相邻集成可折叠 `RelatedNotesPanel.vue`（语义关联推荐）：展示相关笔记、匹配策略（混合推荐/关键词推荐）与评分，支持点击「打开」及一键「插入 `[[双链]]`」（若尚未建链则直接插入到编辑器正文并标为已链接）。

---

## 三、文件边界与禁止越权

- **允许新建与修改**：
  - 后端：`backend/apps/ai/`（`models.py`、迁移、`serializers.py`、`views.py`、`urls.py`、`admin.py`、`signals.py`、`services/{tagging,related,ocr}.py`）、`backend/tests/test_ai_m8_ocr_tags_related.py`
  - 前端：`frontend/src/api/ai.ts`、`frontend/src/components/workbench/{SidebarNav,NoteEditorPanel,PhotoCaptureDialog,RelatedNotesPanel}.vue`、`frontend/src/styles/`（如需微调）
- **禁止修改**：
  - `backend/config/`、`backend/requirements/`、`backend/apps/{accounts,common,notes,attachments,sharing}/`、`frontend/package.json`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`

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

其中 `backend/tests/test_ai_m8_ocr_tags_related.py` 必须覆盖（通过 mock OpenAI/Vision 与 mock/实测 RapidOCR）：
1. 已有标签优先推荐与 `apply=true` 复用/新建绑定、`UserProfile.auto_tag_on_save` 信号自动打标、无 Key 返 `503`；
2. 语义关联推荐混合排序与无 Key 时 `bm25_fallback` 优雅降级、排除自身/软删/他人笔记、`already_linked` 状态准确；
3. 混合拍照识图（零必填入未分类、高置信度走 RapidOCR、低置信度/公式特征或手动勾选自动升级 Vision LLM、无 Key 降级带 warning、图片安全校验禁 SVG/超大文件、`Attachment` 与 `NoteOCRRecord` 入库）；
4. `ocr-info` 与 `reocr-vision`（无原图返 `400`、未配置 Key 返 `503`、重识前生成 M5 历史快照可回滚、重建 M4 双链）；
5. 跨用户越权隔离（`404`/`400`、64 位整数 pk 拦截）与 OpenAPI Schema 零警告。
