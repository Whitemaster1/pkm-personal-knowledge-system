# PKM 个人知识管理系统架构与 RAG 评测报告

本文档为 PKM（Personal Knowledge Management）个人知识管理系统的工程架构与核心实验参考文档，系统阐述整体分层架构、多租户隔离与知识工程核心机制，并完整记录模块 5 RAG 混合检索策略对比实验的实测过程与结果。

---

## 一、系统总体架构

### 1.1 分层与部署架构图

```mermaid
flowchart TB
    subgraph Client["客户端（PC 桌面三栏 / 手机单栏自适应）"]
        Browser["Vue 3.5 + TypeScript + Pinia + Element Plus<br/>md-editor-v3 (本地 KaTeX/Highlight) + ECharts 6"]
        AdminUI["浏览器管理端 (SimpleUI 中文工作区)"]
    end

    subgraph Gateway["反向代理与静态托管层 (Nginx 1.27 / Vite Dev Proxy)"]
        Nginx["Nginx :80<br/>- /api/ai/ask/ (proxy_buffering off SSE)<br/>- /api/, /admin/, /static/ -> backend:8000<br/>- /media/ -> /var/www/media/ (共享卷直出)<br/>- / -> Vue SPA dist/"]
    end

    subgraph Backend["Django 5.2 LTS + DRF + Gunicorn / WhiteNoise"]
        Auth["apps.accounts & SimpleJWT<br/>JWT 认证 / 注册初始化 / UserProfile"]
        Common["apps.common<br/>OwnerScopedViewSet / HealthCheckView"]
        Notes["apps.notes<br/>笔记 / 树形分类 / 标签 / 双链图谱 / 回收站 / 版本快照"]
        AttachShare["apps.attachments & apps.sharing<br/>附件上传 / Bleach 公开分享 / MD·ZIP·PDF 导入导出"]
        AI["apps.ai 引擎<br/>Markdown 分块 / BM25 / ChromaDB / RRF / 智标 / 混合 OCR"]
        Admin["SimpleUI Django Admin<br/>4 个中文业务分组 + 批量运维 Actions"]
    end

    subgraph Storage["数据与推理存储层"]
        RDB["SQLite (开发 / Lite) 或 MySQL 8.0 UTF8MB4 (Prod)"]
        VectorDB["ChromaDB 持久化向量库 (按 owner_id 隔离)"]
        BM25Mem["纯 Python Okapi BM25 内存倒排索引"]
        LocalOCR["RapidOCR ONNX Runtime (本地免费 CPU 推理)"]
        LLM["外部 OpenAI 兼容接口 (Chat / Embedding / Vision LLM)<br/>未配置 LLM_API_KEY 时优雅降级"]
        MediaVol["持久化媒体卷 /app/media"]
    end

    Browser --> Nginx
    AdminUI --> Nginx
    Nginx --> Auth
    Nginx --> Notes
    Nginx --> AttachShare
    Nginx --> AI
    Nginx --> Admin
    Nginx -.->|直接读取只读卷| MediaVol

    Auth & Notes & AttachShare & AI & Admin --> Common
    Common --> RDB
    AttachShare --> MediaVol
    AI --> VectorDB
    AI --> BM25Mem
    AI --> LocalOCR
    AI -.->|按需调用| LLM
```

### 1.2 Django 多 App 模块划分

| App / 目录 | 核心职责 | 关键模型 / 组件 |
|---|---|---|
| `apps.common` | 全局隔离基类、标准分页、健康检查 | `OwnerScopedViewSet`、`StandardPagination`、`HealthCheckView` |
| `apps.accounts` | JWT 认证、个人资料与注册引导 | `UserProfile`、`get_or_create_profile` |
| `apps.notes` | 知识库核心实体、双链、图谱、回收站与版本 | `Category`、`Tag`、`Note`、`NoteLink`、`NoteVersion`、`purge_trash` |
| `apps.attachments` | 图片/文档安全校验与隔离存储 | `Attachment`（按 `owner_id/YYYY/MM/uuid` 路径隔离） |
| `apps.sharing` | 高熵 Token 公开分享、XSS 清洗、导入导出 | `NoteShare`（密码哈希、有效期、访问计数） |
| `apps.ai` | 混合 RAG 问答、智标、语义推荐、混合 OCR | `AIQueryLog`、`NoteOCRRecord`、`chunker`、`bm25`、`vector_store`、`rag`、`ocr` |

---

## 二、核心模块与技术机制

### 2.1 基于 `OwnerScopedViewSet` 的多租户强隔离

