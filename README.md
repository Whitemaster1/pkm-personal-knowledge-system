# 基于 Django 的个人知识管理系统（PKM）

PC + 手机双端响应式个人知识管理系统（毕业设计 & FDE 工程实践项目）。

## 技术栈

- **后端**：Django 5.2 LTS + Django REST Framework + SimpleJWT + drf-spectacular + django-simpleui
- **AI / RAG（M7~M9 推进）**：OpenAI 兼容接口 + ChromaDB（按 `owner_id` 隔离）+ BM25 混合检索 + `rapidocr-onnxruntime` 混合拍照识图
- **前端**：Vue 3 + TypeScript + Vite + Pinia + Element Plus + `md-editor-v3` (KaTeX) + ECharts
- **部署**：Docker Compose（Nginx + Gunicorn + MySQL / SQLite Lite）

## 快速启动

### 1. 后端（开发模式）

```powershell
cd "d:\antigravity space\pkm\backend"
.\.venv\Scripts\python manage.py migrate
.\.venv\Scripts\python manage.py runserver 0.0.0.0:8000
```

- 健康检查：`http://127.0.0.1:8000/api/health/`
- Swagger API 文档：`http://127.0.0.1:8000/api/docs/`

### 2. 前端（开发模式）

```powershell
cd "d:\antigravity space\pkm\frontend"
npm install
npm run dev
```

访问 `http://127.0.0.1:5173`（Vite 已配置将 `/api` 和 `/media` 代理至 `127.0.0.1:8000`）。

### 3. 运行测试

```powershell
cd "d:\antigravity space\pkm\backend"
.\.venv\Scripts\python -m pytest -v

cd "d:\antigravity space\pkm\frontend"
npm run type-check
npm run build
```

## 目录结构

```text
pkm/
├── backend/         # Django 5.2 + DRF 后端工程
├── frontend/        # Vue 3 + TypeScript 前端工程
├── deploy/          # Docker Compose 多环境部署配置（M9）
├── docs/            # 架构、API 契约、进度看板与论文参考文档
├── TEAM_CHARTER.md  # 团队协作宪章与模块边界规范
└── README.md
```
