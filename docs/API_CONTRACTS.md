# PKM 跨模块 API 契约（API CONTRACTS）

> 本文档由 **主管总控** 维护，是前后端联调及各模块员工共同遵守的唯一接口契约。

## 一、全局约定

- **API 前缀**：`/api/`
- **认证方式**：HTTP Header `Authorization: Bearer <access_token>`（公开接口如 `/api/health/`、`/api/share/<token>/` 除外）
- **标准分页格式**：
  ```json
  {
    "count": 42,
    "next": "http://.../api/notes/?page=2",
    "previous": null,
    "results": []
  }
  ```
  - 高频大数据列表（如 `/api/notes/`）使用 `StandardPagination`；树形与字典类全量接口（`/api/categories/`、`/api/categories/tree/`、`/api/tags/`）不分页直接返回数组，避免侧栏导航截断。
- **跨用户越权与外键归属错误码边界**：
  - 路径资源 ID 属于他人或已软删除：统一返回 `404 Not Found`（避免暴露其他用户资源 ID 是否存在）。
  - 请求体中尝试绑定他人外键（如 `parent`、`category`、`tags`）：统一拦截并返回 `400 Bad Request`。
- **前端 AI 可用性来源**：
  - 前端统一通过 `GET /api/health/` 返回的 `ai_configured` 判断是否显示 AI 后台状态与功能入口，不修改 `/api/auth/me/`。
- **AI 后台状态枚举约定**（`Note.index_status`）：
  - `pending` / `processing` -> 前端展示 **`后台处理中`**
  - `completed` -> 前端展示 **`处理完成`**
  - `failed` -> 前端展示 **`处理失败`**（附带「重试」操作）
  - 服务端未配置 AI 时（`/api/health/` 中 `ai_configured == false`），前端隐藏该状态标识。

---

## 二、接口清单与状态

### 0. 系统基础（M0 已实现）

| 方法与路径 | 鉴权 | 说明 | 状态 |
|---|---|---|---|
| `GET /api/health/` | 匿名 | 返回 `{status, version, database, ai_configured, ocr_available}` | 已实现 (M0) |
| `GET /api/schema/` | 匿名 | OpenAPI 3.0 Schema JSON | 已实现 (M0) |
| `GET /api/docs/` | 匿名 | Swagger UI | 已实现 (M0) |
| `GET /api/redoc/` | 匿名 | ReDoc API 文档 | 已实现 (M0) |

### 1. 用户认证与个人中心（模块 1 · M1 已实现）

| 方法与路径 | 鉴权 | 说明 | 状态 |
|---|---|---|---|
| `POST /api/auth/register/` | 匿名 | 注册并返回 `{access, refresh, user}`（自动补建 `UserProfile` 与新手笔记钩子） | 已实现 (M1) |
| `POST /api/auth/login/` | 匿名 | 登录并返回 `{access, refresh, user}` | 已实现 (M1) |
| `POST /api/auth/refresh/` | 匿名 | 使用 `refresh` 换取新的 `access`（支持轮换 `refresh`） | 已实现 (M1) |
| `GET / PATCH /api/auth/me/` | JWT | 获取或更新 `{id, username, email, nickname, bio, auto_tag_on_save, date_joined}` | 已实现 (M1) |
| `POST /api/auth/change-password/` | JWT | 校验原密码并更新密码 | 已实现 (M1) |

### 2. 笔记、分类、标签、附件、回收站与版本历史（模块 2 · M2/M3/M5 已实现）

