# 扩展工单 M10：用户级 AI API 密钥与模型可视化配置

> 负责模块：**模块 1（用户资料加密扩展）** + **模块 5（AI 动态客户端与配置接口）** + **前端工作台配置交互**  
> 关联基准：`TEAM_CHARTER.md`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`

---

## 一、背景与目标

当前系统仅支持在后端 `.env` 中通过环境变量配置全局 `LLM_API_KEY`，用户登录前端页面后遇到「AI 问答服务未配置」提示时无法直接在界面输入个人 API 密钥。  
本次扩展旨在实现**多用户隔离、加密落库、可视化配置、支持测试连接与全站实时生效**的个人 AI 配置能力，彻底打通无服务器 Key 场景下用户的自助启用体验，同时 100% 兼容既有 `.env` 全局模式及既有 107 项测试。

**协同红线**：
- 严禁执行 `git commit`，所有改动保留在工作区供主管统一验收。
- 严禁在 API 响应、Admin 页面、日志或报错信息中回显或泄露任何明文 API Key。
- 注意保护本地开发库 `backend/db.sqlite3`（内含用户已创建的 `admin` 超级管理员账号）：E2E 前先记录当前基线 SHA-256 或在运行 E2E 前创建备份，测试完毕还原至基线状态并清理所有临时进程与测试文件。

---

## 二、详细需求规格

### R1：后端加密存储、模型扩展与按用户动态解析

1. **零依赖加密工具 `backend/apps/accounts/crypto.py`（新增）**：
   - 仅使用 Python 标准库（`hashlib`、`hmac`、`secrets`、`base64`），基于 `django.conf.settings.SECRET_KEY` 通过域分离 HKDF/SHA-256 派生加密密钥与 MAC 密钥；
   - 实现 `encrypt_secret(plaintext: str) -> str`、`decrypt_secret(token: str) -> str`、`mask_secret(plaintext: str) -> str`：
     - 空字符串直接返回 `""`；
     - 密文格式 `enc:v1:<urlsafe_b64>`：含 16 字节随机 Nonce + 基于 SHA-256 CTR 的流加密 + 32 字节 HMAC-SHA256 密文完整性校验；
     - 解密前先使用 `hmac.compare_digest` 校验 MAC，若格式非法或被篡改则安全抛出 `ValueError` 或在调用层安全视为空（不崩溃）；
     - `mask_secret`：长度 ≥ 8 返回前 3 位 + `****` + 后 4 位（如 `sk-****1234`），较短密钥返回 `****` + 末位（不泄露完整 Key）。

2. **`UserProfile` 扩展与迁移（`backend/apps/accounts/models.py` & `migrations/0002_userprofile_ai_config.py`）**：
   - 在 `UserProfile` 新增 5 个字段（全部 `blank=True, default=""`）：
     - `llm_api_key_encrypted = models.TextField("个人 AI API 密钥（密文）", blank=True, default="")`
     - `llm_base_url = models.CharField("个人 AI Base URL", max_length=300, blank=True, default="")`
     - `llm_model = models.CharField("个人对话模型", max_length=128, blank=True, default="")`
     - `embedding_model = models.CharField("个人向量模型", max_length=128, blank=True, default="")`
     - `vision_model = models.CharField("个人视觉模型", max_length=128, blank=True, default="")`
   - 使用 `makemigrations accounts` 生成迁移 `0002_userprofile_ai_config.py`。
   - 更新 `backend/apps/accounts/admin.py`：`exclude = ("llm_api_key_encrypted",)` 禁止在后台表单显示或编辑密文字段，仅通过只读 `@admin.display` 展示个人 AI 配置来源/脱敏状态。

3. **按用户动态解析 AI 配置（`backend/apps/ai/services/client.py` 及全链路调用方）**：
   - 将以下函数扩展为支持可选 `user=None` 参数（向后兼容无参调用）：
     - `is_ai_configured(user=None) -> bool`
     - `get_ai_settings(user=None) -> AISettings`（新增字段 `source: Literal["user", "server", "none"]`、`has_user_api_key: bool`）
     - `build_openai_client(user=None) -> OpenAI`
     - `embed_texts(texts, *, batch_size=64, user=None)`
     - `create_chat_completion(messages, *, temperature=0.2, user=None)`
     - `stream_chat_completion(messages, *, temperature=0.2, user=None)`
     - `create_vision_completion(..., user=None)`
   - **安全优先级与防泄密规则**：
     - 当传入 `user` 且其 `UserProfile` 解密后存在非空个人 `api_key` 时：
       - `source = "user"`，`api_key = user_api_key`；
       - `base_url = user_base_url or None`（**严禁复用服务端全局 `settings.LLM_BASE_URL`**，防止把用户个人 OpenAI Key 发往服务端私人代理或第三方地址）；
       - `effective_llm_model = user_llm_model or DEFAULT_LLM_MODEL`；
       - `effective_embedding_model = user_embedding_model or DEFAULT_EMBEDDING_MODEL`；
       - `effective_vision_model = user_vision_model or effective_llm_model`。
     - 当未传入 `user` 或用户未保存个人 `api_key` 时：完全沿用既有 `settings.LLM_*` 解析逻辑（`source = "server"` 或 `"none"`）。
   - **全链路透传 `user`**：
     - 更新 `apps/ai/services/rag.py`、`indexer.py`（`index_note` 从 `note.owner` 取 `user`）、`tagging.py`（从 `user` 或 `note.owner` 取 `user`）、`related.py`、`ocr.py`、`apps/ai/signals.py`（`_on_commit_index_active_note` 与 `_on_commit_auto_tag_note` 读取 `note.owner`）及 `apps/ai/views.py`（全部视图向服务层显式传入 `request.user`）。
   - 新增 `test_ai_connection(*, user=None, api_key=None, base_url=None, llm_model=None, clear_api_key=False) -> dict`：
     - 支持保存前直接用临时参数（若 `api_key` 为空且 `clear_api_key=False`，可复用该用户已存或服务端 Key）向 OpenAI 兼容接口发起最小 `chat.completions.create(max_tokens=8, messages=[{"role": "user", "content": "hi"}])` 探针，捕获异常并清理错误文本，确保**绝对不会在 `detail` 中回显明文 `api_key`**。

---

### R2：后端 AI 配置读写与测试接口

在 `backend/apps/ai/{serializers,views,urls}.py` 中实现以下接口（符合 `docs/API_CONTRACTS.md`）：
1. `GET /api/ai/config/`（JWT）：返回当前登录用户个人配置及有效配置快照（永不返回明文 Key）。
2. `PUT /api/ai/config/`（JWT）：校验与更新当前用户 `UserProfile` 中的加密密钥及模型字段：
   - `api_key` 传入非空字符串时加密覆盖保存；不传或传纯空白字符串时不改动原有个人密钥；
   - `clear_api_key: true` 时清空已存个人密钥；
   - `base_url` 非空时校验仅允许 `http://` 或 `https://` 且带合法主机名，否则返回 `400`。
   - 更新后返回最新脱敏快照，并在需要时同步安全触发无害响应。
