# 扩展工单 M11：基于 `frontend-design` 的 PKM 前端视觉与布局重构

> 必读设计技能：`C:\Users\White\.agents\skills\frontend-design\SKILL.md`  
> 关联基准：`TEAM_CHARTER.md`、`docs/API_CONTRACTS.md`、`docs/MODULE_STATUS.md`

---

## 一、设计指导思想与强制要求

执行前必须完整阅读 `C:\Users\White\.agents\skills\frontend-design\SKILL.md`，将 PKM 从“Element Plus 默认亮蓝 + 左侧多盒堆叠卡片”重构为拥有鲜明品牌辨识度的 **「青石书房 / Archival Study」** 现代个人知识库界面。

**去 AI 模板化红线（严禁触犯）**：
- 严禁使用暖米白背景 + 陶土红 `#D97757`（典型的 AI 生成交互色特征）；
- 严禁继续保留 Element Plus 默认亮蓝 `#409EFF` 作为主色调；
- 严禁将左侧栏与正文区切成“千篇一律的灰色阴影圆角白盒子”；
- 严禁使用全大写追踪眉标（ALL-CAPS eyebrow）、多余装饰性编号（`01 / 02`）或花哨的卡片浮起/全页淡入动效；
- 严禁引入任何外部字体 CDN 或新增第三方 npm 包（所有字体栈与图标必须 100% 离线可用）。

---

## 二、详细改造规格

### R1：全局设计令牌与双字体排版系统

涉及文件：`frontend/index.html`、`frontend/src/styles/main.css`（可按需在 `frontend/src/styles/` 拆分设计令牌模块并由 `main.css` 统一引入）

1. **核心 6 枚色彩令牌（同步全局覆写 Element Plus `--el-color-primary` 体系）**：
   - `--pkm-bg-rail: #EEF1F4`（冷雾青灰：左侧导航轨底色）
   - `--pkm-bg-list: #F7F8FA`（极浅岩灰：中栏笔记目录纸面）
   - `--pkm-bg-paper: #FDFDFC`（微润象牙白：右侧写作/阅读正文画布）
   - `--pkm-ink-primary: #18222F`（深靛墨：主标题与正文主色）
   - `--pkm-ink-secondary: #5A6778`（石板灰：元信息、图标与辅助说明）
   - `--pkm-ink-muted: #8692A2`（淡石青灰：时间戳与占位文本）
   - `--pkm-accent: #1E5A6E`（克制深孔雀蓝青：主操作按钮、激活指示条与聚焦框；衍生浅底 `rgba(30, 90, 110, 0.09)` 与悬停 `#164656`）
   - `--pkm-amber: #B4691E`（克制琥珀：仅用于收藏星标与无 AI 降级状态提醒）
   - `--pkm-border: rgba(24, 34, 47, 0.09)`、`--pkm-border-strong: rgba(24, 34, 47, 0.16)`
2. **双字体层级**：
   - `--pkm-font-sans`：清晰中文/西文无衬线栈，界面数字、日期与计数启用 `font-variant-numeric: tabular-nums`；
   - `--pkm-font-serif`：`"Noto Serif SC", "Source Han Serif SC", "Songti SC", "STSong", "SimSun", Georgia, serif`，专门用于文章大标题、登录/注册迎宾主标题及公开分享阅读标题，营造「理性工作台 × 书卷正文」的层次反差；
   - `--pkm-font-mono`：`Consolas` / `Cascadia Code` / 系统等宽栈，用于代码块与行内标识。
3. **可用性与动效规范**：
   - 正文排版最大可读宽度约束在 `72ch` 左右（`< 80ch`）；
   - 保留清晰 `:focus-visible` 键盘焦点环，尊重 `@media (prefers-reduced-motion: reduce)`；
   - 保留独立区块滚轮隔离 `overscroll-behavior: contain` 与 `@media print` 打印导出 PDF 兼容规则。

### R2：桌面三栏书房工作台 & 手机端无缝切换

涉及文件：`frontend/src/layouts/WorkbenchLayout.vue`、`frontend/src/views/HomeView.vue`、`frontend/src/components/workbench/WorkbenchPageShell.vue`、`SidebarNav.vue`、`NoteListPanel.vue`、`NoteEditorPanel.vue`

1. **`WorkbenchLayout.vue` 升级**：
   - 支持双模式（通过 `hasListPane?: boolean` 与 `listCollapsed?: boolean` props，保证 `WorkbenchPageShell.vue` 无需中栏时平滑兼容）：
     - 主工作台 `/`：**三栏书房布局** — 左导航轨（约 `224px`，可折叠） + 中间笔记目录栏（约 `300px`，可折叠） + 右侧沉浸写作画布（`flex: 1`）；
     - 子页面（`/ai`、`/search`、`/graph`、`/trash`、`/shares`）：**两栏布局** — 左导航轨 + 右侧宽裕画布。
   - 去掉外层大灰框包小圆角白框的笨重堆叠，改用三层纸面色差 + `1px` 细边线构建现代书房空间感。
2. **去框化重构 `SidebarNav.vue`**：
   - 彻底去除原先左侧 5 个白底圆角盒子的割裂堆叠；
   - 在通透的 `#EEF1F4` 导航轨内自上而下组织：品牌印记 + 深孔雀青「新建笔记」主按钮 + 快捷视图 + 知识探索入口 + 紧凑分类树与标签（使用留白和极细分割线层次），底部停靠当前账号与服务状态入口；
   - 当主工作台 `/` 启用了独立中栏 `NoteListPanel.vue` 时，左栏不再重复渲染底下拥挤的笔记列表（非首页子页面如需快速切换也可精简或直接点击快捷视图回工作台）。
