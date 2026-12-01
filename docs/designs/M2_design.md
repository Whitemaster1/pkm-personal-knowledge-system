# 模块 2（M2 阶段）详细设计方案：笔记核心、分类树、标签与双端基础工作台

- **所属阶段**：M2（只读设计与方案评审阶段，**用户确认前零工作区改动**）
- **主责模块**：`[模块2] 笔记核心与双端编辑器`（`conversationId`: `cd1ba915-bed5-4112-be75-a23e20e33e51`）
- **依据文档**：
  - `d:\antigravity space\pkm\TEAM_CHARTER.md`
  - `d:\antigravity space\pkm\docs\API_CONTRACTS.md`
  - `d:\antigravity space\pkm\docs\MODULE_STATUS.md`
  - `d:\antigravity space\pkm\docs\tasks\M2_module2_notes.md`
- **基线代码核实**：已完成对 `backend/config/`、`backend/apps/{common,accounts,notes}/`、`backend/tests/test_auth.py` 及 `frontend/src/` 的只读核查（`git status --short` 干净，M0/M1 基线通过）。

---

## 1. 团队定位与边界声明

### 1.1 在 6 模块建制下的职责范围

在 `TEAM_CHARTER.md` 定义的「主管总控 + 6 模块」研发建制下，**模块 2（笔记核心与双端编辑器）** 负责全系统的知识资产底座与双端编辑体验（涵盖 M2 基础工作台、M3 `md-editor-v3` 与附件、M5 回收站与版本历史）。

本轮 **M2 里程碑** 的核心交付职责为：
1. **后端知识资产模型与核心 API**：实现 `Category`（邻接表树形分类）、`Tag`（用户级唯一标签）与 `Note`（核心笔记，含软删除、收藏、M3~M8 预留字段及 `updated_at` 并发版本校验）的模型、迁移、序列化器、筛选排序与 RESTful 端点，并注册基础 Django Admin（SimpleUI 兼容）。
2. **严格多用户数据隔离与防越权**：所有视图集继承 `apps.common.views.OwnerScopedViewSet`，叠加 `Note` 软删除过滤与外键（`parent`/`category`/`tags`）归属校验。
3. **M1 注册引导落地**：实现 `apps.notes.services.onboarding.create_onboarding_notes(user)`，为新注册用户自动生成包含示例分类树、标签、LaTeX 公式与 `[[双链]]` 语法的 3 篇《上手指南》笔记。
4. **PC + 手机双端基础工作台**：将既有 `HomeView.vue`（`/`）演进为响应式双端笔记工作台（PC 三栏布局、手机 `< 768px` 单栏 + 底部导航/视图切换），在不引入 M3 依赖的前提下提供完整的分类树、标签、笔记 CRUD、收藏、软删除、并发冲突提示与按 `/api/health/` `ai_configured` 控制的索引状态展示。

### 1.2 与其他模块的接口耦合点

| 协作模块 | 耦合方向 | 具体耦合契约与 M2 支撑方式 |
|---|---|---|
| **模块 1（认证与隔离）** | M2 消费 M1/common 基类；M1 触发 M2 钩子 | 1. 视图集继承 `apps.common.views.OwnerScopedViewSet`，列表分页复用 `apps.common.pagination.StandardPagination`。<br>2. `apps/accounts/services.py:seed_onboarding_notes(user)` 在 `RegisterSerializer.create` 的 `transaction.atomic()` 内同步调用 `apps.notes.services.onboarding.create_onboarding_notes(user)`（仅接收 1 个参数 `user`）。<br>3. 前端工作台保留 `/profile` 入口与登出操作，兼容 `authStore` 鉴权守卫。 |
| **模块 3（搜索与图谱 · M4）** | M4 消费 M2 模型与预置文本 | 1. M4 全文检索与图谱直接查询 `Note`（过滤 `is_deleted=False`）、`Category`、`Tag`。<br>2. M2 新手引导笔记正文预置标准 `[[笔记标题]]` 双向链接语法，作为 M4 解析与图谱渲染的初始样本数据。<br>3. `backend/apps/notes/services/` 采用目录包结构（`__init__.py` + `onboarding.py`），便于 M4 后续无冲突新增 `search.py`、`links.py`、`graph.py`。 |
| **模块 4（分享与导入导出 · M6）** | M6 消费 M2 模型 | M6 公开分享、MD/ZIP 导出与批量导入依赖 `Note`（`title`, `content`, `is_deleted`）、`Category` 树路径与 `Tag`（同用户唯一约束）。 |
| **模块 5（AI 引擎 · M7~M9）** | M7~M9 读写 M2 预留字段 | 1. 直接依赖 `Note.index_status`（`pending`/`processing`/`completed`/`failed`）、`Note.index_error`、`Note.content_hash`（SHA-256 hex）判断正文变更与追踪向量化状态。<br>2. 自动打标（M8）依赖 `Tag` 的 `(owner, name)` 唯一约束实现“已有标签优先”与去重创建。<br>3. RAG 检索隔离依赖 `Note.owner`、`category`、`tags` 及 `is_deleted=False` 过滤。 |
| **模块 6（后台与部署 · M9）** | M9 美化 M2 Admin 与共享健康检查 | 1. M2 在 `backend/apps/notes/admin.py` 注册 `Category`、`Tag`、`Note` 基础后台视图供 M9 SimpleUI 统一样式定制。<br>2. 前端通过 `useAppStore().loadHealth()` 读取 `/api/health/`（`apps/common/views.py`）中的 `ai_configured` 控制 `index_status` 徽标显隐。 |

### 1.3 文件与依赖边界禁止清单（严格遵守）

- **严禁修改的文件与目录**：
  - `backend/config/`（含 `settings/` 与 `urls.py` —— 已预挂载 `path("api/", include("apps.notes.urls"))`，无需改动）
  - `backend/apps/accounts/`（注册钩子与 `/api/auth/me/` 均已就绪，不得修改）
  - `backend/apps/common/`（`OwnerScopedViewSet`、`StandardPagination`、`HealthCheckView` 均只读复用，不得修改）
  - `backend/requirements/` 与 `frontend/package.json`（不得新增或升级任何依赖）
  - `docs/API_CONTRACTS.md` 与 `docs/MODULE_STATUS.md`（由主管总控统一维护）
- **严禁引入的 M3/未安装依赖**：
  - 严禁安装或引用 `md-editor-v3`、`katex`、Tailwind CSS 或任何未在现有 `package.json` 中的前端库；M2 样式严格使用 Element Plus + 原生 scoped CSS。
- **跨模块契约缺口处理原则**：
  - 本方案设计中推敲发现的跨模块契约未明确项（如 `409 Conflict`、`favorite` 参数协议、分类删除语义、非分页接口清单、`ai_configured` 位置等），**全部单列于第 7 章**提请主管总控拍板，M2 落地严格保持与现有受保护文件零冲突。

---

## 2. 后端数据模型与迁移设计（`backend/apps/notes/models.py` & `0001_initial.py`）

> **跨数据库兼容性基线**：`backend/config/settings/dev.py` 使用 SQLite，而 `prod.py` 支持通过 `DATABASE_URL` 切换至 MySQL（`pymysql`，`utf8mb4`）。模型字段长度、索引键前缀与约束均须同时兼容 SQLite 与 MySQL 8.0/5.7+（例如不使用 MySQL 不支持的 `UniqueConstraint(condition=...)` 部分唯一索引，indexed `CharField` 长度控制在 `<= 200`）。

### 2.1 模型 1：`Category`（树形分类，邻接表）

#### 字段清单

| 字段名 | 字段类型与参数 | null / blank | 默认值 | 索引 / 约束 | 说明 |
|---|---|---|---|---|---|
| `id` | `BigAutoField`（全局 `DEFAULT_AUTO_FIELD`） | False / False | 自增 | PK | 主键 |
| `owner` | `ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="note_categories")` | False / False | — | `db_index=True` | 所属用户；用户注销级联清理 |
| `name` | `CharField(max_length=64)` | False / False | — | 复合约束/索引 | 分类名称（校验时 `strip()` 且禁为空串） |
| `parent` | `ForeignKey("self", on_delete=models.SET_NULL, null=True, blank=True, related_name="children")` | True / True | `None` | `db_index=True` | 父分类；`None` 表示根分类 |
| `order` | `IntegerField(default=0)` | False / False | `0` | 复合索引 | 同级展示排序权重，升序排列 |
| `created_at` | `DateTimeField(auto_now_add=True)` | False / False | 创建时间 | — | Aware UTC/Asia-Shanghai 时间 |
| `updated_at` | `DateTimeField(auto_now=True)` | False / False | 更新时间 | — | 最后更新时间 |

- **Meta 配置**：
  - `db_table = "notes_category"`
  - `verbose_name = "笔记分类"` / `verbose_name_plural = "笔记分类"`
  - `ordering = ["order", "id"]`
  - `indexes`:
    - `models.Index(fields=["owner", "parent", "order"], name="idx_cat_owner_parent_ord")`
  - `constraints`:
    - `models.UniqueConstraint(fields=["owner", "parent", "name"], name="uniq_cat_owner_parent_name")`

#### 深度推敲 1：同级同名约束与 SQL `NULL` 边界
- **业务规则**：同一用户在**同一父分类下**不允许创建同名分类（避免目录树混淆及 M6 ZIP 导出路径冲突）；同一用户在不同父分类下允许同名（如 `工作/周报` 与 `学习/周报`）；不同用户间允许任意同名。
- **SQL 边界与双保险方案**：在 SQL 标准（含 SQLite 与 MySQL）中，`UNIQUE(owner_id, parent_id, name)` 对 `parent_id = NULL` 的行**不会触发唯一冲突**（因为 `NULL != NULL`），且 MySQL 不支持 `UniqueConstraint(..., condition=Q(parent__isnull=True))`。
  - 因此除数据库层 `uniq_cat_owner_parent_name` 约束非根同级外，必须在 **`Category.clean()`** 与 **`CategorySerializer.validate()`** 中统一将 `name = name.strip()` 规范化（空串直接拦截），并显式查询：
    ```python
    qs = Category.objects.filter(owner=owner, parent=parent, name=cleaned_name)
    if instance_pk is not None:
        qs = qs.exclude(pk=instance_pk)
    if qs.exists():
        raise ValidationError({"name": "同级目录下已存在同名分类"})
    ```
  - 此设计彻底堵死根分类（`parent=None`）同级重名漏洞，同时在 SQLite 与 MySQL 下行为 100% 一致。