3. `POST /api/ai/config/test/`（JWT）：按契约返回 `200 OK` `{ok, model, latency_ms, detail}`（未提供有效 Key 时返回 `{ok: false, model: "", latency_ms: 0, detail: "请先输入或配置有效的 API Key"}`）。
4. `GET /api/ai/status/`（JWT）：传入 `user=request.user` 动态返回 `configured`、`llm_model`、`embedding_model`、`base_url_configured`、`message`、`source`、`has_user_api_key` 与 `index_stats`。
5. 注意：`GET /api/health/`（`AllowAny` 匿名接口）保持检查服务端全局环境（无登录用户上下文），不要在 `/api/health/` 泄露个人用户密钥状态。

---

### R3：前端可视化配置组件与全站实时联动

1. **API 与状态中心（`frontend/src/api/ai.ts`、`frontend/src/stores/app.ts`、`frontend/src/stores/auth.ts`）**：
   - `src/api/ai.ts` 新增 `AiConfigResponse`、`AiConfigUpdatePayload`、`AiConfigTestPayload`、`AiConfigTestResponse` 及 `getAiConfig`、`updateAiConfig`、`testAiConfig`，并扩展 `AiStatusResponse`（`source?`、`has_user_api_key?`）。
   - `src/stores/app.ts` 增加 `aiStatus`、`loadAiStatus()`、`resetAiStatus()` 与计算属性 `aiConfigured`：
     - 若已加载登录用户的 `aiStatus`，以 `aiStatus.configured` 为准；否则兜底 `health?.ai_configured === true`。
   - 登录成功/初始化已登录状态时联动 `appStore.loadAiStatus()`，退出登录时调用 `appStore.resetAiStatus()` 避免状态串号。

2. **全局配置弹窗组件 `frontend/src/components/workbench/AiConfigDialog.vue`（新增）**：
   - 保持项目柔和圆弧弹窗风格，PC 与手机窄屏（`width` 自适应 `min(540px, 92vw)`）均美观易用；
   - **快捷服务商预设**：提供一键填入常用配置胶囊（`OpenAI 官方`、`DeepSeek`、`通义千问 (兼容)`、`自定义中转`），点击只填入 `Base URL` 与推荐模型默认值，绝不清空已输入的 `API Key`；
   - **`API Key` 输入区**：密码框支持小眼睛切换明文显示，已配置个人密钥时显示脱敏标签（如 `当前已保存：sk-****1234`）并提供「清空个人密钥」开关/按钮；
   - **可选参数区**：`Base URL`、`对话模型（LLM Model）`、`向量模型（Embedding Model）`、`视觉模型（Vision Model，留空复用对话模型）`；
   - **底部操作**：提供「**测试连接**」按钮（实时显示测试成功耗时或友好诊断提示）与「**保存配置**」按钮；保存成功自动刷新 `appStore.loadAiStatus()` 并 emit `saved` 事件。