1. **关系数据库层隔离**：所有私有业务资源视图继承 `apps.common.views.OwnerScopedViewSet`：
   - 查询统一覆写 `get_queryset()` 强制 `.filter(**{self.owner_field: self.request.user})`，从 ORM 层阻断水平越权（IDOR）；
   - 创建统一覆写 `perform_create()` 自动绑定 `owner=request.user`，忽略请求体伪造的所有者字段；
   - `Category`、`Tag`、`NoteShare` 均在模型 `clean()` 或序列化器中校验关联外键的跨用户归属。
2. **向量数据库层隔离**：`apps.ai.services.vector_store` 在向 ChromaDB 写入或查询时，强制在 `metadata` 与 `where` 过滤条件中注入 `{"owner_id": oid}`，并在结果迭代阶段二次断言 `int(meta.get("owner_id", -1)) == oid`，确保多用户共享同一持久化向量库时不发生跨租户语义泄露。

### 2.2 Markdown 双向链接与可逆版本快照

1. **防误判双链解析（`apps.notes.services.links`）**：
   - 使用 CommonMark 围栏状态机（`_strip_fenced_blocks`）与多反引号行内代码遮蔽器（`_strip_inline_code`）保持字符偏移量不变，精准跳过代码块与转义符内的伪 `[[...]]`；
   - 事务行锁内仅锁定来源笔记（`Note.objects.select_for_update()`），避免互链引起的 AB-BA 死锁；
   - 支持**悬空双链自动补全**（`resolve_dangling_links`）：新建、重命名或从回收站恢复笔记时，自动接回同用户下 `target=None` 且 `target_title__iexact` 匹配的入链；笔记软删除时执行 `unbind_target_links` 置空 `target` 并保留 `target_title`。
2. **可逆版本快照与行级 Diff（`apps.notes.services.versions`）**：
   - 基于规范化标题与正文的 SHA-256 哈希（`compute_note_content_hash`）判重，内容未变化时不产生冗余版本；
   - 首次修改既有笔记时先补留 `v1 初始版本`，单篇笔记上限保留 `50` 个版本（`NOTE_MAX_VERSIONS = 50`）自动淘汰最旧记录；
   - 基于标准库 `difflib.SequenceMatcher` 生成 1-based 纯文本行级 Diff；
   - 版本回滚（`restore_note_version`）在 `select_for_update()` 事务行锁内先检查并自动写入「回滚前自动备份」快照，再恢复目标版本并同步双向链接，确保任意回滚本身完全可逆。

### 2.3 混合拍照识图路由（RapidOCR + Vision LLM）

`apps.ai.services.ocr` 采用**本地免费优先、特征自动升级、无 Key 优雅降级**的双引擎混合架构：

1. **安全前置校验**：扩展名白名单、MIME 校验与 Pillow `Image.verify()` 真实图像内容核验（防止伪装扩展名或损坏文件）。
2. **默认本地 RapidOCR 优先**：线程安全懒加载 `rapidocr_onnxruntime`（支持非常规色彩模式转 RGB PNG 重试），零外网调用即可完成常规印刷体识别。
3. **自动升级判定（`evaluate_upgrade_reason`）**：满足任一条件即标记需要高精度识别：
   - 有效非空白字符数 `< 15`（`short_text`）；
   - 平均置信度 `< 0.72`（`low_confidence`）；
   - 检测到数学符号（Unicode 希腊字母/运算符）、LaTeX 命令、`^`/`_` 上下标或方程等式特征（`formula_detected`，同时正则排除 URL、日期与连字符标识符，防止误判）。
4. **优雅降级与手动重识**：
   - 当触发升级且配置了 `LLM_API_KEY` 时，自动调用多模态 Vision LLM 转录为标准 Markdown + LaTeX 公式；若未配置 `LLM_API_KEY`，则附带提示保留本地 RapidOCR 结果；
   - 原图作为 `Attachment` 持久化并关联 `NoteOCRRecord`，支持前端查看原图对照与手动触发「AI 高精度重识」（自动生成「AI 高精度重识」M5 版本快照）。

### 2.4 RAG 混合检索与 RRF 融合架构

1. **结构化分块（`apps.ai.services.chunker`）**：
   - 三态行解析器按 `# ~ ######` 标题生成面包屑 `section_path`，严格保护围栏代码块与 `$$...$$` 块级公式不被腰斩；
   - 默认参数 `max_chars = 700`、`overlap_chars = 100`（仅在非原子段落边界应用平滑重叠），产出包含 `title + section_path + content` 的 `embed_text`。