#### 深度推敲 2：最大层级限制与防环校验策略（Model `clean()` + Serializer 双重防线）
- **核心不变量**：分类树在任意时刻必须保持为合法有向无环森林（DAG/Tree），严禁出现：
  1. **自环**：`category.parent_id == category.id`；
  2. **跨用户引用**：`category.parent.owner_id != category.owner_id`；
  3. **多级成环**：设当前树为 `A -> B -> C`，将 `A.parent` 设为 `B`（2 层环）或 `C`（3 层间接环）或更深子孙；
  4. **超深嵌套**：定义常量 `MAX_CATEGORY_DEPTH = 10`（根节点深度为 1），防止异常数据导致前端递归树栈溢出或移动端显示崩溃。
- **防环算法与双重防线**：
  - 抽取公共校验辅助函数 `validate_category_parent(owner_id, category_id, new_parent)`，同时被 `Category.clean()`（兜底 Admin/脚本写入）与 `CategorySerializer.validate()`（API 校验）调用：
    1. 若 `new_parent is None`，直接通过；
    2. 校验 `new_parent.owner_id == owner_id`；
    3. 若 `category_id is not None and new_parent.id == category_id`，抛出“不能将分类的父级设置为自身”；
    4. **单次查询内存防环与深度计算**：一次性读取当前用户全部分类的 `{id: parent_id}` 映射字典 `parent_map = dict(Category.objects.filter(owner_id=owner_id).values_list("id", "parent_id"))`；
    5. 从 `curr_id = new_parent.id` 沿 `parent_map` 向上追踪祖先链，维护 `visited = set()` 和祖先深度计数 `ancestor_depth = 0`：
       - 若 `curr_id == category_id`，抛出“不能将分类移动至其自身或子孙分类下”；
       - 若 `curr_id in visited`（防御历史脏环死循环），立即跳出并报结构异常；
       - `visited.add(curr_id)`，`ancestor_depth += 1`，继续 `curr_id = parent_map.get(curr_id)`；
    6. 计算待移动子树的最大向下深度 `subtree_height`（新建节点为 `1`；更新已有节点时用同份 `parent_map` 反建邻接表 BFS 求自身子树高度），若 `ancestor_depth + subtree_height > MAX_CATEGORY_DEPTH`（10），拒绝更新。
- **更新并发防 TOCTOU 竞态**：
  - 假设并发请求 1 将 `A.parent = B`，并发请求 2 同时将 `B.parent = A`，若无锁交错执行可能双双通过防环校验并写入环。
  - 在 `CategorySerializer.update()` / `CategoryViewSet.perform_update()` 中，当 `parent` 发生变更时，包裹 `with transaction.atomic():`，执行 `list(Category.objects.select_for_update().filter(owner=user).values_list("id", "parent_id"))` 锁定该用户全部分类行（MySQL InnoDB 行锁 / SQLite 写锁）后再做防环校验与更新，彻底消除并发成环竞态。

#### 深度推敲 3：分类删除策略与权衡
- **关联笔记（`Note.category`）**：采用 **`on_delete=models.SET_NULL`**（`null=True, blank=True`）。**绝对禁止使用 `CASCADE`**，防止用户误删分类导致大量笔记知识资产被静默物理清除。删除分类后，关联笔记保留且 `category` 自动置 `None`（归入“未分类”视图）。
- **关联子分类（`Category.parent`）**：
  - **模型层**：`parent` 外键使用 `on_delete=models.SET_NULL`（而非 `PROTECT` 或 `CASCADE`）。理由：既不会因 `CASCADE` 连带毁灭深层目录结构，也不会在 Django Admin 后台误触发 `ProtectedError` 500 崩溃。
  - **API 业务层（`CategoryViewSet.destroy`）权衡拍板**：
    - 默认策略（安全阻断）：删除前检查 `instance.children.exists()`。若存在子分类，**默认拒绝删除并返回 `400 Bad Request`**（`{"detail": "该分类下存在子分类，请先删除或移出子分类"}`），避免前端树目录因误触父节点删除而意外坍塌扁平化。
    - 扩展策略（预留参数 `?strategy=promote`）：若请求显式携带 `?strategy=promote`，则在 `transaction.atomic()` 内将直接子分类的 `parent` 批量提升为 `instance.parent` 后再删除 `instance`（支持未来前端提供“删除并上移子分类”交互选项）。
    - 无子分类（仅有笔记或为空）：直接删除，`204 No Content`，旗下笔记通过 `SET_NULL` 自动转为未分类。

---

### 2.2 模型 2：`Tag`（用户标签）

#### 字段清单

| 字段名 | 字段类型与参数 | null / blank | 默认值 | 索引 / 约束 | 说明 |
|---|---|---|---|---|---|
| `id` | `BigAutoField` | False / False | 自增 | PK | 主键 |
| `owner` | `ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="note_tags")` | False / False | — | `db_index=True` | 所属用户 |
| `name` | `CharField(max_length=50)` | False / False | — | `(owner, name)` 唯一约束 | 标签名称（`strip()` 后非空） |
| `color` | `CharField(max_length=7, default="#3B82F6", validators=[HEX_COLOR_VALIDATOR])` | False / False | `"#3B82F6"` | — | `#RRGGBB` 十六进制颜色值 |
| `created_at` | `DateTimeField(auto_now_add=True)` | False / False | 创建时间 | — | 创建时间 |
| `updated_at` | `DateTimeField(auto_now=True)` | False / False | 更新时间 | — | 更新时间 |

- **Meta 配置**：
  - `db_table = "notes_tag"`
  - `verbose_name = "笔记标签"` / `verbose_name_plural = "笔记标签"`
  - `ordering = ["name", "id"]`
  - `indexes`:
    - `models.Index(fields=["owner", "name"], name="idx_tag_owner_name")`
  - `constraints`:
    - `models.UniqueConstraint(fields=["owner", "name"], name="uniq_tag_owner_name")`

#### 深度推敲：唯一性、规范化、颜色校检与删除
1. **同用户唯一与跨用户同名**：
   - 数据库约束 `UniqueConstraint(fields=["owner", "name"], name="uniq_tag_owner_name")` 严格保证同用户下标签名不重复，同时允许用户 A 与用户 B 各自创建名为 `"Python"` 的标签。
   - **规范化防绕过**：在 `TagSerializer.validate_name()` 与 `Tag.clean()` 中先执行 `cleaned = value.strip()`，若为空串返回 `400`（`"标签名称不能为空"`），防止 `"Python"` 与 `" Python "` 绕过唯一约束；同时显式使用 `Tag.objects.filter(owner=user, name__iexact=cleaned).exclude(pk=self.pk).exists()`（或精确匹配？**推敲**：MySQL 默认 `utf8mb4_unicode_ci` 不区分大小写，而 SQLite 默认区分大小写！为消除开发 SQLite 与生产 MySQL 行为不一致的隐患，在应用层校验使用 `name__iexact` 拦截仅大小写不同的同用户重名，例如已存在 `"Python"` 时禁止同用户再建 `"python"`，从而保证 dev/prod 行为完全一致）。
   - 同时捕获并发创建可能触发的 `IntegrityError`，转换为友好的 `400 ValidationError({"name": "该标签已存在"})`（避免 500 错误）。
2. **颜色规范与预设色板**：
   - 正则校验器：`RegexValidator(regex=r"^#[0-9A-Fa-f]{6}$", message="标签颜色必须为 #RRGGBB 格式（如 #3B82F6）")`。
   - 若前端未传 `color` 或传空串，自动填充默认色 `"#3B82F6"`；校验通过后统一转为大写 `#RRGGBB` 存储。
   - 前端建议预设色板（8 色，兼顾浅色背景可读性）：`#3B82F6`（蓝）、`#10B981`（绿）、`#8B5CF6`（紫）、`#F59E0B`（琥珀）、`#EF4444`（红）、`#EC4899`（粉）、`#06B6D4`（青）、`#6B7280`（灰）。
3. **删除行为**：
   - `DELETE /api/tags/{id}/` 直接物理删除该 `Tag` 记录，Django 自动解除 `notes_note_tags` 中间表外键关联，**绝不删除关联笔记**，返回 `204 No Content`。

---

### 2.3 模型 3：`Note`（核心笔记）

#### 状态枚举
```python
class IndexStatus(models.TextChoices):
    PENDING = "pending", "后台处理中"
    PROCESSING = "processing", "处理中"
    COMPLETED = "completed", "处理完成"
    FAILED = "failed", "处理失败"
```

#### 字段清单

| 字段名 | 字段类型与参数 | null / blank | 默认值 | 索引 / 外键策略 | 说明 |
|---|---|---|---|---|---|
| `id` | `BigAutoField` | False / False | 自增 | PK | 主键 |
| `owner` | `ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="notes")` | False / False | — | `db_index=True` | 所属用户 |
| `category` | `ForeignKey(Category, on_delete=models.SET_NULL, null=True, blank=True, related_name="notes")` | True / True | `None` | `db_index=True` | 所属分类；删除分类置 `NULL` |
| `tags` | `ManyToManyField(Tag, blank=True, related_name="notes")` | — / True | — | 自动中间表 | 多对多标签 |
| `title` | `CharField(max_length=200, default="无标题笔记")` | False / True | `"无标题笔记"` | — | 笔记标题（若传空白 `strip()` 后为空则自动兜底为 `"无标题笔记"`） |
| `content` | `TextField(blank=True, default="")` | False / True | `""` | — | Markdown 正文（允许新建空白笔记） |
| `is_favorite` | `BooleanField(default=False)` | False / False | `False` | `db_index=True` | 收藏标记（M2 支持筛选与切换，M5 扩展） |
| `is_deleted` | `BooleanField(default=False)` | False / False | `False` | `db_index=True` | 软删除标记（M2 列表/详情严格过滤 `False`） |
| `deleted_at` | `DateTimeField(null=True, blank=True)` | True / True | `None` | — | 移入回收站时间（供 M5 回收站排序与自动清理） |
| `index_status` | `CharField(max_length=20, choices=IndexStatus.choices, default=IndexStatus.PENDING)` | False / False | `"pending"` | `db_index=True` | M7 AI 向量索引状态 |
| `index_error` | `TextField(blank=True, default="")` | False / True | `""` | — | M7 向量化失败原因详情 |
| `content_hash` | `CharField(max_length=64, blank=True, default="")` | False / True | `""` | — | 标准化内容 SHA-256（64 位小写 hex） |
| `created_at` | `DateTimeField(auto_now_add=True)` | False / False | 创建时间 | — | 创建时间 |
| `updated_at` | `DateTimeField(auto_now=True)` | False / False | 更新时间 | — | 最后更新时间（同时用于乐观锁并发校验） |