| 方法与路径 | 鉴权 | 说明 | 状态 |
|---|---|---|---|
| `GET / POST /api/categories/` | JWT | 分类列表（不分页）与新建，同用户同级按 `iexact` 唯一 | 已实现 (M2) |
| `GET /api/categories/tree/` | JWT | 单次查询内存组树（不分页），节点含 `note_count` 与 `children` | 已实现 (M2) |
| `PATCH / DELETE /api/categories/{id}/` | JWT | 更新/移动父级（防环+上限 10 层）；删除时笔记置空，含子分类默认 `400` 阻断，传 `?strategy=promote` 提升子分类（重名仍 `400`） | 已实现 (M2) |
| `GET / POST /api/tags/`、`PATCH / DELETE /api/tags/{id}/` | JWT | 标签列表（不分页）与增改删，同用户 `iexact` 唯一，跨用户可同名，`color` 默认 `#3B82F6` | 已实现 (M2) |
| `GET / POST /api/notes/` | JWT | 笔记分页列表（支持 `category`/`include_children`/`tag`/`is_favorite`/`ordering`）与新建 | 已实现 (M2) |
| `GET / PATCH / DELETE /api/notes/{id}/` | JWT | 详情与更新（返回只读 `category_detail`/`tags_detail`/`content_hash`；`PATCH` 支持 `expected_updated_at` 乐观锁，冲突返 `409 Conflict` + `server_note`；`DELETE` 软删除） | 已实现 (M2) |
| `POST /api/notes/{id}/favorite/` | JWT | 收藏切换（同时支持无参 Toggle 与传 `{"is_favorite": bool}`） | 已实现 (M2) |
| `GET / POST / DELETE /api/attachments/` | JWT | 附件分页列表（支持 `?note=`、`?is_image=`）、上传（`multipart/form-data`，≤10MB，扩展名/Pillow 验真，禁止 SVG/HTML/脚本，绑定归属笔记）与删除（`transaction.on_commit` 清理磁盘文件） | 已实现 (M3) |

- **回收站接口（模块 2 · M5 已实现）**（JWT，严格限定 `owner=request.user` 且 `is_deleted=True`，访问他人或未删除笔记统一返回 `404`）：
  - `GET /api/trash/`：回收站分页列表（`StandardPagination`），按 `-deleted_at, -id` 倒序返回 `{id, title, excerpt, category_detail, tags_detail, is_favorite, deleted_at, days_remaining, updated_at}`（默认保留期 `TRASH_RETENTION_DAYS = 30`，`days_remaining` 最小为 `0`）。
  - `POST /api/trash/{id}/restore/`：恢复软删除笔记（置 `is_deleted=False, deleted_at=None`），自动联动双链 `sync_note_links` 与 `resolve_dangling_links`，返回恢复后的完整 `NoteDetailSerializer`（`200 OK`）。
  - `DELETE /api/trash/{id}/`：彻底物理删除单篇软删除笔记（级联清理 `NoteVersion` 与出链 `NoteLink`，关联 `Attachment.note` 遵循 `SET_NULL` 保留），返回 `204 No Content`。
  - `DELETE /api/trash/empty/`：清空当前用户回收站内全部已软删除笔记，返回 `200 OK` 及 `{"deleted_count": N}`。
- **版本历史接口（模块 2 · M5 已实现）**（JWT，严格限定 `owner=request.user` 且 `is_deleted=False`，访问他人或已软删除笔记统一返回 `404`）：
  - `GET /api/notes/{id}/versions/`：返回该笔记的历史版本列表（不分页，按 `-version_number` 倒序，单篇最多保留 `NOTE_MAX_VERSIONS = 50` 条），每项结构 `{id, version_number, title, content_hash, change_summary, created_at}`。
  - `GET /api/notes/{id}/versions/{vid}/`：返回指定快照完整内容及与当前正文的对比结果（方向：`old` 为该历史版本，`new` 为当前最新正文，后端基于 `difflib.SequenceMatcher` 生成纯文本行级 diff）：
    ```json
    {
      "id": 101,
      "note_id": 12,
      "version_number": 3,
      "title": "历史标题",
      "content": "历史 Markdown 正文",
      "content_hash": "...",
      "change_summary": "内容更新",
      "created_at": "2026-12-02T09:00:00Z",
      "current_title": "当前标题",
      "diff_lines": [
        {"type": "equal", "text": "未变化行", "old_line": 1, "new_line": 1},
        {"type": "delete", "text": "历史版本该行", "old_line": 2, "new_line": null},
        {"type": "insert", "text": "当前版本该行", "old_line": null, "new_line": 2}
      ],
      "diff_stats": {"added": 1, "removed": 1}
    }
    ```
  - `POST /api/notes/{id}/versions/{vid}/restore/`：回滚至指定版本；在事务行锁内若当前状态与最新快照不一致则先保存「回滚前自动备份」快照，随后写回目标版本的 `title` 与 `content` 并新增一条 `从版本 v{N} 恢复` 快照，同步触发双链解绑/重建，返回更新后的完整 `NoteDetailSerializer`（`200 OK`）。

### 3. 搜索、双向链接与知识图谱（模块 3 · M4 已实现）