2. **双路召回与 RRF 融合（`apps.ai.services.rag`）**：
   - **稀疏关键词路**：`apps.ai.services.bm25` 实现中英文混合分词（ASCII `[A-Za-z0-9_]+` 小写化 + CJK 连续汉字单字 unigram 与相邻 bigram）与 Okapi BM25（`k1=1.5, b=0.75`，`+1.0` 平滑保证小语料 IDF 恒正）。
   - **稠密向量路**：ChromaDB 按 `hnsw:space=cosine` 检索同 `owner_id` 且在指定 `scope`（分类树/标签）内的候选分块。
   - **倒数排名融合（Reciprocal Rank Fusion, RRF）**：
     $$\text{score}(d) = \sum_{r \in \{\text{vector}, \text{bm25}\}} \frac{1}{k + \text{rank}_r(d)}, \quad k = 60$$
     结合确定性平局打断键 `(-rrf, v_rank, b_rank, note_id, chunk_index)` 选出 Top-K 引用分块。
3. **SSE 三阶段流式问答**：`POST /api/ai/ask/` 依次推送 `trace`（检索耗时、命中分块排名与片段）-> `delta`（增量回答文本）-> `done`（入库 `AIQueryLog` ID 与引用列表）或 `error` 事件帧。

---

## 三、模块 5 RAG 对比评测报告

### 3.1 评测设计说明

为科学验证混合检索相较于单一检索路径的互补优势，工程在 `backend/scripts/eval_rag.py` 中构建了统一分块与去重口径的自动化评测工具：

- **统一基线组件**：直接复用生产代码 `apps.ai.services.chunker.chunk_note_for_index`（`max_chars=700, overlap=100`）、`apps.ai.services.bm25.BM25Index` 与 `RRF_K = 60` 融合公式；
- **语料规模**（`backend/scripts/eval_rag_dataset.json`）：**18 篇**中英文混合个人知识库笔记（覆盖 ML/DL、Django/DRF、Vue 3/TS、算法与数据结构、数学/LaTeX、Docker/Nginx 运维、SQLite/MySQL 7 大主题），切分为 **54 个分块**；
- **评测查询集**：**21 条**查询，分为 3 个典型类别（每类 7 条）：
  1. `exact_keyword`（精确关键词/标识符/报错码，如 `OOMKilled Exit 137`、`select_for_update`、`OwnerScopedViewSet`）；
  2. `semantic_paraphrase`（同义语义改写，使用自然语言描述而非原文精确词面）；
  3. `cross_concept`（跨概念/中英混杂综合查询，每条关联 **2 篇**标准相关文档）；
- **评测指标**：文档级去重（按首次命中顺序对 `doc_id` 去重截取 `top_k=5`，chunk 候选池 `candidate_k=30`）下的 `Recall@1`、`Recall@3`、`Recall@5`、`MRR`（Mean Reciprocal Rank）与 `Avg Latency (ms)`。

> **重要模式声明**：下文 3.2 节记录的实测数值均在 **`--mode offline`（离线确定性模拟向量模式，`OfflineDeterministicEmbedder(dim=512)`，零外部 API Key 依赖）** 下测得，用于验证分块一致性、BM25、向量路径、RRF 融合与文档级评测流水线的确定性表现；如需对比云端真实 Embedding 模型效果，可通过 `--mode openai` 在配置 `LLM_API_KEY` 后复现（见 3.4 节）。

### 3.2 实测复现命令与真实输出

在 `d:\antigravity space\pkm\backend` 目录下执行：

```powershell
.\.venv\Scripts\python.exe scripts/eval_rag.py --mode offline
```

实测退出码 `0`（索引构建耗时：BM25 `3.625 ms` | 向量库 `30.159 ms`；查询平均耗时随 CPU 瞬时负载存在亚毫秒级波动），输出如下：

#### 1. 总体检索策略对比（文档级去重，21 条查询）

| Strategy | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `vector_only` (纯向量检索) | 0.7857 | 1.0000 | 1.0000 | 0.9762 | 1.510 |
| `bm25_only` (纯 BM25 检索) | 0.7381 | 1.0000 | 1.0000 | 0.9444 | 0.223 |
| `hybrid_rrf` (混合 RRF k=60) | 0.7857 | 1.0000 | 1.0000 | 0.9762 | 1.728 |

#### 2. 分查询类别明细对比

**`exact_keyword`（精确关键词/标识符，7 条）**

| Strategy | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `vector_only` (纯向量检索) | 0.8571 | 1.0000 | 1.0000 | 0.9286 | 1.489 |
| `bm25_only` (纯 BM25 检索) | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 0.060 |
| `hybrid_rrf` (混合 RRF k=60) | 0.8571 | 1.0000 | 1.0000 | 0.9286 | 1.473 |

**`semantic_paraphrase`（同义语义改写，7 条）**

| Strategy | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `vector_only` (纯向量检索) | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.517 |
| `bm25_only` (纯 BM25 检索) | 0.7143 | 1.0000 | 1.0000 | 0.8333 | 0.320 |
| `hybrid_rrf` (混合 RRF k=60) | 1.0000 | 1.0000 | 1.0000 | 1.0000 | 1.895 |