- **Meta 配置**：
  - `db_table = "notes_note"`
  - `verbose_name = "笔记"` / `verbose_name_plural = "笔记"`
  - `ordering = ["-updated_at", "-id"]`
  - **复合索引设计**（覆盖高频查询场景）：
    1. `models.Index(fields=["owner", "is_deleted", "-updated_at"], name="idx_note_owner_del_upd")` —— 覆盖默认“全部笔记”列表查询与按更新时间倒序排序；
    2. `models.Index(fields=["owner", "is_deleted", "is_favorite", "-updated_at"], name="idx_note_owner_del_fav")` —— 覆盖“我的收藏”快捷筛选；
    3. `models.Index(fields=["owner", "category", "is_deleted"], name="idx_note_owner_cat_del")` —— 覆盖按分类筛选及分类树 `note_count` 统计；
    4. `models.Index(fields=["owner", "is_deleted", "index_status"], name="idx_note_owner_del_idx")` —— 为 M7 AI 增量索引扫描（过滤未删除的 `pending`/`failed` 笔记）及 M5 回收站（`is_deleted=True`）提供索引支撑。

#### `content_hash` 计算规则与 `index_status` 联动设计
1. **精确计算规则**：
   ```python
   def compute_note_content_hash(title: str, content: str) -> str:
       normalized_title = (title or "").strip()
       normalized_content = (content or "").replace("\r\n", "\n")
       raw = f"{normalized_title}\n{normalized_content}".encode("utf-8")
       return hashlib.sha256(raw).hexdigest()
   ```
   - 统一将 `\r\n` 规范为 `\n`，避免 PC Windows 剪贴板与移动端换行差异导致虚假哈希变更。
2. **更新时机与状态联动**：
   - **创建笔记**：计算并写入 `content_hash`，`index_status = IndexStatus.PENDING`，`index_error = ""`。
   - **更新笔记（`save` 或 `Serializer.update`）**：重新计算 `new_hash` 并与保存前旧值 `old_hash` 比对：
     - 若 **`new_hash != old_hash`**（标题或正文发生实质改变）：更新 `content_hash = new_hash`，并将 `index_status = IndexStatus.PENDING`、`index_error = ""`（通知 M7 需要重建/更新向量）；
     - 若 **`new_hash == old_hash`**（例如仅修改 `is_favorite`、移动 `category`、增减 `tags` 或原封不动点击保存）：**保持原有 `index_status` 与 `index_error` 不变**，避免无意义的 AI 重建索引开销；
     - **软删除**：`DELETE /api/notes/{id}/` 仅更新 `is_deleted=True`、`deleted_at=timezone.now()`、`updated_at`（不改动正文，M7 依据 `is_deleted` 过滤或清理向量）。
3. **M7 未部署期间的前端展示策略**：
   - 数据库层真实维护 `index_status`（默认 `pending`）与 `content_hash`，确保 M7 上线时既有历史笔记可立即进入增量索引队列；
   - 前端读取 `appStore.health?.ai_configured`（来自 `/api/health/`）：当 `ai_configured === false` 或健康状态未加载时，**彻底隐藏**列表卡片及编辑区中的 `index_status` 状态徽标，绝不向用户误展示“后台处理中”。

#### `updated_at` 并发冲突校验方案（防跨端无声覆盖）
1. **请求校验字段设计**：
   - 在 `NoteDetailSerializer` 中增加只写字段 **`expected_updated_at`**（`serializers.DateTimeField(required=False, write_only=True, allow_null=True)`）。
   - **为何不直接复用只读字段 `updated_at`**：DRF 中 `auto_now=True` 的模型字段默认 `read_only=True`，客户端即便在 `PATCH` 中传入 `updated_at` 也会被默认忽略；显式使用 `expected_updated_at` 语义自明（"客户端预期服务端当前版本号"），不会与响应字段 `updated_at` 混用。
   - **兼容兜底**：若调用方在 `PATCH` 中未传 `expected_updated_at` 但传了 `updated_at`，Serializer 的 `to_internal_value` 可拒绝歧义或仅识别 `expected_updated_at`——为保持契约干净且可预测，**锁定请求校验字段名为 `expected_updated_at`**（详见第 7 章契约建议）。
2. **校验触发条件（严格 vs 兼容权衡）**：
   - 当请求携带 `expected_updated_at`（非 `None`）时：**强制执行乐观锁比对**；
   - 当请求**未携带** `expected_updated_at`（如第三方脚本局部更新或仅调用 `/api/notes/{id}/favorite/`）时：允许正常执行局部更新（宽容兼容，避免破坏无状态脚本调用）；
   - **前端工作台强制规范**：前端每次通过编辑器保存 `PATCH /api/notes/{id}/` 时，**必须**携带当前加载详情获得的 `expected_updated_at: activeNote.updated_at`。
3. **精度比对与事务并发安全（防 TOCTOU）**：
   - 在 `NoteViewSet.partial_update()` / `update()` 中包裹 `with transaction.atomic():`；
   - 通过 `locked_note = Note.objects.select_for_update().select_related("category").prefetch_related("tags").get(pk=instance.pk, owner=request.user, is_deleted=False)` 获取行锁与最新快照；
   - 将解析后的 `expected_dt` 与 `locked_note.updated_at` 均转换为 UTC（`.astimezone(datetime.timezone.utc)`）进行精确比较：
     - 若 `expected_dt != locked_note.updated_at.astimezone(datetime.timezone.utc)`：立即终止保存并返回 **`409 Conflict`**。
   - **为何精确比对而非容忍 1 秒误差**：同一用户在 PC/手机间或自动化测试中完全可能在 1 秒内先后两次编辑同一笔记，精确到微秒级的 Aware `datetime` 比较（DRF 默认 ISO 8601 字符串完整保留微秒并带时区偏移 `+08:00`）才能 100% 捕获同秒并发冲突；同时通过 `astimezone(utc)` 比较消除客户端传 `Z` 与 `+08:00` 格式差异带来的误判。
4. **`409 Conflict` 结构化响应体**：
   ```json
   {
     "detail": "笔记已被其他端修改，请确认后合并保存",
     "code": "note_version_conflict",
     "server_updated_at": "2026-12-01T20:30:15.123456+08:00",
     "server_note": {
       "id": 12,
       "title": "服务端最新标题",
       "content": "服务端最新正文内容...",
       "category": 3,
       "category_detail": { "id": 3, "name": "工作" },
       "tags": [1, 2],
       "tags_detail": [{ "id": 1, "name": "Python", "color": "#3B82F6" }],
       "is_favorite": false,
       "index_status": "pending",
       "index_error": "",
       "content_hash": "e3b0c442...",
       "created_at": "2026-12-01T19:00:00.000000+08:00",
       "updated_at": "2026-12-01T20:30:15.123456+08:00"
     }
   }
   ```
   - 携带完整 `server_note`，前端收到 `409` 后可零额外请求直接渲染双端冲突对比框。

### 2.4 初始迁移文件规划（`backend/apps/notes/migrations/0001_initial.py`）
- 实施阶段通过 `python manage.py makemigrations notes` 自动生成 `0001_initial.py`（禁止手写迁移冲突序号），包含 `Category`、`Tag`、`Note` 三张表、4 个复合索引及 2 个 `UniqueConstraint`（`uniq_cat_owner_parent_name`、`uniq_tag_owner_name`）。
- 上线前使用 `python manage.py makemigrations --check --dry-run` 验证模型与迁移完全同步。

---

## 3. 序列化器与 API 接口契约明细

> 路由注册规范：`backend/config/urls.py` 已挂载 `path("api/", include("apps.notes.urls"))`，因此 `backend/apps/notes/urls.py` 使用 DRF `DefaultRouter` 直接注册 `categories`、`tags`、`notes`（**不加 `api/` 前缀**）。所有接口默认要求 `IsAuthenticated`（JWT Bearer Token）。

### 3.1 全局分页与视图集配置决策

| 接口组 | 分页策略 | 排序默认 | 说明与理由 |
|---|---|---|---|
| `GET /api/categories/` | **`pagination_class = None`**（不分页，返回数组） | `order, id` | 个人分类数量有限，前端构建下拉选择器/管理面板需完整列表，避免默认 `PAGE_SIZE=20` 截断。 |
| `GET /api/categories/tree/` | **禁用分页**（返回树形数组） | `order, id` | 单次查询在内存组装树形 JSON 数组，空树返回 `[]`。 |
| `GET /api/tags/` | **`pagination_class = None`**（不分页，返回数组） | `name, id` | 侧边栏标签导航与编辑器标签多选框需完整标签集，避免超过 20 个被截断。 |
| `GET /api/notes/` | **启用 `StandardPagination`**（默认 20/页，最大 100） | `-updated_at, -id` | 随笔记量增长必须分页，严格遵守 `API_CONTRACTS.md` `{count, next, previous, results}` 格式。 |

### 3.2 分类接口契约（`CategoryViewSet`）

#### 1. `GET /api/categories/` & `POST /api/categories/`
- **Query 参数（`GET`）**：可选 `parent`（整数 ID 或 `null` 查根分类）。
- **`POST` Request Body**：
  ```json
  {
    "name": "后端架构",
    "parent": 1,
    "order": 10
  }
  ```
  - `name`：`string`，必填，去首尾空格后长度 `1..64`；同级（同 `owner` + `parent`）不可重名。
  - `parent`：`integer | null`，可选，默认 `null`；必须属于当前登录用户。
  - `order`：`integer`，可选，默认 `0`。
- **Response (`200` / `201`)**：
  ```json
  {
    "id": 5,
    "name": "后端架构",
    "parent": 1,
    "order": 10,
    "created_at": "2026-12-01T20:10:00.123456+08:00",
    "updated_at": "2026-12-01T20:10:00.123456+08:00"
  }
  ```
- **错误响应**：同级重名 / 空名 / 超深 / 跨用户 `parent` 返回 `400 Bad Request`（DRF 字段级错误 `{ "name": ["..."] }` 或 `{ "parent": ["..."] }`）。

#### 2. `PATCH /api/categories/{id}/` & `DELETE /api/categories/{id}/`
- **`PATCH` Request Body**：可选 `{ "name"?, "parent"?, "order"? }`。
  - 校验防自环、防任意子孙成环（事务锁下检查）、防超最大深度（10 层）、防同级重名、防跨用户 `parent`。
  - 跨用户访问 `{id}` 返回 `404 Not Found`。
  - 成环/重名/非法 `parent` 返回 `400 Bad Request`。