- `GET /api/notes/titles/?q=`（JWT）：轻量返回当前用户未删除笔记的 `{id, title}` 列表（支持 `?q=` 模糊过滤，按 `updated_at` 倒序，最多返回 50 条，不分页），供编辑器 `[[` 双链输入联想使用。
- `GET /api/search/`（JWT）：全文搜索（分页，使用 `StandardPagination`）。
  - 查询参数：`q`（关键词，支持空格分词）、`category`（分类 ID）、`include_children`（`true`/`false`，默认 `false`）、`tag`（标签 ID）、`is_favorite`（`true`/`false`）、`page`、`page_size`。
  - 排序规则：标题命中优先于正文命中，同权重按 `-updated_at` 排序；严格过滤 `owner=request.user` 与 `is_deleted=False`。
  - 每条结果结构：
    ```json
    {
      "id": 12,
      "title": "笔记标题",
      "title_highlighted": "笔记<mark>标题</mark>",
      "snippet": "...包含<mark>关键词</mark>的上下文摘要...",
      "match_count": 2,
      "category_detail": {"id": 1, "name": "分类"},
      "tags_detail": [{"id": 2, "name": "标签", "color": "#3B82F6"}],
      "is_favorite": false,
      "updated_at": "2026-12-02T10:00:00Z"
    }
    ```
  - 安全要求：所有原始标题与片段文本须先做 HTML 转义，再插入 `<mark>...</mark>` 标签，防止 XSS。
- `GET /api/notes/{id}/backlinks/`（JWT）：
  - 校验笔记 `{id}` 归属当前用户且未软删除，否则返回 `404 Not Found`。
  - 返回结构：`{"note_id": 12, "backlinks": [{"id": 5, "title": "来源笔记", "excerpt": "...[[笔记标题]]...", "updated_at": "..."}], "outlinks": [{"target_id": 8, "target_title": "目标笔记", "exists": true}]}`（所有关联均过滤已软删除与非当前用户笔记）。
- `GET /api/graph/`（JWT）：
  - 可选查询参数：`category`（按分类筛选子图）、`include_isolated`（`true`/`false`，默认 `true`）。
  - 返回当前用户未删除笔记构成的图谱：
    ```json
    {
      "nodes": [
        {"id": 1, "title": "笔记A", "category_id": 2, "category_name": "入门", "degree": 3, "is_favorite": true, "updated_at": "..."}
      ],
      "links": [
        {"source": 1, "target": 2}
      ]
    }
    ```
  - 仅包含两端均为未删除且同属当前用户的有效边，去重且不含自环。

### 4. 分享、导出与批量导入（模块 4 · M6 已实现）

- **公开分享管理（JWT，严格限定 `owner=request.user`，访问他人或已软删除笔记返 `404`）**：
  - `POST /api/notes/{id}/share/`：为指定未软删除笔记创建或更新公开分享配置。
    - 请求体（均可选）：`{"is_active": true, "expires_at": "2026-12-31T23:59:59Z" | null, "password": "明文密码" | "" | null}`（传非空字符串设置/更新密码并经 `make_password` 哈希存库；传 `""` 清除密码；省略或传 `null` 保持现有密码不变；新建时使用 `secrets.token_urlsafe(24)` 生成唯一 `token`）。
    - 返回（`200`/`201`）：`{id, note_id, note_title, token, share_path, has_password, expires_at, is_active, is_expired, view_count, created_at, updated_at}`。
  - `GET /api/shares/`（不分页，按 `-created_at, -id` 倒序）：列出当前用户全部有效笔记的分享记录。
  - `PATCH / DELETE /api/shares/{id}/`：更新单条分享的 `is_active` / `expires_at` / `password` 或永久撤销删除（`204`）；越权访问返 `404`。
- **公开分享访问（匿名 `AllowAny`）**：
  - `GET /api/share/{token}/` & `POST /api/share/{token}/`：
    - `token` 不存在、`is_active=False` 或关联笔记已软删除：统一返回 `404 Not Found`；
    - 已超过 `expires_at`：返回 `410 Gone`（`{"detail": "该分享链接已过期", "code": "share_expired"}`）；
    - 设有访问密码时：`GET` 不泄露正文，返回 `200 OK` 及 `{"requires_password": true, "title": "...", "expires_at": ..., "author_name": "..."}`；客户端通过 `POST` 提交 `{"password": "..."}` 校验，密码错误返回 `403 Forbidden`（`{"detail": "访问密码错误", "code": "invalid_share_password"}`）；
    - 校验通过或无密码时：原子递增 `view_count`（`F("view_count") + 1`），返回：
      ```json
      {
        "requires_password": false,
        "title": "笔记标题",
        "content": "原始 Markdown 正文",
        "rendered_html": "经 markdown + bleach 白名单清洗后的安全 HTML",
        "author_name": "作者昵称或用户名（不暴露邮箱）",
        "category_name": "分类名或 null",
        "tags": [{"name": "标签", "color": "#3B82F6"}],
        "updated_at": "2026-12-06T10:00:00Z",
        "expires_at": null,
        "view_count": 5
      }
      ```
    - 安全要求：`rendered_html` 必须经 `bleach.clean` 严格白名单过滤，禁止 `<script>`、`<iframe>`、`on*` 事件属性与 `javascript:` / `data:` 危险协议。
