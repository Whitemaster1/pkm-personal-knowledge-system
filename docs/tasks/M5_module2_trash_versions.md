# 工单 M5：收藏视图完善、回收站与版本历史

- **阶段**：M5
- **承接模块**：`[模块2] 笔记核心与双端编辑器`（`conversationId`: `cd1ba915-bed5-4112-be75-a23e20e33e51`）
- **前置必读**：[TEAM_CHARTER.md](../../TEAM_CHARTER.md)、[API_CONTRACTS.md](../API_CONTRACTS.md)、[MODULE_STATUS.md](../MODULE_STATUS.md)、[HANDOFF_LEAD.md](../HANDOFF_LEAD.md)

---

## 一、工作流程要求

1. 接单后，**先阅读前置必读文档与既有 `apps/notes/`、`frontend/` 相关代码，输出简洁清晰的 M5 详细设计方案**（包含 `NoteVersion` 模型、自动快照/淘汰/可逆回滚逻辑、`TrashViewSet` 与 `purge_trash` 命令、前端组件拆分与涉及文件清单），**等用户确认后再动手写代码**。
2. 严格遵守本工单的**契约要求、审美基调与文件边界**。
3. 完成后汇报修改文件与实测结果，提醒用户回到主管对话做跨模块验收与进度看板更新。

---

## 二、业务目标与硬性约束

### 1. 后端能力（Django 5.2 + DRF）
- **`NoteVersion` 模型（`backend/apps/notes/models.py` + 迁移）**：
  - 字段：`note`（`ForeignKey(Note, on_delete=CASCADE, related_name="versions")`）、`version_number`（`PositiveIntegerField`，单篇笔记内从 `1` 自增）、`title`（`CharField(200)`）、`content`（`TextField`）、`content_hash`（`CharField(64)`）、`change_summary`（`CharField(120, blank=True)`，如「内容更新」「从版本 v3 恢复」「回滚前自动备份」）、`created_at`（`DateTimeField(auto_now_add=True)`）。
  - 约束与索引：`UniqueConstraint(fields=["note", "version_number"], name="uniq_noteversion_note_ver")`；索引 `(note, -version_number)`。
- **版本快照、Diff 与可逆回滚（`backend/apps/notes/services/versions.py`）**：
  - 笔记更新时**仅当 `title` 或 `content` 实际变更**（`content_hash` 变化）才新增版本快照，纯修改分类、标签或收藏状态不产生冗余版本；
  - 支持单篇版本保留上限（`NOTE_MAX_VERSIONS = 50`），超限时在事务内淘汰最旧版本；
  - `GET /api/notes/{id}/versions/`：不分页按 `-version_number` 倒序返回轻量元信息；
  - `GET /api/notes/{id}/versions/{vid}/`：返回完整历史快照及基于 Python 标准库 `difflib.SequenceMatcher` 生成的行级对比（`old` 为历史版本、`new` 为当前最新正文），严格对齐 `API_CONTRACTS.md` 返回结构；
  - `POST /api/notes/{id}/versions/{vid}/restore/`：在事务行锁内，若当前笔记内容与最新快照不一致则先保存「回滚前自动备份」快照，再写回目标版本 `title` 与 `content` 并生成「从版本 v{N} 恢复」快照，同时联动 M4 的 `unbind_mismatched_target_links`、`sync_note_links` 与 `resolve_dangling_links` 同步双链与 `content_hash`，返回完整 `NoteDetailSerializer`。
- **回收站接口与定期清理（`backend/apps/notes/services/trash.py` & `management/commands/purge_trash.py`）**：
  - `GET /api/trash/`：分页列表（`StandardPagination`），按 `-deleted_at, -id` 倒序，计算剩余保留天数 `days_remaining`（默认 `TRASH_RETENTION_DAYS = 30`，最小为 `0`）；
  - `POST /api/trash/{id}/restore/`：恢复软删除笔记（`is_deleted=False, deleted_at=None`），若原所属分类已不存在则保留 `category=None`，自动触发 M4 `sync_note_links` 与 `resolve_dangling_links` 重新接回知识图谱与反链；
  - `DELETE /api/trash/{id}/`：彻底物理删除单篇已软删除笔记（级联清理 `NoteVersion` 与出链 `NoteLink`，关联 `Attachment.note` 遵循既有 `SET_NULL` 保留）；
  - `DELETE /api/trash/empty/`：清空当前用户全部已软删除笔记，返回 `{"deleted_count": N}`；
  - **管理命令 `purge_trash`**：支持 `--days`（默认 `30`）与 `--dry-run`，安全清理超过保留期的软删除笔记并输出统计摘要。
- **严格隔离边界**：
  - 回收站接口仅限 `owner=request.user` 且 `is_deleted=True`（访问他人或未删除笔记统一返 `404`）；
  - 版本接口仅限 `owner=request.user` 且 `is_deleted=False`（访问他人或已软删除笔记统一返 `404`）。

### 2. 前端能力（Vue 3 + TypeScript + Element Plus）
- **保持极简圆弧与独立滚轮基调**：延续工作台柔和圆角、全站弹簧回弹按钮、独立区块 `overscroll-behavior: contain`、PC + 手机双端响应式，**禁止修改 `frontend/package.json` 引入重型 Diff 库**。
- **收藏视图完善**：强化「我的收藏」筛选状态下的标星反馈、空态引导与取消收藏后列表即时同步。
- **回收站视图（`TrashView.vue` + `/trash` 受保护路由 + `SidebarNav.vue` 入口）**：
  - 复用 `WorkbenchPageShell.vue`，展示已删笔记标题、摘要、删除时间与剩余保留天数；
  - 提供「恢复」、「彻底删除（二次确认）」与「清空回收站（二次确认）」。
- **版本历史抽屉（`VersionHistoryDrawer.vue` + `NoteEditorPanel.vue` 顶部「历史」按钮）**：
  - 展示版本时间线（版本号、时间、变更摘要）；
  - 支持「纯预览」与「行级 Diff 对比（绿增红删高亮）」切换（安全渲染文本，禁止裸 `v-html`）；
  - 支持「回滚到此版本（二次确认）」，回滚成功后同步更新编辑器状态、分类/标签显示与本地草稿缓存。

---

## 三、文件边界与禁止越权

- **允许新建与修改**：
  - 后端：`backend/apps/notes/`（`models.py`、迁移、`serializers.py`、`views.py`、`urls.py`、`admin.py`、`services/trash.py`、`services/versions.py`、`management/commands/purge_trash.py`）、`backend/tests/test_trash_and_versions.py`
  - 前端：`frontend/src/api/{trash,versions,notes}.ts`、`frontend/src/stores/notes.ts`、`frontend/src/router/index.ts`、`frontend/src/views/TrashView.vue`、`frontend/src/components/workbench/{SidebarNav,NoteEditorPanel,VersionHistoryDrawer}.vue`、`frontend/src/styles/`（如需微调）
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

其中 `backend/tests/test_trash_and_versions.py` 必须覆盖：
1. 软删除进入回收站、恢复联动 M4 双链与图谱、彻底删除与一键清空；
2. `purge_trash --days=30 --dry-run` 与实际清理边界校验；
3. 内容未变（仅改收藏/标签/分类）不创建冗余版本、超 50 条自动淘汰旧版本、`difflib` 行级对比正确、可逆回滚与双链同步；
4. **跨用户越权与状态隔离**（用户 A 无法访问/恢复/清空用户 B 回收站或版本，且对未删笔记调回收站、对已删笔记调版本接口均返回 `404`）。