- **`DELETE` Query 参数**：可选 `strategy`（默认空，代表存在子分类时阻断；传 `strategy=promote` 时将直接子分类上移至被删分类的原 `parent`）。
- **`DELETE` 响应**：
  - 成功：`204 No Content`（所属笔记 `category` 通过 `SET_NULL` 置为 `null`）；
  - 存在子分类且未传 `strategy=promote`：`400 Bad Request` `{"detail": "该分类下包含子分类，请先删除或移出子分类"}`；
  - 跨用户或不存在：`404 Not Found`。

#### 3. `GET /api/categories/tree/`（单次查询内存组装树）
- **SQL 查询次数硬约束**：**严格 1 次 SQL 查询**（不含 JWT 用户鉴权查询），严禁递归查库 N+1。
- **单次查询与 `O(N)` 内存组装算法**：
  ```python
  # 1. 单次 SQL 聚合查询当前用户全部分类及各自未软删除笔记数
  rows = (
      Category.objects.filter(owner=request.user)
      .annotate(note_count=Count("notes", filter=Q(notes__is_deleted=False)))
      .order_by("order", "id")
  )
  # 2. O(N) 建表与挂载子节点
  node_map: dict[int, dict] = {}
  ordered_nodes: list[dict] = []
  for cat in rows:
      node = {
          "id": cat.id,
          "name": cat.name,
          "parent": cat.parent_id,
          "order": cat.order,
          "note_count": cat.note_count,
          "created_at": cat.created_at.isoformat(),
          "updated_at": cat.updated_at.isoformat(),
          "children": [],
      }
      node_map[cat.id] = node
      ordered_nodes.append(node)

  roots: list[dict] = []
  for node in ordered_nodes:
      parent_id = node["parent"]
      if parent_id is not None and parent_id in node_map:
          node_map[parent_id]["children"].append(node)
      else:
          roots.append(node)
  return Response(roots)
  ```
- **Response (`200 OK`)**：
  ```json
  [
    {
      "id": 1,
      "name": "入门指南",
      "parent": null,
      "order": 1,
      "note_count": 1,
      "created_at": "2026-12-01T20:00:00+08:00",
      "updated_at": "2026-12-01T20:00:00+08:00",
      "children": [
        {
          "id": 2,
          "name": "语法与进阶",
          "parent": 1,
          "order": 1,
          "note_count": 2,
          "created_at": "2026-12-01T20:00:00+08:00",
          "updated_at": "2026-12-01T20:00:00+08:00",
          "children": []
        }
      ]
    }
  ]
  ```

### 3.3 标签接口契约（`TagViewSet`）

#### 1. `GET /api/tags/` & `POST /api/tags/`
- **Query 参数（`GET`）**：可选 `search`（`icontains` 模糊筛选，便于编辑器输入过滤，非强制）。
- **`POST` Request Body**：
  ```json
  {
    "name": "Python",
    "color": "#3B82F6"
  }
  ```
  - `name`：`string`，必填，去首尾空格后长度 `1..50`；同用户下 `iexact` 唯一。
  - `color`：`string`，可选，默认 `"#3B82F6"`，正则 `^#[0-9A-Fa-f]{6}$`，存储时统一大写。
- **Response (`200` / `201`)**：
  - 列表返回数组 `[{ "id", "name", "color", "note_count", "created_at", "updated_at" }]`（同样可通过单次 `annotate(note_count=Count("notes", filter=Q(notes__is_deleted=False)))` 附带各标签下有效笔记数，零额外查询）。
- **错误响应**：同用户重复标签或颜色非法返回 `400 Bad Request`。

#### 2. `PATCH /api/tags/{id}/` & `DELETE /api/tags/{id}/`
- **`PATCH`**：允许局部更新 `name` 与/或 `color`，更新 `name` 时排除自身后校验同用户 `iexact` 唯一性；跨用户返回 `404`。
- **`DELETE`**：删除标签记录并解除 `Note` 多对多关联（不删笔记），返回 `204 No Content`；跨用户返回 `404`。

### 3.4 笔记接口契约（`NoteViewSet`）

#### 1. 筛选与排序规范（`backend/apps/notes/filters.py` -> `NoteFilter`）
- **`category`**：
  - 传入正整数（如 `?category=5`）：筛选 `category_id = 5` 的未删除笔记；
  - 传入 `unclassified` 或 `null` 或 `0`（如 `?category=unclassified`）：筛选未分类笔记（`category__isnull=True`）；
  - 可选辅助参数 `include_children`（`true`/`false`，默认 `false`）：当传入整数 `category=<id>` 且 `include_children=true` 时，单次查出用户分类 `{id: parent_id}` 内存收集该分类及全部后代 ID 集合，过滤 `category_id__in=subtree_ids`（注意：若该 `category` 不属于当前用户，过滤集合为空集返回空结果，不越权）。
- **`tag`**：传入整数 ID（如 `?tag=3`），执行 `.filter(tags__id=value).distinct()`（防止 M2M 连接产生重复笔记）。
- **`is_favorite`**：布尔值（`true` / `false` / `1` / `0`），过滤收藏状态。
- **`ordering`**：通过 DRF `OrderingFilter` 白名单控制：
  - `ordering_fields = ("updated_at", "created_at", "title")`
  - 默认排序：`ordering = ("-updated_at", "-id")`
  - 允许客户端传：`-updated_at`、`updated_at`、`-created_at`、`created_at`、`title`、`-title`。

#### 2. `GET /api/notes/`（分页列表）
- **序列化器**：`NoteListSerializer`（轻量高速，避免大篇幅正文拖慢列表传输）
- **Response (`200 OK`)**：
  ```json
  {
    "count": 3,
    "next": null,
    "previous": null,
    "results": [
      {
        "id": 1,
        "title": "欢迎使用 PKM 个人知识库",
        "excerpt": "欢迎来到你的个人知识库工作台！本工作台支持 PC 三栏与手机自适应单栏...",
        "category": 1,
        "category_detail": { "id": 1, "name": "入门指南" },
        "tags": [1],
        "tags_detail": [
          { "id": 1, "name": "上手指南", "color": "#3B82F6" }
        ],
        "is_favorite": true,
        "index_status": "pending",
        "created_at": "2026-12-01T20:00:00+08:00",
        "updated_at": "2026-12-01T20:00:00+08:00"
      }
    ]
  }
  ```
  > 注：`excerpt` 为只读派生字段，取正文前 120 个字符（压缩多余换行空白），便于列表卡片展示摘要。

#### 3. `POST /api/notes/`（新建笔记）
- **Request Body**：
  ```json
  {
    "title": "新笔记标题",
    "content": "# 正文",
    "category": 1,
    "tags": [1, 2],
    "is_favorite": false
  }
  ```
  - 所有字段均允许按默认创建（如仅传 `{}` 也可快速创建一篇“无标题笔记”空草稿，贴合笔记应用高频点击“+ 新建笔记”立刻开始输入的使用习惯）。
  - `title`：传空字符串/纯空白时自动兜底为 `"无标题笔记"`；最大长度 200。
  - `category`：可选 `integer | null`；必须属于当前用户。
  - `tags`：可选 `integer[]`，自动去重；每个标签 ID 必须属于当前用户。
- **Response (`201 Created`)**：返回完整 `NoteDetailSerializer` 结构（见下）。

#### 4. `GET /api/notes/{id}/`（详情）
- **Response (`200 OK`)**（`NoteDetailSerializer`）：
  ```json
  {
    "id": 1,
    "title": "欢迎使用 PKM 个人知识库",
    "content": "# 欢迎使用 PKM 个人知识库\n...",
    "category": 1,
    "category_detail": { "id": 1, "name": "入门指南" },
    "tags": [1],
    "tags_detail": [
      { "id": 1, "name": "上手指南", "color": "#3B82F6" }
    ],
    "is_favorite": true,
    "is_deleted": false,
    "deleted_at": null,
    "index_status": "pending",
    "index_error": "",
    "content_hash": "a1b2c3d4...",
    "created_at": "2026-12-01T20:00:00+08:00",
    "updated_at": "2026-12-01T20:00:00+08:00"
  }
  ```
- **越权或已软删除**：统一返回 `404 Not Found`。

#### 5. `PATCH /api/notes/{id}/`（更新与并发校验）
- **Request Body**：可局部传 `title`、`content`、`category`、`tags`、`is_favorite` 及并发版本戳 **`expected_updated_at`**（ISO 8601 字符串）。
- **处理流程**：
  1. `Serializer` 校验字段类型及外键（`category`/`tags`）归属当前用户（非法返 `400`）；
  2. 进入 `transaction.atomic()` 并用 `select_for_update()` 锁定当前笔记行；
  3. 若请求包含 `expected_updated_at` 且与库中最新 `updated_at` 不等，回滚并返 `409 Conflict`（附带 `server_updated_at` 与 `server_note`）；
  4. 执行更新并重算 `content_hash`，仅当 `content_hash` 变化时重置 `index_status="pending"`、`index_error=""`；
  5. 返回 `200 OK` 及最新 `NoteDetailSerializer` 数据（含刷新后的 `updated_at`）。

#### 6. `DELETE /api/notes/{id}/`（软删除）
- **行为**：不物理删除记录，在 `perform_destroy()` 中置 `is_deleted=True`、`deleted_at=timezone.now()` 并保存（`update_fields=["is_deleted", "deleted_at", "updated_at"]`）。
- **Response**：`204 No Content`。
- **后续效应**：该笔记立即从 `GET /api/notes/`、`GET /api/notes/{id}/`、`POST /api/notes/{id}/favorite/` 及分类/标签 `note_count` 统计中消失（统一返回 `404`），等待 M5 回收站模块恢复或彻底清除。

#### 7. `POST /api/notes/{id}/favorite/`（收藏切换/设置）
- **Request Body**（可选）：
  - 空请求体 `{}` 或不传 `is_favorite`：对当前 `note.is_favorite` 执行布尔取反（Toggle）；
  - 传入 `{"is_favorite": true}` 或 `{"is_favorite": false}`：幂等设置为指定布尔值。
- **Response (`200 OK`)**：
  ```json
  {
    "id": 1,
    "is_favorite": true,
    "updated_at": "2026-12-01T20:35:00.000000+08:00"
  }
  ```