- **笔记导出（JWT，仅限当前用户未软删除笔记）**：
  - `GET /api/notes/{id}/export/md/`：导出单篇 UTF-8 `.md`（含 YAML Frontmatter：`title`、`category`、`tags`、`created_at`、`updated_at`），响应头含 RFC 5987 安全 `Content-Disposition` 附件名；越权或已软删除返 `404`。
  - `GET /api/export/zip/`（可选 `?category=` 与 `?include_children=true/false`）：按分类树目录结构打包未软删除笔记为 `.zip`（重名自动追加序号、严格清洗路径段防穿越；含空分类或未分类归入根目录/`未分类`）。
- **批量导入（JWT，`multipart/form-data`）**：
  - `POST /api/notes/import/`：字段 `files`（支持多文件上传，同时兼容单文件字段 `file`）及可选 `category`（须校验归属当前用户，他人分类返 `400`）。支持 `.md` / `.zip` / `.pdf`，单文件 ≤ 10MB；ZIP 须限制最大解压条目数（如 ≤ 200）与最大总解压体积（如 ≤ 30MB）防 Zip Bomb，严格拦截绝对路径与 `..` 路径穿越。
    - `.md`：解析可选 YAML Frontmatter（`title`/`tags`），自动按同用户 `iexact` 复用/创建标签；
    - `.zip`：提取其中的 `.md` 文件并按子目录层级自动映射/创建分类树（遵循 10 层上限，忽略 `__MACOSX` 与隐藏文件）；
    - `.pdf`：使用 `pypdf` 逐页提取文本并转换为 Markdown（若无可选文本则计入 `skipped` 并给出扫描件友好提示）；
    - 导入后自动触发 M4 `sync_note_links` 与 `resolve_dangling_links` 建立双链，返回 `201 Created`（全跳过/部分失败按明细返回 `200`/`400`）：
      ```json
      {
        "imported_count": 3,
        "skipped_count": 1,
        "notes": [{"id": 21, "title": "导入标题", "category_id": 2, "source_file": "a.md"}],
        "errors": [{"file": "scan.pdf", "reason": "未检测到可提取文本（可能为纯扫描图片 PDF）"}]
      }
      ```

### 5. AI 引擎（模块 5 · M7/M8/M9 已全部实现）

- **AI 状态与索引统计（M7 已实现）**：
  - `GET /api/ai/status/`（JWT）：返回当前 AI 配置状态与当前用户活跃笔记索引统计（未配置 Key 时正常返回 `200`，绝不报错）：
    ```json
    {
      "configured": false,
      "llm_model": "",
      "embedding_model": "",
      "base_url_configured": false,
      "message": "未配置 LLM_API_KEY，当前处于无 AI 降级模式",
      "index_stats": {"total": 12, "completed": 0, "pending": 12, "processing": 0, "failed": 0}
    }
    ```
  - `POST /api/notes/{id}/reindex/`（JWT）：校验笔记归属当前用户且未软删除（否则返回 `404`；非正整数/超 64 位整数 pk 返 `404`）；当 `ai_configured == false` 时返回 `503 Service Unavailable`（`{"detail": "AI 服务未配置，请先配置 LLM_API_KEY", "code": "ai_not_configured"}`）；已配置时触发该笔记分块与 ChromaDB 向量重建（更新 `index_status`），返回 `200`/`202` 及 `{"note_id": 12, "index_status": "pending" | "completed" | "failed", "index_error": ""}`。
