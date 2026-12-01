# 工单 M2：笔记核心、分类树、标签与双端基础工作台

- **阶段**：M2
- **承接模块**：`[模块2] 笔记核心与双端编辑器`（`conversationId`: `cd1ba915-bed5-4112-be75-a23e20e33e51`）
- **前置必读**：[TEAM_CHARTER.md](../../TEAM_CHARTER.md)、[API_CONTRACTS.md](../API_CONTRACTS.md)、[MODULE_STATUS.md](../MODULE_STATUS.md)

---

## 一、工作流程要求（重要）

1. 接单后，**先阅读前置必读文档及现有代码，输出一份简洁清晰的 M2 详细设计方案**（包含模型字段设计、序列化与接口细节、前端组件拆分与涉及文件清单），**等用户确认后再动手写代码**。
2. 详细设计与实现由模块 2 自主把控，须严格遵守本工单的**契约要求与文件边界**。
3. 完成后汇报修改文件与实测结果，提醒用户回到主管对话做跨模块验收与进度看板更新。

---

## 二、业务目标与硬性约束

### 1. 后端能力（Django 5.2 + DRF）
- **树形分类（`Category`）**：
  - 邻接表建树（`owner`、`name`、`parent(self, null=True)`、`order` 等）；
  - 实现 `GET/POST /api/categories/`、`PATCH/DELETE /api/categories/{id}/` 以及 `GET /api/categories/tree/`；
  - `tree` 接口必须**单次查询后在内存中组装树**，禁止递归查库导致 N+1；需防止将分类的 `parent` 设为自身或自己的子孙节点。
- **标签（`Tag`）**：
  - 实现 `GET/POST /api/tags/`、`PATCH/DELETE /api/tags/{id}/`（含颜色字段）；
  - **同用户下标签名唯一**，不同用户允许同名标签。
- **笔记（`Note`）**：
  - 实现 `GET/POST /api/notes/`、`GET/PATCH/DELETE /api/notes/{id}/`、`POST /api/notes/{id}/favorite/`；
  - 支持按 `category`、`tag`、`is_favorite` 筛选与排序；
  - `DELETE /api/notes/{id}/` 为**软删除**（置 `is_deleted=True` 与 `deleted_at`），常规列表与详情查询默认过滤已软删除笔记；
  - 为后续 M3~M8 预留模型字段：`is_favorite`、`is_deleted`、`deleted_at`、`index_status`（枚举：`pending` / `processing` / `completed` / `failed`）、`index_error`、`content_hash`；
  - 预留或支持 `updated_at` 并发版本校验（避免 PC/手机跨端无声覆盖）。
- **多用户严格隔离**：
  - 所有 ViewSet 必须继承 `apps.common.views.OwnerScopedViewSet`；
  - 用户 A 访问、修改、删除用户 B 的分类/标签/笔记均返回 `404`；
  - 校验关联外键归属，**严禁用户 A 将笔记绑定到用户 B 的 `category`、`parent` 或 `tags`**。
- **对接 M1 新手引导钩子**：
  - 创建 `backend/apps/notes/services/onboarding.py`，导出 `create_onboarding_notes(user)`；
  - 为新注册用户生成 2~3 篇带示例分类、标签、LaTeX 公式与 `[[双链]]` 语法的《上手指南》笔记（`apps/accounts/services.py` 已接入该钩子，**无需修改 `apps/accounts/`**）。

### 2. 前端能力（Vue 3 + TypeScript + Element Plus）
- **PC + 手机双端基础工作台**：
  - PC 端采用「左侧分类树/标签导航 + 中间笔记列表 + 右侧编辑区」三栏布局；
  - 手机端（`< 768px`）自适应切换为单栏视图 + 底部导航/抽屉切换；
  - 支持分类树管理、标签管理、笔记新建/编辑/保存/软删除/收藏；
  - **注意**：`md-editor-v3` 富 Markdown/KaTeX 编辑器与附件上传属于 **M3**，本阶段使用轻量文本/基础编辑框即可，**不要擅自修改 `frontend/package.json` 引入新依赖**；
  - 若界面展示 `index_status`，须按契约显示 **`后台处理中` / `处理完成` / `处理失败`**，且当 `/api/health/` 返回 `ai_configured == false` 时隐藏该标识。

---

## 三、文件边界与禁止越权

- **允许新建与修改**：
  - 后端：`backend/apps/notes/`（模型、迁移、序列化器、视图、路由、`services/`、`admin.py`）、`backend/tests/test_notes.py`
  - 前端：`frontend/src/api/`（新增分类/标签/笔记接口）、`frontend/src/stores/`（新增笔记状态）、`frontend/src/layouts/`、`frontend/src/components/`、`frontend/src/views/`（工作台相关视图）、`frontend/src/router/index.ts`（仅挂载工作台路由）
- **禁止修改**：
  - `backend/config/`、`backend/apps/accounts/`、`backend/apps/common/`、`frontend/package.json`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`
  - 若发现必须调整跨模块契约或全局路由，请暂停并告知用户回到主管对话拍板。

---

## 四、验收标准

提交或汇报前必须全部实测通过：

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

其中 `backend/tests/test_notes.py` 必须覆盖：
1. 分类树创建、防自环/成环校验、`tree` 接口结构正确；
2. 同用户标签唯一性与跨用户同名允许；
3. 笔记 CRUD、筛选、收藏、软删除（列表不可见）；
4. **跨用户越权隔离**（用户 A 无法读/改/删用户 B 资源，也无法跨用户绑定外键）；
5. **注册联动验证**：调用 `POST /api/auth/register/` 后自动生成《上手指南》示例笔记。