- **附带保障**：收藏切换不改动 `title`/`content`，故不会重置 `index_status`；跨用户或已软删除笔记访问该端点返回 `404 Not Found`。

---

## 4. 数据隔离、外键归属校验与 M1 新手引导对接

### 4.1 `OwnerScopedViewSet` 继承与叠加过滤

1. **三套 ViewSet 全部继承 `apps.common.views.OwnerScopedViewSet`**：
   - `CategoryViewSet(OwnerScopedViewSet)` -> `queryset = Category.objects.all()`
   - `TagViewSet(OwnerScopedViewSet)` -> `queryset = Tag.objects.all()`
   - `NoteViewSet(OwnerScopedViewSet)` -> `queryset = Note.objects.all()`
   - `OwnerScopedViewSet` 自动在 `get_queryset()` 追加 `.filter(owner=self.request.user)`，在 `perform_create()` 自动注入 `owner=self.request.user`（**严禁在任何 Serializer 中允许客户端写入 `owner` 字段**）。
2. **`NoteViewSet.get_queryset()` 显式叠加过滤与预加载**：
   ```python
   def get_queryset(self):
       qs = super().get_queryset().filter(is_deleted=False)
       if self.action == "list":
           return qs.select_related("category").prefetch_related("tags")
       return qs.select_related("category").prefetch_related("tags")
   ```
   - `CategoryViewSet.tree` 自定义 Action 中同样必须显式过滤 `.filter(owner=request.user)`（确保不依赖默认 `filter_queryset` 遗漏隔离）。
3. **统一 `404` 隔离机制**：
   - 用户 A 请求用户 B 的 `/api/categories/{b_id}/`、`/api/tags/{b_id}/`、`/api/notes/{b_id}/`、`/api/notes/{b_id}/favorite/`（包括 `GET`、`PATCH`、`DELETE`、`POST`），或访问已软删除笔记 `{deleted_id}` 时，`get_object()` 在经 `get_queryset()` 过滤后的集合中查无记录，DRF 自动抛出 `Http404`，返回 **`404 Not Found`**，绝不泄露他人的资源 ID 是否存在。

### 4.2 外键归属防越权矩阵

`OwnerScopedViewSet` 只校验主模型 `owner`，**不校验请求 JSON 内的关联外键**。因此所有关联字段在序列化器层采取**“自定义 Scoped `PrimaryKeyRelatedField` + `validate_*` 显式双重防御”**：

| 模型与外键字段 | 允许目标范围 | 序列化器防御实现 | 跨用户绑定错误码与理由 |
|---|---|---|---|
| `Category.parent` | 当前用户的其他 `Category`（或 `null`） | 定义 `ScopedCategoryField(PrimaryKeyRelatedField)` 重写 `get_queryset()` 返回 `Category.objects.filter(owner=self.context["request"].user)`；同时在 `validate()` 复核 `parent.owner_id == request.user.id` 并执行防环。 | **`400 Bad Request`**（DRF `does_not_exist` 或归属校验失败，提示分类无效或无权访问；请求 URL 本身属于当前用户资源，属于输入参数非法，不暴露该 ID 归属于他人）。 |
| `Note.category` | 当前用户的 `Category`（或 `null`） | `ScopedCategoryField(allow_null=True, required=False)` 限定 `owner=request.user`，并在 `validate_category()` 复核 `value.owner_id == request.user.id`。 | **`400 Bad Request`**，DB 绝不写入跨用户分类关联。 |
| `Note.tags` | 当前用户的 `Tag` 列表（`many=True`） | 定义 `ScopedTagField(PrimaryKeyRelatedField)` 重写 `get_queryset()` 返回 `Tag.objects.filter(owner=request.user)`，用于 `tags = ScopedTagField(many=True, required=False)`；并在 `validate_tags()` 复核列表内每个标签 `tag.owner_id == request.user.id`。 | **`400 Bad Request`**，只要列表中混入任意 1 个他人标签 ID 即整批拒绝并回滚，DB 绝不写入局部关联。 |

> **关键设计补充（防空请求上下文异常）**：当序列化器被 DRF Swagger Schema 生成器或无 `request` 上下文的单元测试直接实例化时，`self.context.get("request")` 可能为 `None`。自定义 `Scoped*Field.get_queryset()` 须安全处理：`request = self.context.get("request"); return Model.objects.none() if not request or not request.user.is_authenticated else Model.objects.filter(owner=request.user)`，避免 `spectacular` 生成 `/api/schema/` 时报错。

### 4.3 M1 新手引导服务（`backend/apps/notes/services/onboarding.py`）

#### 1. 精确对接与异常安全设计
- 对接目标：`backend/apps/accounts/services.py:6-18` 的 `seed_onboarding_notes(user)` 固定导入 `apps.notes.services.onboarding` 并调用 `create_onboarding_notes(user)`。
- 函数签名与契约：
  ```python
  def create_onboarding_notes(user) -> list[Note]:
  ```
- **事务与幂等安全**：
  1. `RegisterSerializer.create` 已外包 `with transaction.atomic():`，且 `seed_onboarding_notes` 不捕获 `create_onboarding_notes` 内部抛出的异常；
  2. 因此 `create_onboarding_notes(user)` 内部必须：
     - **前置幂等守卫**：若 `Note.objects.filter(owner=user).exists()` 为 `True`（或已存在引导标记），直接 `return []`，防止任何场景重复调用产生多份指南；
     - **使用 `with transaction.atomic():`（savepoint）与 `get_or_create`**：按固定常量创建示例分类与标签，全部字段严格满足长度/正则/唯一约束，确保零异常风险；
     - 在调用 `note.save()` 后自动写入规范化的 `content_hash`（与正式创建笔记路径完全一致）。

#### 2. 示例结构与 3 篇《上手指南》内容规划

- **示例分类树（2 层结构，展示树形组织）**：
  1. `入门指南`（`parent=None, order=1`）
  2. `语法与进阶`（`parent=入门指南, order=1`）
- **示例标签（3 个预设色标签）**：
  1. `上手指南`（`#3B82F6`）
  2. `Markdown`（`#10B981`）
  3. `双链示例`（`#8B5CF6`）
- **3 篇相互关联的《上手指南》笔记**：

| 序号 | 标题 | 所属分类 | 关联标签 | `is_favorite` | 核心内容与承前启后要素 |
|---|---|---|---|---|---|
| 1 | **`欢迎使用 PKM 个人知识库`** | `入门指南` | `上手指南` | `True` | 介绍 PC 三栏/手机单栏双端工作台布局、左侧分类树与多色标签管理、收藏与软删除机制、多端并发修改冲突保护；末尾以 `[[Markdown 与公式语法示范]]` 与 `[[双向链接与知识图谱预告]]` 建立跳转引导。 |
| 2 | **`Markdown 与公式语法示范`** | `语法与进阶` | `上手指南`, `Markdown` | `False` | 示范标题层级、任务列表、代码块（Python 示例）、引用块与表格；**包含标准 LaTeX 行内公式**（如质能方程 `$E = mc^2$`、欧拉公式 `$e^{i\pi} + 1 = 0$`）与**块级公式**（如高斯积分 `$$\int_{-\infty}^{+\infty} e^{-x^2}\,dx = \sqrt{\pi}$$`），为 M3 `md-editor-v3` (KaTeX) 渲染验证提供标准样本；末尾反向引用 `[[欢迎使用 PKM 个人知识库]]`。 |
| 3 | **`双向链接与知识图谱预告`** | `语法与进阶` | `上手指南`, `双链示例` | `False` | 说明 `[[笔记标题]]` 双链语法约定（如 `[[欢迎使用 PKM 个人知识库]]`、`[[Markdown 与公式语法示范]]`），预告 M4 全文搜索与知识图谱、M5 回收站与版本回溯、M7~M8 AI 向量检索（RAG）与自动打标能力，形成 3 节点互相连通的初始知识子图。 |

---

## 5. 前端双端基础工作台设计（Vue 3 + Element Plus + Pinia + Vue Router）

> **技术栈约束核实**：`vue@^3.5.13`、`vue-router@^4.5.0`、`pinia@^2.3.0`、`element-plus@^2.9.1`、`@element-plus/icons-vue@^2.3.1`、`axios@^1.7.9`。**无 Tailwind CSS**，**M2 禁装 `md-editor-v3`**。`http.ts` 不自动解包响应体，所有 API 模块必须使用 `const { data } = await http.xxx<T>(...)`。

### 5.1 路由与既有功能衔接

- 保持 `frontend/src/router/index.ts` 现有路由表结构（`/login`、`/register`、`/` -> `HomeView.vue`、`/profile` -> `ProfileView.vue`），无需新增破坏性顶层路由，确保登录/登出重定向与 `ProfileView.vue` 内的 `router.push('/')` 返回工作台按钮无缝衔接。
- **既有能力保留**：在工作台顶栏中保留原本 `HomeView.vue` 的关键实用入口：
  1. **系统状态指示按钮**：点击弹出 `SystemStatusDialog.vue`（展示 `/api/health/` 数据库、AI/OCR 状态、版本及 Swagger `/api/docs/` 快捷链接）；
  2. **个人中心**（`router.push('/profile')`）；
  3. **退出登录**（`authStore.logout()` + 跳转 `/login`）。

### 5.2 双端布局架构与交互状态机（断点 `768px`）

采用 `WorkbenchLayout.vue` 实现响应式双端工作台，通过 CSS 媒体查询（`@media (max-width: 767px)`）与响应式窗口宽度检测（`isMobile: width < 768`）协同控制：