3. **独立中栏 `NoteListPanel.vue`（工作台 `/` 专属目录栏）**：
   - 顶部紧凑工具条：当前筛选标题 + 重置、排序下拉、计数与新建按钮；
   - 笔记条目采用清晰分隔线列表：左侧 `3px` 深孔雀青选中竖条、清晰标题、两行摘要、更新时间（`tabular-nums`）、琥珀收藏星标与标签色点，支持独立滚动与分页。
4. **沉浸正文画布 `NoteEditorPanel.vue`**：
   - 顶部极简工具条（折叠左侧栏/中栏按钮 + 面包屑 + 保存状态；右侧常用操作与收敛菜单）；
   - 文章大标题使用 `--pkm-font-serif`，元数据栏（分类、标签、AI 建议标签）疏朗干净；
   - `md-editor-v3` 外框、工具栏与预览区色调深度融入 `#FDFDFC` 象牙白画布；
   - 反向链接 `BacklinksPanel.vue`、语义关联推荐 `RelatedNotesPanel.vue`、拍照对照原图与「AI 高精度重识」保持简洁折叠、交互完整。
5. **移动端响应式（`< 900px`）**：
   - 左侧导航仍为流畅抽屉；
   - 主工作台 `/` 下提供清晰的「笔记目录 ↔ 笔记编辑」双态切换（点击目录某篇自动进入编辑，编辑器顶部有显眼「返回列表 / 目录」按钮切回目录），确保 `375×812` 零横向溢出。

### R3：全站子页面与弹窗视觉统一升级

涉及文件：`frontend/src/views/{AIChatView,LoginView,RegisterView,ProfileView,SearchView,GraphView,TrashView,SharesView,SharePublicView}.vue`、`frontend/src/components/workbench/{AiConfigDialog,RagTracePanel,BacklinksPanel,RelatedNotesPanel,PhotoCaptureDialog,ShareNoteDialog,AttachmentDrawer,VersionHistoryDrawer,CategoryFormDialog,TagManagerDialog,SystemStatusDialog}.vue`

1. **`AIChatView.vue`、`RagTracePanel.vue`、`AiConfigDialog.vue`**：
   - 未配置 AI 时的新引导卡片清爽克制、主操作「配置 API 密钥」一目了然；
   - 对话消息流使用克制的书房对话纸面（引用角标 `[1]` 采用孔雀青徽章），保留流式问答、历史记录抽屉与顶部「AI 设置」入口。
2. **`LoginView.vue` & `RegisterView.vue`**：
   - 重构为非对称双栏迎宾布局：左侧深青石底色配品牌理念与衬线大标题，右侧象牙白表单区；手机端自动折叠为单栏。
3. **其余视图与弹窗**：
   - `SearchView.vue`、`TrashView.vue`、`SharesView.vue`、`ProfileView.vue`、`SharePublicView.vue` 统一切换为新色板与去模板化卡片尺度；
   - `GraphView.vue` 更新 ECharts 节点/连线色板为青石/孔雀青/琥珀和谐配色；
   - 全部 Dialog / Drawer 统一圆角、间距与 Element Plus 覆写样式；
   - `PrintNoteView.vue` 保持打印样式完整不被破坏。

---

## 三、文件操作边界（严格执行）

- **允许修改**：`frontend/index.html`、`frontend/src/styles/main.css`（及可选 `frontend/src/styles/*.css`）、`frontend/src/layouts/WorkbenchLayout.vue`、`frontend/src/components/workbench/*.vue`、`frontend/src/views/*.vue`
- **严禁修改**：`backend/` 全部文件、`frontend/package.json`、`frontend/package-lock.json`、`frontend/src/api/*`、`frontend/src/stores/*`、`frontend/src/router/*`、`deploy/`、`docs/`、`TEAM_CHARTER.md`
- **严禁执行 `git commit`**，所有改动保留在工作区供主管验收。

---

## 四、强制验收与视觉审查清单

1. `cd frontend && npm run type-check && npm run build` 退出码 `0`（0 TS 错误、0 外部字体 CDN）；
2. `backend\.venv\Scripts\python.exe -m pytest -v` 保持 **127/127 全过**；
3. **真实浏览器双端截图视觉自审 + 功能回归**（隔离测试数据库或事后还原 `backend/db.sqlite3` 至基线 SHA-256 `6ECC397BA3D53FE6309C3AF325EDC044F22A455F6EDC0A1AF867DAE514220EC5`）：
   - 桌面端（`1280×800`）与手机端（`375×812`）实测并截取实际渲染截图，**逐张人工审阅**以下页面：`LoginView`、`/` 三栏主工作台（含折叠/切换、Markdown 预览）、`AIChatView`（含未配置卡片 + `AiConfigDialog` 弹窗）、`SearchView` / `GraphView` / `ProfileView`；
   - 若发现任何文字截断、重叠、对比度不足、横向溢出（`scrollWidth > innerWidth`）、默认亮蓝残留或布局错位，必须修复后重截重审；
4. 清理全部临时截图、临时探针与后台测试进程，释放 `8000` / `5173` 端口，经独立 `teamwork_victory_auditor` 复跑验证并确认 `VICTORY CONFIRMED` 后交付。