- **混合检索 RAG 流式问答与可观测性（M7 已实现）**：
  - `POST /api/ai/ask/`（JWT）：
    - 请求体：
      ```json
      {
        "question": "如何理解梯度下降？",
        "history": [{"role": "user", "content": "..."}, {"role": "assistant", "content": "..."}],
        "category": 2,
        "include_children": true,
        "tags": [1, 3],
        "top_k": 5,
        "stream": true
      }
      ```
      （校验 `question` 非空且长度 ≤ 2000；`history` 最多取最近 10 轮且校验 `role` 为 `user`/`assistant`；若 `category` 或 `tags` 属于他人返回 `400`；未配置 AI 时返回 `503` `ai_not_configured`。）
    - 检索隔离：ChromaDB 向量检索（按 `owner_id` 元数据强过滤）+ 纯 Python 中英文 BM25 关键词检索 + RRF（`k=60`）融合排序，严格限定 `owner=request.user` 且 `is_deleted=False`。
    - 当 `stream=true`（默认）：返回 `text/event-stream` SSE 事件流（`Cache-Control: no-store`）：
      - `event: trace`：`data: {"retrieval_ms": 18, "scope": {...}, "chunks": [{"citation_index": 1, "note_id": 12, "note_title": "...", "section_path": "原理 > 推导", "snippet": "...", "vector_rank": 1, "bm25_rank": 2, "rrf_score": 0.0325}]}`
      - `event: delta`：`data: {"content": "流式增量文本"}`
      - `event: done`：`data: {"log_id": 88, "answer": "完整回答", "citations": [{"index": 1, "note_id": 12, "note_title": "...", "section_path": "..."}], "latency_ms": 1240, "retrieval_ms": 18, "model_name": "..."}`
      - 发生上游模型异常时发送 `event: error`：`data: {"detail": "友好的错误说明", "code": "ai_upstream_error"}`
    - 当 `stream=false`：返回 `200 OK` JSON，包含 `{log_id, answer, citations, trace: {retrieval_ms, scope, chunks}, latency_ms, model_name}`。
  - `GET /api/ai/logs/`（JWT，标准分页 `StandardPagination`）：按 `-created_at, -id` 倒序返回当前用户历史问答日志（含 `id, question, answer, scope_json, retrieved_chunks, citations, model_name, latency_ms, retrieval_ms, feedback, created_at`）。
  - `POST /api/ai/logs/{id}/feedback/`（JWT）：提交赞/踩反馈 `{"feedback": 1 | -1 | 0}`，仅允许操作本人日志（他人或不存在/非法 pk 返 `404`），返回 `{id, feedback}`。
- **自动打标签与语义关联推荐（M8 已实现）**：
  - `POST /api/notes/{id}/suggest-tags/`（JWT）：校验笔记归属当前用户且未软删除（否则 `404`；非法/超 64 位 pk 返 `404`）；未配置 AI Key 返 `503`（`code: "ai_not_configured"`）。
    - 请求体（可选）：`{"apply": false}`（默认 `false` 仅返回建议；传 `true` 时自动创建缺失新标签并绑定到该笔记）。
    - 核心规则：向 LLM 提供用户已有全部标签列表，**严格优先复用已有标签**，仅在已有标签无法覆盖时补充至多 2 个新标签，总计返回 `3~5` 条按 `iexact` 去重建议：`{"note_id": 12, "applied": false, "suggestions": [{"name": "Markdown", "is_existing": true, "tag_id": 2, "color": "#10B981"}, {"name": "优化技巧", "is_existing": false, "tag_id": null, "color": "#3B82F6"}]}`。
    - 同时联动 `UserProfile.auto_tag_on_save`：当用户开启该开关、已配置 AI Key、且笔记无标签并包含实质正文保存时，通过 `apps/ai/signals.py` 后台异步自动应用推荐标签（失败不阻塞保存）。
  - `GET /api/notes/{id}/related/?limit=5`（JWT）：校验笔记归属且未软删除（否则 `404`）；严格限定 `owner=request.user` 且 `is_deleted=False`、排除当前笔记自身。
    - 已配置 AI 且存在向量时走 ChromaDB 语义 + BM25 混合排序（`strategy: "hybrid"`）；未配置 AI 或尚未索引时优雅降级为纯本地中英文 BM25 相似度推荐（`strategy: "bm25_fallback"`，永远返回 `200 OK`）。
    - 返回：`{"note_id": 12, "strategy": "hybrid" | "bm25_fallback", "items": [{"note_id": 8, "title": "相关笔记", "score": 0.82, "snippet": "...", "already_linked": false, "updated_at": "..."}]}`。