```
┌─────────────────────────────────────────────────────────────────────────┐
│ 顶栏 (52px): [PKM Logo 工作台]  [当前视图面包屑]   [状态][个人中心][退出] │
├──────────────────┬───────────────────────┬──────────────────────────────┤
│ 左栏 (250px)     │ 中栏 (320px)          │ 右栏 (flex: 1)               │
│ ───────────────  │ ────────────────────  │ ──────────────────────────── │
│ • 全部笔记       │ [筛选Chip] [排序下拉] │ [标题输入框]                 │
│ • 我的收藏       │ [+ 新建笔记]          │ [分类树选择] [标签多选]      │
│ • 未分类         │ ────────────────────  │ [收藏][AI徽标][保存][删除]   │
│ ───────────────  │ 卡片1 (标题/摘要/标签)│ ──────────────────────────── │
│ 分类树 (+新建)   │ 卡片2                 │ 轻量正文编辑区               │
│  ├─ 入门指南     │ 卡片3                 │ (<textarea> 等宽/舒适排版)   │
│  │  └─ 语法进阶  │ ...                   │                              │
│ 标签列表 (+管理) │ ────────────────────  │ ──────────────────────────── │
│  ● 上手指南      │ [分页器 el-pagination]│ 状态栏: 已保存/未保存 · 字数 │
└──────────────────┴───────────────────────┴──────────────────────────────┘
                    ▲ PC 端 (>= 768px)：三栏并行布局 ▲

┌──────────────────────────────┐
│ 顶栏: [PKM] [标题/视图] [菜单]│
├──────────────────────────────┤
│                              │
│  单栏主视口 (100% 宽度)       │
│  按 mobileTab 独占切换：      │
│  - "nav"   : 分类树与标签视图 │
│  - "list"  : 笔记列表与筛选   │
│  - "editor": 编辑区 (+返回栏) │
│                              │
├──────────────────────────────┤
│ 底部导航栏 (56px, <768px显示) │
│  [ 目录 ]  [ 笔记 ]  [ 编辑 ] │
└──────────────────────────────┘
                    ▲ 手机端 (< 768px)：单栏 + 底部导航 ▲
```

#### 手机端（`< 768px`）状态机与防丢稿规则
- **状态枚举**：`mobileTab: "nav" | "list" | "editor"`（默认进入 `"list"`）。
- **核心流转**：
  1. 在 `"nav"` 点击任意快捷视图 / 分类 / 标签 → 更新筛选条件、刷新笔记列表并自动切至 `"list"`；
  2. 在 `"list"` 点击某篇笔记或「+ 新建笔记」 → 加载笔记详情（或创建草稿）并自动切至 `"editor"`；
  3. 在 `"editor"` 点击顶部「`< 返回列表`」或切换底部 Tab 离开 `"editor"` 时：若 `noteStore.isDirty === true`，弹出 `ElMessageBox.confirm`（「当前笔记有未保存的修改，是否先保存？」提供“保存并离开 / 放弃修改 / 取消”），防止移动端误触丢失输入。

### 5.3 组件与文件拆分设计

| 文件路径 | 类型 | 核心职责 | Props / Emits 契约边界 |
|---|---|---|---|
| `src/layouts/WorkbenchLayout.vue` | Layout | 顶栏 + PC 三栏 / 手机单栏底部导航骨架 | Props: `mobileTab`, `isDirty`, `breadcrumb`；Emits: `update:mobileTab`, `openStatus` |
| `src/components/workbench/SidebarNav.vue` | Component | 快捷视图（全部/收藏/未分类）、`el-tree` 分类树（新建根/子分类、重命名、删除）、标签列表筛选与管理入口 | Props: `activeFilter`；Emits: `selectFilter`, `openCategoryDialog`, `openTagManager` |
| `src/components/workbench/CategoryFormDialog.vue` | Component | 新建/编辑分类弹窗，父分类 `el-tree-select` 自动禁用自身及全部子孙节点防误选成环 | Props: `visible`, `editingCategory`；Emits: `update:visible`, `saved` |
| `src/components/workbench/TagManagerDialog.vue` | Component | 标签列表管理弹窗（新建/改名/预设色板 + `#RRGGBB` 选择器/删除确认） | Props: `visible`；Emits: `update:visible`, `changed` |
| `src/components/workbench/NoteListPanel.vue` | Component | 当前筛选条件 Tag、排序下拉（`Ordering`）、新建按钮、笔记卡片列表（含受控 `index_status` 徽标）与 `el-pagination` | Props: `showAiStatus`；Emits: `selectNote`, `createNote` |
| `src/components/workbench/NoteEditorPanel.vue` | Component | **M2 轻量编辑器抽象层**（头部标题 + 分类树选择 + 标签多选 + 收藏/保存/软删除按钮 + `index_status` 徽标 + 原生 `<textarea>` 编辑区 + 字数/保存状态栏 + `409` 并发冲突对比弹窗） | Props: `showAiStatus`, `isMobile`；Emits: `backToList`（内部连接 `useNoteStore` 或通过事件透传，M3 仅替换此文件正文区为 `md-editor-v3`） |
| `src/components/workbench/SystemStatusDialog.vue` | Component | 弹窗展示 `appStore.health` 指标与 Swagger 文档链接，替代原 `HomeView` 仪表盘卡片 | Props: `visible`；Emits: `update:visible` |
| `src/views/HomeView.vue` | View | 工作台主容器，统筹 `onMounted` 加载 `appStore.loadHealth()`、`taxonomyStore.loadAll()`、`noteStore.loadNotes()` 与未保存 `beforeunload` 提示 | 无外部 Props |

> **M3 平滑演进关键设计**：`NoteEditorPanel.vue` 将标题、分类、标签、收藏、并发冲突弹窗、工具栏与正文输入解耦——正文区域在 M2 使用受控的 `<textarea class="note-textarea" v-model="draft.content" />`，M3 阶段只需在 `NoteEditorPanel.vue` 内部将该 `<textarea>` 替换为 `<MdEditor v-model="draft.content" />` 并接入附件上传按钮，外部 Store、并发锁、API 及双端布局**零重构**。

### 5.4 前端 API 模块与 Pinia Store 拆分

#### 1. API 层（`frontend/src/api/`）
全部严格遵守 `const { data } = await http.xxx<T>(...)` 解包规则：
- **`src/api/categories.ts`**：
  - 接口：`CategoryItem`, `CategoryTreeNode`（含 `note_count`, `children`）, `CategoryPayload`
  - 方法：`fetchCategoriesApi()`, `fetchCategoryTreeApi()`, `createCategoryApi(payload)`, `updateCategoryApi(id, payload)`, `deleteCategoryApi(id, strategy?)`
- **`src/api/tags.ts`**：
  - 接口：`TagItem`, `TagPayload`
  - 方法：`fetchTagsApi()`, `createTagApi(payload)`, `updateTagApi(id, payload)`, `deleteTagApi(id)`
- **`src/api/notes.ts`**：
  - 类型：`IndexStatus = "pending" | "processing" | "completed" | "failed"`、`NoteListItem`、`NoteDetail`、`PaginatedResponse<T>`、`NoteQueryParams`（`category`, `include_children`, `tag`, `is_favorite`, `ordering`, `page`, `page_size`）、`NoteCreatePayload`、`NoteUpdatePayload`（含 `expected_updated_at?: string`）、`NoteConflictPayload`（`detail`, `code`, `server_updated_at`, `server_note`）
  - 方法：`fetchNotesApi(params)`, `fetchNoteDetailApi(id)`, `createNoteApi(payload)`, `updateNoteApi(id, payload)`, `deleteNoteApi(id)`, `toggleNoteFavoriteApi(id, isFavorite?)`

#### 2. Pinia Store 拆分（`frontend/src/stores/`）
- **`src/stores/taxonomy.ts`（`useTaxonomyStore`）**：
  - State：`categoriesFlat: CategoryItem[]`, `categoryTree: CategoryTreeNode[]`, `tags: TagItem[]`, `loading`
  - Actions：`loadTaxonomy()`（并发请求 `fetchCategoryTreeApi()`、`fetchCategoriesApi()`、`fetchTagsApi()`）、`createCategory` / `updateCategory` / `deleteCategory`（成功后刷新树并回调通知笔记列表）、`createTag` / `updateTag` / `deleteTag`。
- **`src/stores/notes.ts`（`useNotesStore`）**：
  - State：
    - 列表与筛选：`notes: NoteListItem[]`, `total: number`, `listLoading: boolean`, `filterMode: "all" | "favorite" | "unclassified" | "category" | "tag"`, `selectedCategoryId: number | null`, `selectedTagId: number | null`, `includeChildren: boolean`, `ordering: string`, `page: number`, `pageSize: number`
    - 编辑器与草稿：`activeNote: NoteDetail | null`, `detailLoading: boolean`, `draft: { title: string; content: string; category: number | null; tags: number[] }`, `saving: boolean`, `lastSavedAt: string | null`
    - 并发冲突状态：`conflictDialogVisible: boolean`, `conflictData: NoteConflictPayload | null`
    - 移动端视图状态：`mobileTab: "nav" | "list" | "editor"`
  - Getters：
    - `isDirty`: 深度比对 `draft` 与 `activeNote`（`title`、`content`、`category`、排序后的 `tags` 数组）是否发生实质变更；
    - `canSave`: `Boolean(activeNote) && !saving && isDirty`。
  - Actions 核心闭环：
    1. `selectNote(id)`：若当前 `isDirty` 先触发交互确认（保存或放弃），再调用 `fetchNoteDetailApi(id)` 同步最新 `activeNote` 与 `draft`（确保拿到最新 `updated_at`）；
    2. `saveActiveNote(overrideUpdatedAt?: string)`：若 `saving` 则防重入直接返回；构造 `NoteUpdatePayload` 并携带 `expected_updated_at: overrideUpdatedAt ?? activeNote.updated_at`；
       - 成功（`200`）：更新 `activeNote`、`draft`、刷新列表中对应项摘要及 `taxonomyStore.loadTaxonomy()`（更新各分类/标签 `note_count`）；
       - 捕获 `409 Conflict`：提取 `err.response.data as NoteConflictPayload` 写入 `conflictData` 并打开 `conflictDialogVisible = true`；
       - 冲突解决分支：
         - **加载云端最新**：用 `conflictData.server_note` 直接刷新 `activeNote` 与 `draft`，关闭弹窗；
         - **以本地版本强制覆盖**：调用 `saveActiveNote(conflictData.server_updated_at)`，携带最新 `server_updated_at` 重试 `PATCH`；
    3. `toggleFavorite(id)`：调用 `toggleNoteFavoriteApi(id)`，同步更新列表项与 `activeNote.is_favorite`（不污染 `isDirty` 与编辑草稿）；
    4. `softDeleteNote(id)`：调用 `deleteNoteApi(id)`，从当前列表移除、清空 `activeNote`（若正在编辑该篇）、刷新 `taxonomyStore` 计数，手机端自动切回 `"list"`。

### 5.5 `index_status` 中文映射与隐藏规则

1. **状态映射表（抽离至 `src/utils/noteStatus.ts` 或 `src/api/notes.ts` 导出常量）**：
   | 后端枚举值 | 中文显示文案 | Element Plus Tag `type` | 说明 |
   |---|---|---|---|
   | `pending` | `后台处理中` | `warning`（或 `info`） | 待索引 / 已修改待更新 |
   | `processing` | `后台处理中` | `warning` | 向量索引执行中 |
   | `completed` | `处理完成` | `success` | 向量化已完成 |
   | `failed` | `处理失败` | `danger` | 索引失败（M7 阶段附带「重试」按钮） |