3. **页面接入与实时联动**：
   - **`frontend/src/views/AIChatView.vue`**：
     - 在「AI 问答服务未配置」卡片上增加醒目的主按钮 **「配置 API 密钥」**（同时更新卡片引导文案，告知用户既可直接点击填写个人密钥，也可配置服务端环境变量）；
     - 顶部工具栏（无论是否已配置）增加「AI 设置」按钮（带当前来源标签如「个人密钥已启用」/「系统配置」/「无 AI 降级模式」），方便随时修改或切换；
     - 保存配置后立即刷新 `aiStatus` 与 `appStore.loadAiStatus()`，当场解锁问答界面！
   - **`frontend/src/views/ProfileView.vue`**：
     - 新增「AI 模型与 API 密钥」卡片，展示当前状态（已配置脱敏 Key / 使用系统全局 / 未配置）、模型摘要，点击「配置 / 修改密钥」打开 `AiConfigDialog`；
     - 顺手将“M8 接入 AI 后生效”的旧提示文字改为“配置个人或全局 AI 密钥后生效”。
   - **`frontend/src/views/HomeView.vue` & `frontend/src/components/workbench/NoteEditorPanel.vue`**：
     - 将 AI 功能显隐判定统一从 `appStore.health?.ai_configured` 升级为 `appStore.aiConfigured`（保持初始挂载时拉取 `loadAiStatus()`），确保用户在 AI 问答或个人中心配置好密钥返回工作台后，「AI 建议标签」「后台索引状态」「拍照识图 AI 高精度重识」立即同步可用。

---

### R4：测试、双端浏览器实测与洁净收尾

1. **后端新增测试 `backend/tests/test_ai_user_config.py`**：
   - 加解密往返、空值处理、密文防篡改校验、脱敏格式；
   - 未登录访问 `/api/ai/config/` 与 `/api/ai/config/test/` 拦截 `401`；
   - 多用户隔离：用户 A 保存个人 Key 后 `GET /api/ai/status/` 与 `GET /api/ai/config/` 显示 `configured=True, source="user"`，用户 B 仍为 `configured=False, source="none"`；
   - 防泄漏与优先级：用户 A 保存个人 Key 且不填 `base_url` 时，即使全局配置有 `LLM_BASE_URL`，也不把用户 Key 发往服务端私人 `LLM_BASE_URL`；
   - 非法 `base_url` 校验（如 `ftp://`、`javascript:` 返回 `400`）；
   - `clear_api_key=true` 清空个人密钥后立即恢复无 Key 降级（或回落服务端 Key）；
   - `POST /api/ai/config/test/`（Mock OpenAI 成功返回耗时，Mock 异常带敏感字符串时错误信息脱敏不回显 Key）；
   - 保存个人 Key 后实际调用 `POST /api/notes/{id}/suggest-tags/`、`POST /api/ai/ask/`（Mock OpenAI 客户端）成功；
   - `drf-spectacular` Schema 零警告；
   - `accounts` Admin 表单页不暴露 `llm_api_key_encrypted`。
2. **全量验证**：
   - `backend\.venv\Scripts\python.exe manage.py check`
   - `backend\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run`
   - `backend\.venv\Scripts\python.exe -m pytest -v`（107 项既有 + 新增测试全部通过）
   - `cd frontend && npm run type-check && npm run build`
3. **双端浏览器 E2E 实测（桌面 1280×800 + 手机 375×812）**：
   - 登录演示账号进入 AI 问答页，确认空状态「配置 API 密钥」按钮可见 → 点击弹窗填写模拟 Key + 选择 DeepSeek 预设 + 测试/保存 → 页面实时刷新解锁 AI 问答输入区；
   - 前往个人中心确认「AI 模型与 API 密钥」显示脱敏 Key → 清空个人密钥 → 返回 AI 问答页确认立即恢复为未配置降级状态；
   - 全程控制台零未捕获异常与 500 报错；
   - 结束后清理测试进程、还原 `backend/db.sqlite3` 至测试前基线 SHA-256（保留用户的 `admin` 账号），无临时文件/媒体/ChromaDB 残留。

---

## 三、文件操作边界

- **允许修改**：
  - `backend/apps/accounts/{models,admin}.py`
  - `backend/apps/ai/{serializers,views,urls,signals}.py`
  - `backend/apps/ai/services/{client,rag,indexer,tagging,related,ocr}.py`
  - `frontend/src/api/ai.ts`、`frontend/src/stores/{app,auth}.ts`
  - `frontend/src/views/{AIChatView,ProfileView,HomeView}.vue`、`frontend/src/components/workbench/NoteEditorPanel.vue`
- **允许新增**：
  - `backend/apps/accounts/crypto.py`、`backend/apps/accounts/migrations/0002_userprofile_ai_config.py`
  - `backend/tests/test_ai_user_config.py`
  - `frontend/src/components/workbench/AiConfigDialog.vue`
- **严禁修改**：其他模块业务模型、迁移、视图与测试文件、`deploy/`、`docs/`（除主控事先提交的基线外）与 `backend/requirements/`；严禁执行 `git commit`。
