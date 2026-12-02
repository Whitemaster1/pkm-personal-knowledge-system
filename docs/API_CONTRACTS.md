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

### 2. 笔记、分类、标签与附件（模块 2 · M2/M3 已实现 · M5 规划）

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

- 后续阶段规划（M5）：
  - `GET /api/trash/`、`POST /api/trash/{id}/restore/`、`DELETE /api/trash/{id}/`、`DELETE /api/trash/empty/`（M5）
  - `GET /api/notes/{id}/versions/`、`GET /api/notes/{id}/versions/{vid}/`、`POST /api/notes/{id}/versions/{vid}/restore/`（M5）

### 3. 搜索、双向链接与知识图谱（模块 3 · M4 规划）
- `GET /api/search/?q=`
- `GET /api/notes/{id}/backlinks/`
- `GET /api/graph/`

### 4. 分享、导出与批量导入（模块 4 · M6 规划）
- `POST /api/notes/{id}/share/`、`GET / DELETE /api/shares/`
- `GET / POST /api/share/{token}/`（公开分享访问与密码校验）
- `GET /api/notes/{id}/export/md/`、`GET /api/export/zip/`
- `POST /api/notes/import/`（支持 `.md` / `.zip` / `.pdf`）

### 5. AI 引擎（模块 5 · M7/M8/M9 规划）
- `GET /api/ai/status/`
- `POST /api/ai/ask/`（SSE 流式 RAG 问答，支持多轮上下文与分类/标签范围过滤）
- `GET /api/ai/logs/`、`POST /api/ai/logs/{id}/feedback/`
- `POST /api/notes/{id}/reindex/`
- `POST /api/notes/{id}/suggest-tags/`（已有标签优先）
- `GET /api/notes/{id}/related/`（语义关联推荐，联动双链）
- `POST /api/notes/from-image/`（混合拍照识图：RapidOCR + 公式自动/手动升级 Vision LLM）
- `POST /api/notes/{id}/reocr-vision/`（AI 高精度重识）