2. **数据源与隐藏规则**：
   - **关键基线核实**：`/api/auth/me/`（`authStore.user`）当前**不含** `ai_configured`，该字段由 `GET /api/health/` 返回并缓存在 `useAppStore().health`。
   - **前端计算属性**：
     ```ts
     const showAiStatus = computed(() => appStore.health?.ai_configured === true);
     ```
   - `HomeView.vue` 在 `onMounted` 时调用 `appStore.loadHealth()`。当 `health` 尚未返回或 `ai_configured === false` 时，`showAiStatus` 恒为 `false`，所有列表卡片与编辑区顶栏的 `index_status` `<el-tag>` 通过 `v-if="showAiStatus"` 彻底隐藏。

---

## 6. 拟变更文件清单与 `backend/tests/test_notes.py` 测试矩阵

### 6.1 拟新建与修改文件清单（严格合规核查）

所有路径均严格限定在 `docs/tasks/M2_module2_notes.md` 第 3 节允许范围内，**零涉及禁止目录**（`backend/config/`、`backend/apps/accounts/`、`backend/apps/common/`、`frontend/package.json`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`）：

| 端 | 动作 | 文件路径 | 用途说明 |
|---|---|---|---|
| 后端 | 修改 | `backend/apps/notes/models.py` | 实现 `Category`、`Tag`、`Note`（含 `IndexStatus`、`content_hash` 计算及模型级 `clean()`） |
| 后端 | 新建 | `backend/apps/notes/migrations/__init__.py` | 迁移包初始化 |
| 后端 | 新建 | `backend/apps/notes/migrations/0001_initial.py` | 由 `makemigrations notes` 生成初始表结构、索引与唯一约束 |
| 后端 | 新建 | `backend/apps/notes/serializers.py` | 分类/标签/笔记列表与详情序列化器、外键归属字段、防环与并发版本校验 |
| 后端 | 新建 | `backend/apps/notes/filters.py` | `NoteFilter`（`category` 含未分类与 `include_children`、`tag`、 `is_favorite`） |
| 后端 | 新建 | `backend/apps/notes/views.py` | `CategoryViewSet`（含单次查询 `tree`）、`TagViewSet`、`NoteViewSet`（含 `409` 并发锁、`DELETE` 软删除、`favorite`） |
| 后端 | 修改 | `backend/apps/notes/urls.py` | 使用 `DefaultRouter` 注册 `categories`、`tags`、`notes`（无 `api/` 前缀） |
| 后端 | 新建 | `backend/apps/notes/admin.py` | 注册 `Category`、`Tag`、`Note` 至 Django Admin |
| 后端 | 新建 | `backend/apps/notes/services/__init__.py` | 服务包初始化（预留 M4 `search/links/graph`） |
| 后端 | 新建 | `backend/apps/notes/services/onboarding.py` | 实现 `create_onboarding_notes(user)`（3 篇含示例分类、标签、LaTeX 与 `[[双链]]` 的《上手指南》） |
| 后端 | 新建 | `backend/tests/test_notes.py` | M2 完整 API、隔离、并发与注册联动测试套件 |
| 前端 | 新建 | `frontend/src/api/categories.ts` | 分类与分类树 API 接口与 TypeScript 类型 |
| 前端 | 新建 | `frontend/src/api/tags.ts` | 标签 API 接口与 TypeScript 类型 |
| 前端 | 新建 | `frontend/src/api/notes.ts` | 笔记 CRUD、筛选分页、收藏、`409` 冲突类型与状态常量 |
| 前端 | 新建 | `frontend/src/stores/taxonomy.ts` | 分类树、扁平分类与标签 Pinia Store |
| 前端 | 新建 | `frontend/src/stores/notes.ts` | 笔记筛选、分页、草稿脏标记、并发冲突处理与手机端视图状态机 Store |
| 前端 | 新建 | `frontend/src/layouts/WorkbenchLayout.vue` | PC 三栏 + 手机单栏底部导航响应式布局容器 |
| 前端 | 新建 | `frontend/src/components/workbench/SidebarNav.vue` | 快捷视图、分类树与标签导航面板 |
| 前端 | 新建 | `frontend/src/components/workbench/CategoryFormDialog.vue` | 分类新建/编辑弹窗（含防环禁用选项） |
| 前端 | 新建 | `frontend/src/components/workbench/TagManagerDialog.vue` | 标签管理弹窗（含颜色选择与预设色板） |
| 前端 | 新建 | `frontend/src/components/workbench/NoteListPanel.vue` | 笔记列表、筛选条、排序与分页组件 |
| 前端 | 新建 | `frontend/src/components/workbench/NoteEditorPanel.vue` | 轻量编辑区抽象组件、`index_status` 条件展示与 `409` 冲突弹窗 |
| 前端 | 新建 | `frontend/src/components/workbench/SystemStatusDialog.vue` | 系统健康检查（`/api/health/`）与 Swagger 入口弹窗 |
| 前端 | 修改 | `frontend/src/views/HomeView.vue` | 演进为双端笔记工作台主视图 |
| 前端 | 核查/微调 | `frontend/src/router/index.ts` | 确认 `/` 工作台路由元信息（如需保留别名或确认标题“工作台”则按最小改动原则处理） |

### 6.2 `backend/tests/test_notes.py` 详细测试矩阵

严格沿用 `backend/tests/test_auth.py` 的 `pytest` + `@pytest.mark.django_db` + `APIClient` + Bearer Token 风格，完整覆盖 5 大必测场景及边界并发场景：

| 覆盖领域 | 测试函数名 | 前置数据与操作步骤 | 精确断言（状态码、字段与 DB 状态） |
|---|---|---|---|
| **1. 分类树与防环** | `test_category_tree_single_query_and_note_count` | 创建用户 A 的根分类 `R1`、`R2` 与子分类 `C1(parent=R1)`、`G1(parent=C1)`；分别挂载有效笔记与 1 篇已软删除笔记；调用 `GET /api/categories/tree/` | 使用 `django_assert_num_queries`（如 `num <= 2`，排除认证仅 1 次分类 SQL 查询）；返回数组包含 `R1 -> C1 -> G1` 层级与 `R2`；`note_count` 仅统计 `is_deleted=False` 的笔记。 |
| **1. 分类树与防环** | `test_category_cycle_and_same_level_duplicate_validation` | 创建 `A -> B -> C` 三层分类；1) `PATCH A` 设 `parent=A`（自环）；2) `PATCH A` 设 `parent=B`（2 层环）；3) `PATCH A` 设 `parent=C`（3 层间接环）；4) 在根下创建与 `A` 同名及带空格重名分类；5) 在 `A` 与 `B` 下分别建同名子分类 `Sub`。 | 1)~4) 均返回 `400` 且 DB `parent`/`Category` 数量未破坏；5) 不同父级下同名 `Sub` 创建成功 `201`。 |
| **1. 分类删除策略** | `test_category_delete_with_children_and_notes` | 1) 删除含子分类的 `A`（不带参数）；2) 为叶子分类 `C` 关联笔记 `N1`，删除 `C`；3) 带 `?strategy=promote` 删除含子分类 `B`。 | 1) 返回 `400`，`A` 仍存在；2) 返回 `204`，`N1` 仍存在且 `N1.category is None`；3) 返回 `204`，子分类 `C.parent` 上移为原上级。 |
| **2. 标签唯一性** | `test_tag_owner_uniqueness_and_cross_user_same_name` | 1) 用户 A 创建 `"Python"`（默认/自定义颜色）；2) 用户 A 再创建 `"Python"`、`" Python "`、`"python"`；3) 用户 A 创建合法标签 `"Django"` 后更新改名为 `"Python"`；4) 提交非法颜色 `"red"` 或 `"#12345"`；5) 用户 B 创建同名 `"Python"`；6) 用户 A 删除关联在笔记上的标签。 | 1) `201` 且颜色为 `#3B82F6`（或大写 hex）；2)~4) 均 `400`；5) 用户 B `201` 成功；6) 删除标签 `204`，关联笔记仍存在且 `tags` 解绑。 |
| **3. 笔记 CRUD/筛选/收藏/软删除** | `test_note_crud_filter_ordering_favorite_and_soft_delete` | 1) `POST /api/notes/` 创建多篇笔记（不同 `category`、多 `tag`、收藏态），验证 `index_status=="pending"` 与 `content_hash` 非空；2) 按 `?category=`、`?category=unclassified`、`?category=R1&include_children=true`、`?tag=`（验证多标签组合下无重复记录）、`?is_favorite=true`、`?ordering=-created_at` 筛选；3) `POST /api/notes/{id}/favorite/` 切换与传参幂等；4) `DELETE /api/notes/{id}/`。 | 1) `201`；2) 筛选结果与排序精确匹配，列表默认带 `excerpt`、分页 `{count, next, previous, results}` 正确；3) 返回 `200` 切换 `is_favorite` 且未重置 `index_status`；4) `DELETE` 返回 `204`，DB 记录仍存在且 `is_deleted=True`、`deleted_at is not None`，随后 `GET /api/notes/` 不可见、`GET /api/notes/{id}/` 返 `404`。 |
| **3. 并发冲突校验** | `test_note_updated_at_optimistic_concurrency_conflict` | 1) 创建笔记获取初始 `t0 = note["updated_at"]`；2) 模拟手机端携带 `expected_updated_at=t0` 更新成功（`200`），服务端更新为 `t1`；3) 模拟 PC 端仍携带过期 `expected_updated_at=t0` 提交 `PATCH`；4) 携带最新 `t1` 重试 `PATCH`（正文无实质变化 vs 正文有变化）。 | 3) 返回 `409 Conflict`，`code == "note_version_conflict"`，响应体包含最新 `server_updated_at == t1` 与 `server_note`，DB 未被过期内容覆盖；4) 返回 `200`，且仅当 `content_hash` 改变时 `index_status` 重置为 `"pending"`。 |
| **4. 跨用户越权隔离** | `test_cross_user_isolation_and_foreign_key_ownership` | 用户 A 创建分类 `cat_a`、标签 `tag_a`、笔记 `note_a`；用户 B 登录后：1) 对 `cat_a`/`tag_a`/`note_a` 执行 `GET/PATCH/DELETE` 及 `/favorite/`；2) 查询 `/api/categories/`、`/api/categories/tree/`、`/api/tags/`、`/api/notes/`；3) 用户 B 在 `POST/PATCH` 分类或笔记时尝试传入 `parent=cat_a.id`、`category=cat_a.id`、`tags=[tag_a.id]`。 | 1) 全部个体读写改删返回 `404`；2) 列表与树均不包含用户 A 任何数据；3) 全部跨用户外键绑定均返回 `400`，DB 中未生成任何跨用户外键记录。 |
| **5. M1 注册联动引导** | `test_register_triggers_onboarding_notes_idempotently` | 调用 `POST /api/auth/register/` 注册新用户 `newbie`（完全走真实 M1 注册接口）；再检查老用户隔离与重复调用 `create_onboarding_notes(user)` 幂等性。 | 注册返回 `201`；`newbie` 名下自动生成 2 层示例分类（`入门指南` / `语法与进阶`）、3 个带色标签及 3 篇《上手指南》笔记；正文校验包含 LaTeX（`$` 与 `$$`）及 `[[` 双链语法；重复调用 `create_onboarding_notes(newbie)` 仍保持 3 篇不翻倍。 |

