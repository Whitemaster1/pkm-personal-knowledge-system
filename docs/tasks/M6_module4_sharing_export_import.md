# 工单 M6：公开分享、导出与批量导入

- **阶段**：M6
- **承接模块**：`[模块4] 分享、导出与批量导入`（`conversationId`: `af23ec34-5791-49ca-8fbe-db4018ea93a3`）
- **前置必读**：[TEAM_CHARTER.md](../../TEAM_CHARTER.md)、[API_CONTRACTS.md](../API_CONTRACTS.md)、[MODULE_STATUS.md](../MODULE_STATUS.md)、[HANDOFF_LEAD.md](../HANDOFF_LEAD.md)

---

## 一、工作流程要求

1. 接单后，**先阅读前置必读文档与既有 `apps/sharing/`、`apps/notes/`、`frontend/` 相关代码，输出简洁清晰的 M6 详细设计方案**（包含 `NoteShare` 模型、密码与 XSS 安全清洗策略、导出打包与防穿越逻辑、`.md`/`.zip`/`.pdf` 批量导入及前端页面交互清单），**等用户确认后再动手写代码**。
2. 严格遵守本工单的**契约要求、审美基调与文件边界**。
3. 完成后汇报修改文件与实测结果，提醒用户回到主管对话做跨模块验收与进度看板更新。

---

## 二、业务目标与硬性约束

### 1. 后端能力（Django 5.2 + DRF）
- **`NoteShare` 模型（`backend/apps/sharing/models.py` + 迁移）**：
  - 字段：`owner`（`ForeignKey(User, on_delete=CASCADE)`）、`note`（`ForeignKey("notes.Note", on_delete=CASCADE, related_name="shares")`）、`token`（`CharField(max_length=64, unique=True)`，使用 `secrets.token_urlsafe(24)` 生成）、`password_hash`（`CharField(max_length=128, blank=True, default="")`，使用 Django `make_password` / `check_password` 哈希校验，严禁明文存库）、`expires_at`（`DateTimeField(null=True, blank=True)`）、`is_active`（`BooleanField(default=True)`）、`view_count`（`PositiveIntegerField(default=0)`）、`created_at`、`updated_at`。
  - 索引与约束：建议单篇笔记对应单一活跃/可复用分享配置或按 `owner, note` 建立索引；所有管理查询严格限定 `owner=request.user`。
- **公开分享管理与访问（`backend/apps/sharing/services/share.py` + 视图）**：
  - `POST /api/notes/{id}/share/`：校验笔记归属当前用户且 `is_deleted=False`（否则 `404`），创建或更新分享配置；
  - `GET /api/shares/`、`PATCH / DELETE /api/shares/{id}/`：继承 `OwnerScopedViewSet`，不分页按 `-created_at, -id` 倒序（过滤已软删除笔记），`PATCH`/`DELETE` 仅允许操作本人分享且拦截非正整数/超 64 位整数 pk 统一返 `404`；
  - `GET / POST /api/share/{token}/`（匿名 `AllowAny`）：
    - `token` 不存在、`is_active=False` 或关联笔记 `is_deleted=True` 统一返回 `404`；
    - 超过 `expires_at` 返回 `410 Gone`；
    - 设密码时 `GET` 不泄露正文，返回 `requires_password: true`；`POST` 校验密码，错误返 `403 Forbidden`；
    - 通过后使用 `F("view_count") + 1` 原子递增浏览数，并用 `markdown` + `bleach.clean` 白名单过滤渲染 `rendered_html`（严禁 `<script>`、`<iframe>`、`on*` 事件与 `javascript:` / `data:` 危险协议），且响应中不得暴露作者邮箱。
- **笔记导出（`backend/apps/sharing/services/export.py`）**：
  - `GET /api/notes/{id}/export/md/`：校验归属与未软删除（否则 `404`），生成带 YAML Frontmatter 的 UTF-8 `.md` 文件及安全 `Content-Disposition` 响应头；
  - `GET /api/export/zip/`：支持可选 `?category=` 与 `?include_children=`（复用/兼容既有分类树逻辑与超长整数拦截），按分类目录结构打包全部未软删除笔记，自动清洗路径段防穿越并对重名文件追加序号。