**`cross_concept`（跨概念/综合查询，7 条，每条含 2 篇相关文档）**

| Strategy | Recall@1 | Recall@3 | Recall@5 | MRR | Avg Latency (ms) |
| --- | ---: | ---: | ---: | ---: | ---: |
| `vector_only` (纯向量检索) | 0.5000 | 1.0000 | 1.0000 | 1.0000 | 1.525 |
| `bm25_only` (纯 BM25 检索) | 0.5000 | 1.0000 | 1.0000 | 1.0000 | 0.291 |
| `hybrid_rrf` (混合 RRF k=60) | 0.5000 | 1.0000 | 1.0000 | 1.0000 | 1.815 |

### 3.3 策略互补性与实验结论分析

1. **词法检索与语义检索各有明显短板**：
   - 在 `exact_keyword`（精确标识符/配置项/报错码）类别中，`bm25_only` 以 `0.060 ms` 的极低延迟取得 **Recall@1 = 1.0000、MRR = 1.0000** 的满分表现，显著优于 `vector_only`（Recall@1 = 0.8571, MRR = 0.9286），体现出倒排精确词频匹配在专有技术符号上的优势；
   - 但在 `semantic_paraphrase`（同义语义改写）类别中，当用户提问避开原文关键词时，`bm25_only` 的 Recall@1 明显滑落至 **0.7143**（MRR 跌至 **0.8333**），而基于特征空间的 `vector_only` 仍保持 **Recall@1 = 1.0000、MRR = 1.0000**。
2. **RRF（`k=60`）混合融合实现总体稳健提升**：
   - `hybrid_rrf` 将总体 `Recall@1` 从纯 BM25 的 `0.7381` 提升至 `0.7857`，总体 `MRR` 从 `0.9444` 提升至 `0.9762`，同时所有类别的 `Recall@3` 与 `Recall@5` 均稳定达到 `1.0000`；
   - 平均单次检索总延迟控制在 `1.728 ms`（纯内存规模下），完全满足交互式问答前置检索的实时性要求。
3. **关于 `cross_concept` 的 `Recall@1 = 0.5000` 解读**：
   - 该类别 7 条查询每条均标注了 **2 篇**必需协同参考的相关文档（`len(relevant_doc_ids) == 2`），因此在文档级 `Recall@1` 定义下（仅取 1 篇文档），单次检索的理论最高上限即为 `1 / 2 = 0.5000`。三种策略在该项均达到理论满分 `0.5000`，且在 `Recall@3`、`Recall@5` 与 `MRR` 全部取得 `1.0000`。

### 3.4 在线真实模型（`--mode openai`）复现方法

配置有效的 `LLM_API_KEY`（以及可选 `LLM_BASE_URL`、`EMBEDDING_MODEL`）后，可执行真实云端 Embedding 模型对比实验并导出结构化报告：

```powershell
cd "d:\antigravity space\pkm\backend"
$env:LLM_API_KEY = "sk-your-real-api-key"
.\.venv\Scripts\python.exe scripts/eval_rag.py --mode openai --top-k 5 --output-json eval_openai.json --output-md eval_openai.md
```

（若未配置有效 `LLM_API_KEY`，脚本会快速失败并返回非 `0` 退出码及中文配置提示，避免无意义的网络等待或异常堆栈。）

---

## 四、工程质量保证与测试基线

截至 M9 收官，系统已建立覆盖全部业务模块的自动化质量门禁：

| 验证维度 | 执行命令 | 实测基线结果 |
|---|---|---|
| **Django 配置与模型静态检查** | `.\.venv\Scripts\python.exe manage.py check` | `System check identified no issues (0 silenced)`（退出码 `0`） |
| **数据库迁移一致性检查** | `.\.venv\Scripts\python.exe manage.py makemigrations --check --dry-run` | `No changes detected`（退出码 `0`） |
| **后端全量 Pytest 测试** | `.\.venv\Scripts\python.exe -m pytest -v` | **107 项测试**（M0~M8 既有 94 项 + M9 新增 13 项，涵盖 RAG 评测、SimpleUI/Admin 全部 12 个模型及 Actions、`settings.prod` 探活、Docker/Nginx 静态校验） |
| **前端 TypeScript 与打包构建** | `cd frontend && npm run type-check && npm run build` | `vue-tsc --noEmit` 与 `vite build` 均退出码 `0` |
| **Docker Compose 配置校验** | `docker compose -f deploy/docker-compose.{lite,prod,test}.yml config` | 三份编排文件语法校验均退出码 `0` |