---

## 7. 待主管总控拍板的跨模块契约与全局配置建议（单列）

经对 `docs/API_CONTRACTS.md`、`docs/tasks/M2_module2_notes.md` 及 M0/M1 既有代码逐行对照核查，发现以下 7 项跨模块契约留白或对齐要点。**在未获主管总控修改 `docs/API_CONTRACTS.md` 或受保护模块前，M2 将严格按第 2~5 章所述“不改受保护文件”的兼容方式落地**；同时提请主管总控审阅拍板并补充写入 `docs/API_CONTRACTS.md`：

1. **建议补充 `PATCH /api/notes/{id}/` 并发冲突协议（`expected_updated_at` 与 `409 Conflict`）**
   - **现状缺口**：`API_CONTRACTS.md:51` 仅备注“含 `updated_at` 并发冲突校验”，未约定请求字段名、状态码及冲突响应体。
   - **建议写入契约条款**：客户端保存笔记时在请求体传入 `expected_updated_at`（ISO 8601）；若与服务端最新 `updated_at` 不一致，返回 `409 Conflict` 及 `{"detail", "code": "note_version_conflict", "server_updated_at", "server_note"}`；未传 `expected_updated_at` 时保持局部更新兼容。
   - **M2 本地落地策略**：在 `apps/notes/serializers.py` 与 `views.py` 直接按上述契约实现，供前端工作台与 M3 自动防抖保存直接消费。

2. **建议锁定 `DELETE /api/categories/{id}/` 删除语义**
   - **现状缺口**：`API_CONTRACTS.md:49` 未规定删除含子分类或含笔记分类的行为。
   - **建议写入契约条款**：删除分类时关联笔记 `category` 置 `null`（`SET_NULL`，绝不级联删除笔记）；若存在子分类，默认返回 `400 Bad Request` 提示先处理子分类（预留 `?strategy=promote` 将直属子分类上移）。
   - **M2 本地落地策略**：完全在 `apps/notes/models.py` 与 `views.py` 实现，不涉及跨模块改动。

3. **建议锁定 `POST /api/notes/{id}/favorite/` 请求与响应契约**
   - **现状缺口**：`API_CONTRACTS.md:52` 仅列出路径，未定义请求体与返回值。
   - **建议写入契约条款**：支持可选请求体 `{"is_favorite": boolean}`（未传或空体时执行布尔取反 Toggle），返回 `200 OK` 与 `{"id", "is_favorite", "updated_at"}`。
   - **M2 本地落地策略**：在 `NoteViewSet.favorite` Action 中同时兼容无参 Toggle 与传参幂等设置。

4. **建议补充各资源列表的分页豁免清单**
   - **现状缺口**：全局默认启用 `StandardPagination(page_size=20)`，而 `API_CONTRACTS.md` 第 1 节仅给出通用分页格式，未写明分类树/分类列表/标签列表是否分页。
   - **建议写入契约条款**：`GET /api/categories/`、`GET /api/categories/tree/`、`GET /api/tags/` 禁用分页直接返回数组；`GET /api/notes/` 保持 `StandardPagination`。
   - **M2 本地落地策略**：仅在 `CategoryViewSet` 与 `TagViewSet` 设置 `pagination_class = None`，不修改 `common/pagination.py` 与 `config/settings/base.py`。

5. **建议明确“资源越权 `404`”与“请求体非法外键 `400`”的边界**
   - **现状缺口**：`API_CONTRACTS.md:18` 规定跨用户越权访问返回 `404`，但未明确在合法端点提交他人外键 ID（如 `POST /api/notes/` 传入他人 `category` 或 `tags`）时的错误码。
   - **建议写入契约条款**：访问/修改/删除他人资源 URL（含 `/api/notes/{id}/favorite/`）返回 `404 Not Found`；在自身集合/资源请求体中绑定无效或非本人外键（`parent`/`category`/`tags`）返回 `400 Bad Request`（不泄露目标 ID 是否存在）。

6. **关于 `ai_configured` 字段位置与 `/api/auth/me/` 对齐建议（涉及模块 1 观察）**
   - **核实事实**：当前 `ai_configured` 仅存在于 `GET /api/health/`（`apps/common/views.py:70`），`GET /api/auth/me/`（`apps/accounts/serializers.py:26-36`）未包含该字段。
   - **M2 本地落地策略**：**严守红线不改 `apps/accounts/` 与 `apps/common/`**，M2 前端通过 `useAppStore().loadHealth()` 读取 `appStore.health?.ai_configured` 控制 `index_status` 隐藏规则，无需修改认证接口。
   - **建议总控决策**：保持现状由 `/api/health/` 统一提供系统能力开关（`ai_configured`、`ocr_available`），并在 `API_CONTRACTS.md` 第 1 节备注前端应以 `/api/health/` 的 `ai_configured` 为准（无需改动 M1 代码）。

7. **向 M4 / M6 / M7 模块广播 M2 锁定字段契约**
   - **建议写入契约条款**：明确 `Note` 返回结构中 `tags` 为整型 ID 数组、`tags_detail` 为 `[{id, name, color}]`、`category` 为整型或 `null`、`category_detail` 为 `{id, name} | null`；`content_hash` 采用规范化 `f"{title.strip()}\n{content.replace('\\r\\n', '\\n')}"` 的 UTF-8 SHA-256 64 位小写 hex，供 M7 增量索引判定复用。


---

## 8. 编码期必做加固清单（已获用户批准）

以下清单整合自独立方案审校报告（`APPROVE` 附 8 项加固）与合规边界审计报告（`CLEAN` 附 3 项纵深防御提示），编码阶段须逐项强制落实：

1. **`DELETE /api/categories/{id}/?strategy=promote` 同级重名碰撞校验**：在 `transaction.atomic()` + `select_for_update()` 下提升直接子分类前，先比对 `instance.children` 名称集合与目标父级（`owner=user, parent=instance.parent` 排除 `instance`）现有分类名集合（按 `casefold()`/`lower()` 比对）；若存在交集则返回 `400 Bad Request` 并回滚，避免 SQLite 产生同名根分类或 MySQL 抛出 500 `IntegrityError`。
2. **`CategoryFilter` 与 `NoteFilter` 异常入参防御**：
   - 严禁对 `CategoryViewSet` 使用未隔离的全局 `ModelChoiceFilter`；在 `filters.py` 编写 `CategoryFilter`，用 `CharFilter(method="filter_parent")` 支持 `null`/`none`/`0` 查询根分类，非法非整数返回 `400` 或空集，消除跨用户 ID 存在性侧信道探测；
   - `NoteFilter.filter_category` 对非 `"unclassified"`/`"null"`/`"0"` 的非整数入参捕获 `ValueError` 返回 `400 ValidationError` 或 `queryset.none()`（严禁 500）；`include_children=true` 收集后代节点时必须维护 `visited` 集合防无限循环。
3. **`POST /api/notes/` 容错 `expected_updated_at`**：在 `NoteDetailSerializer.create()` 与 `update()` 中均显式执行 `validated_data.pop("expected_updated_at", None)`，防止客户端误传导致 `Note.objects.create(...)` 抛出 500 `TypeError`。
4. **`NoteDetailSerializer` 只读系统字段锁定**：在 `Meta.read_only_fields`（或显式只读字段）中锁定 `id`、`is_deleted`、`deleted_at`、`index_status`、`index_error`、`content_hash`、`created_at`、`updated_at`，且 `owner` 不暴露/不可写，防止 `PATCH` 越权篡改软删除状态或伪造 AI 索引状态。
5. **`NoteViewSet.update()` 单表行锁与并发软删除捕获**：在 `transaction.atomic()` 内仅对单表加锁 `Note.objects.select_for_update().get(pk=lookup_pk, owner=request.user, is_deleted=False)`（不带 `select_related("category")` 外连接），捕获 `Note.DoesNotExist` 抛出 `Http404`；乐观锁校验通过后将 `locked_note` 传给序列化器保存。
6. **`Category` 大小写查重与 `clean()` 空 `owner` 防御**：`Category` 同父级重名校验统一使用 `name__iexact` 并捕获数据库 `IntegrityError` 转为 `400 ValidationError`（抹平 SQLite/MySQL 差异）；`Category.clean()` 在 `self.owner_id is None` 时跳过归属与重名查询；`CategoryViewSet.tree` 的 `Count` 过滤条件同时显式叠加 `notes__owner=request.user`。
7. **`TagSerializer.note_count` 创建态缺省值**：`note_count` 使用 `SerializerMethodField`（`return getattr(obj, "note_count", 0)`），避免 `POST /api/tags/` 返回新实例时因无 annotate 属性触发 `AttributeError` 500。
8. **`Note.save()` 与 `update_fields` 契约一致**：`content_hash` 计算与 `index_status="pending"` / `index_error=""` 重置逻辑收口至统一辅助/服务函数；若在 `save()` 触发，仅当 `update_fields is None` 或 `"title"`/`"content"` 在 `update_fields` 中时执行，并同步追加 `"content_hash"`、`"index_status"`、`"index_error"` 到 `update_fields`。`onboarding.py` 创建新手笔记时同步复用该函数。
9. **前端路由离开草稿拦截与末页回退**：在 `HomeView.vue` 增加 `onBeforeRouteLeave`（及退出登录前置未保存确认），避免从编辑器切往 `/profile` 时丢稿；末页删除最后一条笔记时若当前页无数据自动回退至 `page - 1` 重新拉取。