- **批量导入（`backend/apps/sharing/services/importer.py`）**：
  - `POST /api/notes/import/`（`multipart/form-data`，支持 `files` 多文件与 `file` 单文件，单文件 ≤ 10MB，可选 `category` 须校验归属当前用户否则返 `400`）：
    - `.md`：解析可选 YAML Frontmatter（`title`/`tags`），按同用户 `iexact` 复用或创建标签；
    - `.zip`：限制最大条目数（≤ 200）与最大总解压体积（≤ 30MB）防 Zip Bomb，拦截绝对路径与 `..` 穿越，忽略 `__MACOSX`/隐藏文件，按子目录映射分类树（≤ 10 层）；
    - `.pdf`：使用主管已预装的 `pypdf` 逐页提取文本转 Markdown（纯扫描件无可选文本时计入 `skipped` 与 `errors` 明细）；
    - 每篇成功导入后调用 M4 `sync_note_links` 与 `resolve_dangling_links` 自动接通双链与图谱，并正确调用 `apply_note_content_hash`。

### 2. 前端能力（Vue 3 + TypeScript + Element Plus）
- **保持极简圆弧与独立滚轮基调**：延续工作台柔和圆角、全站弹簧回弹按钮、独立区块 `overscroll-behavior: contain`、PC + 手机双端响应式，**禁止修改 `frontend/package.json` 引入新依赖**。
- **编辑区分享与导出入口（`NoteEditorPanel.vue` + `ShareNoteDialog.vue`）**：
  - 集成「分享」「导出 Markdown」「打印 / 另存为 PDF」操作入口；
  - `ShareNoteDialog.vue` 支持生成与一键复制公开链接、开关启停、密码保护设置/清除及过期时间设置。
- **公开分享阅读页（`SharePublicView.vue` + 匿名路由 `/share/:token`）**：
  - 极简居中纸张排版、访问密码门禁、过期（410）/失效（404）友好态；
  - 对后端已由 `bleach` 清洗的 `rendered_html` 进行安全展示（仅可信白名单渲染，或结合前端二次兜底净化）。
- **专用打印 PDF 页（`PrintNoteView.vue` + 受保护路由 `/notes/:id/print`）**：
  - 专用 `@media print` 样式，隐藏非正文控件、适配公式/代码/表格分页换行，提供一键「打印 / 另存为 PDF」按钮。
- **分享与导入导出中心（`SharesView.vue` + 受保护路由 `/shares` + `SidebarNav.vue` 入口）**：
  - 复用 `WorkbenchPageShell.vue`，管理个人分享链接、提供全量 `.zip` 导出按钮与 `.md` / `.zip` / `.pdf` 拖拽/多选批量导入及结果明细反馈。

---

## 三、文件边界与禁止越权

- **允许新建与修改**：
  - 后端：`backend/apps/sharing/`（`models.py`、迁移、`serializers.py`、`views.py`、`urls.py`、`admin.py`、`services/{share,export,importer}.py`）、`backend/tests/test_sharing_export_import.py`
  - 前端：`frontend/src/api/{shares,exportImport}.ts`、`frontend/src/router/index.ts`、`frontend/src/views/{SharesView,SharePublicView,PrintNoteView}.vue`、`frontend/src/components/workbench/{SidebarNav,NoteEditorPanel,ShareNoteDialog}.vue`、`frontend/src/styles/`（如需微调）
- **禁止修改**：
  - `backend/config/`、`backend/requirements/`、`backend/apps/accounts/`、`backend/apps/common/`、`backend/apps/notes/`、`backend/apps/attachments/`、`frontend/package.json`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`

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

其中 `backend/tests/test_sharing_export_import.py` 必须覆盖：
1. 公开分享创建/更新/关闭、密码哈希存库与校验（错返 `403`）、过期返回 `410`、软删除/关闭/不存在返回 `404`、XSS 脚本标签过滤、匿名不泄露邮箱与 `view_count` 递增；
2. 跨用户越权隔离（他人笔记创建分享/导出 MD 或管理他人分享均返回 `404`，导入绑定他人分类返回 `400`）；
3. 单篇 `.md` Frontmatter 导出与全量分类树 `.zip` 导出（重名处理与防穿越）；
4. `.md` / `.zip` / `.pdf` 批量导入（含 Zip Bomb 拦截、路径穿越拦截、扫描 PDF 跳过提示、导入后联动 M4 双链与图谱）及 OpenAPI Schema 零警告验证。