- **混合拍照识图路由与 AI 高精度重识（M8 已实现）**：
  - `POST /api/notes/from-image/`（JWT，`multipart/form-data`）：接受 `image`（必填，≤10MB，Pillow 验真，禁 SVG/HTML/脚本）及可选 `title`、`category`（默认 `null` 即「未分类收件箱」，零必填；传他人分类返 `400`）、`prefer_vision`（`true`/`false`，默认 `false`，用户手动勾选「含公式/手写」）。
    - 混合路由：
      - 默认 `prefer_vision=false`：后端优先执行本地免费 `RapidOCR`，计算平均置信度 `confidence` 与数学公式/手写特征；若低置信度（`< 0.72`）、识别文本过短或检测到公式特征且已配置 AI Key，则自动升级调用云端 Vision LLM（`VISION_MODEL` 缺省回落 `effective_llm_model`）输出带 LaTeX 的 Markdown（`upgraded_to_vision: true`）；未配置 AI Key 时保留 RapidOCR 结果并附带升级提示 `warning`。
      - `prefer_vision=true`：已配置 AI Key 时直接调用 Vision LLM；未配置 Key 且本地 RapidOCR 可用时降级走 RapidOCR 并附带 `warning`；两者皆不可用返 `503`。
    - 自动将原图保存为绑定该新建笔记的 `Attachment`（`is_image=True`）并记录 `NoteOCRRecord`，联动 M4 双链与 M7 索引信号，返回 `201 Created`：`{"note": <NoteDetail>, "ocr": {"engine": "rapidocr" | "vision_llm", "confidence": 0.91, "upgraded_to_vision": false, "upgrade_reason": "", "attachment_id": 15, "image_url": "/media/...", "warning": ""}}`。
  - `GET /api/notes/{id}/ocr-info/`（JWT）：校验笔记归属且未软删除（否则 `404`），返回该笔记是否有关联拍照原图及 OCR 信息（无原图时返回 `{"has_source_image": false, "ocr": null}`），供编辑区展示折叠「对照原图」与「AI 高精度重识」入口。
  - `POST /api/notes/{id}/reocr-vision/`（JWT）：校验笔记归属且未软删除（否则 `404`；非法/超 64 位 pk 返 `404`）；无关联原图返 `400`；未配置 AI Key 返 `503`（`code: "ai_not_configured"`）；调用 Vision LLM 重新高精度识别原图，调用 M5 `record_note_version_on_update` 保留原稿版本可回滚并更新正文与 M4 双链，返回 `{"note": <NoteDetail>, "ocr": {...}}`。
- **用户级 AI 密钥与模型配置（扩展迭代 · 已实现）**：
  - 配置解析优先级：当前登录用户加密存储的个人 AI 密钥 > 服务端环境变量全局配置（`LLM_API_KEY`） > 无 AI 降级模式；若用户填写了个人 `api_key`，严禁把用户个人密钥发往服务端全局私有 `LLM_BASE_URL`（仅使用用户填写的 `base_url`，为空则走 OpenAI 默认）。
  - `GET /api/ai/config/`（JWT）：返回当前登录用户个人 AI 配置状态（永不返回明文 API Key）：
    ```json
    {
      "has_user_api_key": true,
      "api_key_masked": "sk-****1234",
      "base_url": "https://api.deepseek.com/v1",
      "llm_model": "deepseek-chat",
      "embedding_model": "",
      "vision_model": "",
      "server_configured": false,
      "effective_configured": true,
      "source": "user",
      "effective_llm_model": "deepseek-chat",
      "effective_embedding_model": "text-embedding-3-small",
      "effective_vision_model": "deepseek-chat"
    }
    ```
  - `PUT /api/ai/config/`（JWT）：更新或清空当前用户个人 AI 配置，支持字段 `api_key`、`clear_api_key`、`base_url`、`llm_model`、`embedding_model`、`vision_model`。不传 `api_key` 或传空串保持既有个人密钥不变；传 `clear_api_key=true` 清空个人密钥；非空 `base_url` 仅允许 `http://` 或 `https://`。返回同 `GET /api/ai/config/` 脱敏结构。
  - `POST /api/ai/config/test/`（JWT）：使用请求传入预览参数或已保存配置测试对话模型连通性（不落库、不在响应与日志中泄露明文 Key），返回 `200 OK`：`{"ok": true, "model": "gpt-4o-mini", "latency_ms": 320, "detail": "连接成功，AI 服务可用"}`。
  - `GET /api/ai/status/`（JWT）：按 `request.user` 动态解析有效 AI 配置（用户个人配置优先于服务端），返回既有字段并附带 `"source": "user" | "server" | "none"` 与 `"has_user_api_key": bool`。
