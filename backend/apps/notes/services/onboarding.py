"""新用户注册时的《上手指南》笔记初始化服务。"""

from django.db import transaction

from apps.notes.models import Category, Note, Tag, apply_note_content_hash
from apps.notes.services.links import sync_note_links


def create_onboarding_notes(user) -> list[Note]:
    """为新注册用户幂等创建两级示例分类、三个标签与三篇《上手指南》笔记。"""
    if Note.objects.filter(owner=user).exists():
        return []

    with transaction.atomic():
        root_cat, _ = Category.objects.get_or_create(
            owner=user,
            parent=None,
            name="入门指南",
            defaults={"order": 1},
        )
        advanced_cat, _ = Category.objects.get_or_create(
            owner=user,
            parent=root_cat,
            name="语法与进阶",
            defaults={"order": 1},
        )

        tag_guide, _ = Tag.objects.get_or_create(
            owner=user,
            name="上手指南",
            defaults={"color": "#3B82F6"},
        )
        tag_markdown, _ = Tag.objects.get_or_create(
            owner=user,
            name="Markdown",
            defaults={"color": "#10B981"},
        )
        tag_backlink, _ = Tag.objects.get_or_create(
            owner=user,
            name="双链示例",
            defaults={"color": "#8B5CF6"},
        )

        specs = [
            {
                "title": "欢迎使用 PKM 个人知识库",
                "category": root_cat,
                "tags": [tag_guide],
                "is_favorite": True,
                "content": (
                    "# 欢迎使用 PKM 个人知识库\n\n"
                    "这是一个面向个人知识沉淀的双端协同工作台，帮助你随时记录、整理与检索知识。\n\n"
                    "## 核心使用指南\n\n"
                    "- **双端自适应布局**：桌面端采用「分类/标签侧栏 + 笔记列表 + 编辑区」三栏独立滚动布局；"
                    "移动端自动切换为单栏底部导航，随时随地流畅记录。\n"
                    "- **多级分类与多色标签**：左侧支持多级树形分类（最多 10 层）与自定义彩色标签，"
                    "助你建立清晰的信息架构。\n"
                    "- **收藏、软删除与并发保护**：支持星标收藏、安全软删除以及基于乐观锁的多端并发编辑冲突检测，"
                    "避免意外覆盖重要内容。\n\n"
                    "## 下一步探索\n\n"
                    "- 查看 [[Markdown 与公式语法示范]] 了解排版与数学公式写法。\n"
                    "- 查看 [[双向链接与知识图谱预告]] 了解知识网络联动机制。\n"
                ),
            },
            {
                "title": "Markdown 与公式语法示范",
                "category": advanced_cat,
                "tags": [tag_guide, tag_markdown],
                "is_favorite": False,
                "content": (
                    "# Markdown 与公式语法示范\n\n"
                    "本篇示例展示了笔记支持的常用 Markdown 排版与 LaTeX 数学公式写法。\n\n"
                    "## 1. 任务列表与引用\n\n"
                    "- [x] 完成个人知识库账号注册\n"
                    "- [ ] 尝试新建第一篇自定义笔记\n\n"
                    "> 好的笔记系统应当像第二大脑一样，让碎片想法逐渐生长为结构化认知。\n\n"
                    "## 2. 代码块示例\n\n"
                    "```python\n"
                    "def greet(name: str) -> str:\n"
                    "    return f\"Hello, {name}!\"\n"
                    "```\n\n"
                    "## 3. 表格示例\n\n"
                    "| 快捷键 | 功能说明 |\n"
                    "|---|---|\n"
                    "| Ctrl + S | 立即保存当前笔记 |\n\n"
                    "## 4. LaTeX 数学公式\n\n"
                    "行内公式示例：质能方程 $E = mc^2$ 与欧拉恒等式 $e^{i\\pi} + 1 = 0$。\n\n"
                    "块级公式示例（高斯积分）：\n\n"
                    "$$\n"
                    "\\int_{-\\infty}^{+\\infty} e^{-x^2}\\,dx = \\sqrt{\\pi}\n"
                    "$$\n\n"
                    "返回概览请点击：[[欢迎使用 PKM 个人知识库]]。\n"
                ),
            },
            {
                "title": "双向链接与知识图谱预告",
                "category": advanced_cat,
                "tags": [tag_guide, tag_backlink],
                "is_favorite": False,
                "content": (
                    "# 双向链接与知识图谱预告\n\n"
                    "在 PKM 中，你可以使用 `[[笔记标题]]` 语法在不同笔记之间建立双向语义链接，"
                    "将零散的想法编织成互联的知识网络。\n\n"
                    "## 当前连通示例\n\n"
                    "- 概览入口：[[欢迎使用 PKM 个人知识库]]\n"
                    "- 语法参考：[[Markdown 与公式语法示范]]\n\n"
                    "## 后续演进蓝图\n\n"
                    "- **全文搜索与知识图谱（M4）**：自动解析 `[[双链]]` 构建反向链接与可视化图谱。\n"
                    "- **回收站与版本回溯（M5）**：支持误删笔记恢复与历史版本对比回退。\n"
                    "- **AI 知识引擎（M7~M8）**：基于向量检索（RAG）实现知识库问答、智能打标与拍照公式识别。\n"
                ),
            },
        ]

        created_notes: list[Note] = []
        for item in specs:
            note = Note(
                owner=user,
                category=item["category"],
                title=item["title"],
                content=item["content"],
                is_favorite=item["is_favorite"],
            )
            apply_note_content_hash(note, force=True)
            note.save()
            note.tags.set(item["tags"])
            created_notes.append(note)

        # 三篇引导笔记全部落库后再统一同步双链，保证互相引用一次解析命中
        for note in created_notes:
            sync_note_links(note)

    return created_notes
