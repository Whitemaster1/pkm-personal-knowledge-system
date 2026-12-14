<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ArrowLeft, Clock, Folder, Printer, WarningFilled } from "@element-plus/icons-vue";
import { MdPreview } from "md-editor-v3";
import {
  extractApiError,
  fetchNoteDetailApi,
  formatDateTime,
  type NoteDetail,
} from "@/api/notes";
import { sanitizeWikiLinks } from "@/components/workbench/wikiLinkSanitizer";

const INT64_MAX = 9223372036854775807n;

const route = useRoute();
const router = useRouter();

const loading = ref(true);
const note = ref<NoteDetail | null>(null);
const errorMessage = ref<string | null>(null);

let detailSeq = 0;

function parseValidNoteId(rawParam: unknown): number | null {
  const raw = String(rawParam ?? "").trim();
  if (!/^[1-9]\d*$/.test(raw)) {
    return null;
  }
  try {
    const big = BigInt(raw);
    if (big <= 0n || big > INT64_MAX) {
      return null;
    }
    const num = Number(raw);
    if (!Number.isSafeInteger(num)) {
      return null;
    }
    return num;
  } catch {
    return null;
  }
}

const noteId = computed(() => parseValidNoteId(route.params.id));

async function loadNoteForPrint(): Promise<void> {
  const id = noteId.value;
  if (id === null) {
    loading.value = false;
    note.value = null;
    errorMessage.value = "无效的笔记编号，无法加载打印内容。";
    return;
  }

  const seq = ++detailSeq;
  loading.value = true;
  errorMessage.value = null;
  try {
    const detail = await fetchNoteDetailApi(id);
    if (seq !== detailSeq) return;
    note.value = detail;
    document.title = `${detail.title || "无标题笔记"} - 打印预览 - PKM`;
  } catch (err: unknown) {
    if (seq !== detailSeq) return;
    note.value = null;
    errorMessage.value = extractApiError(err, "该笔记不存在、已被删除或无权访问。");
  } finally {
    if (seq === detailSeq) {
      loading.value = false;
    }
  }
}

function handleBackToWorkbench(): void {
  void router.push("/");
}

function handlePrint(): void {
  window.print();
}

watch(
  () => route.params.id,
  () => {
    void loadNoteForPrint();
  },
  { immediate: true },
);
</script>

<template>
  <div class="print-page">
    <!-- 打印时自动隐藏的顶部操作栏 -->
    <header class="print-toolbar no-print">
      <div class="toolbar-inner">
        <el-button :icon="ArrowLeft" plain @click="handleBackToWorkbench">
          返回工作台
        </el-button>

        <div class="toolbar-right">
          <span class="toolbar-tip">建议使用浏览器打印窗口中的「另存为 PDF」</span>
          <el-button
            type="primary"
            :icon="Printer"
            :disabled="loading || !note"
            @click="handlePrint"
          >
            打印 / 另存为 PDF
          </el-button>
        </div>
      </div>
    </header>

    <main class="print-container">
      <div v-if="loading" class="print-sheet state-sheet">
        <el-skeleton :rows="10" animated />
      </div>

      <div v-else-if="errorMessage || !note" class="print-sheet state-sheet is-error">
        <el-icon class="error-icon"><WarningFilled /></el-icon>
        <h1 class="error-title">无法加载打印内容</h1>
        <p class="error-desc">{{ errorMessage || "未找到目标笔记。" }}</p>
        <div class="error-actions no-print">
          <el-button type="primary" plain @click="handleBackToWorkbench">
            返回工作台
          </el-button>
          <el-button v-if="noteId !== null" @click="loadNoteForPrint">
            重新加载
          </el-button>
        </div>
      </div>

      <article v-else class="print-sheet">
        <header class="print-doc-header">
          <h1 class="print-doc-title">{{ note.title || "无标题笔记" }}</h1>

          <div class="print-doc-meta">
            <span class="meta-chip is-category">
              <el-icon><Folder /></el-icon>
              <span>{{ note.category_detail?.name || "未分类" }}</span>
            </span>

            <span
              v-for="tag in note.tags_detail"
              :key="tag.id"
              class="meta-chip is-tag"
            >
              <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
              <span>{{ tag.name }}</span>
            </span>

            <span class="meta-time">
              <el-icon><Clock /></el-icon>
              <span>更新于 {{ formatDateTime(note.updated_at) }}</span>
            </span>
          </div>
        </header>

        <MdPreview
          :model-value="note.content || ''"
          theme="light"
          preview-theme="github"
          :no-mermaid="true"
          :no-echarts="true"
          :sanitize="sanitizeWikiLinks"
          class="print-md-preview"
        />
      </article>
    </main>
  </div>
</template>

<style scoped>
.print-page {
  min-height: 100vh;
  background-color: var(--pkm-bg-list);
  padding-bottom: 48px;
}

.print-toolbar {
  position: sticky;
  top: 0;
  z-index: 20;
  background-color: rgba(253, 253, 252, 0.94);
  backdrop-filter: blur(8px);
  border-bottom: 1px solid var(--pkm-border);
  padding: 10px 20px;
}

.toolbar-inner {
  max-width: 860px;
  margin: 0 auto;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.toolbar-right {
  display: inline-flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.toolbar-tip {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
}

.print-container {
  max-width: 860px;
  margin: 22px auto 0;
  padding: 0 16px;
}

.print-sheet {
  background-color: var(--pkm-bg-paper);
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  box-shadow: var(--pkm-shadow-subtle);
  padding: 40px 48px;
}

.state-sheet.is-error {
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 56px 28px;
}

.error-icon {
  font-size: 36px;
  color: var(--pkm-danger);
}

.error-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 20px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.error-desc {
  margin: 0;
  font-size: 14px;
  color: var(--pkm-ink-secondary);
}

.error-actions {
  display: flex;
  gap: 8px;
  margin-top: 6px;
}

.error-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.print-doc-header {
  padding-bottom: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.print-doc-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 30px;
  font-weight: 700;
  line-height: 1.3;
  color: var(--pkm-ink-primary);
  word-break: break-word;
}

.print-doc-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 10px;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
}

.meta-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
}

.tag-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.meta-time {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  color: var(--pkm-ink-muted);
  font-variant-numeric: tabular-nums;
}

.print-md-preview {
  --md-bk-color: transparent;
  --md-color: var(--pkm-ink-primary);
}

.print-md-preview :deep(.md-editor-preview-wrapper) {
  padding: 0;
}

.print-md-preview :deep(.md-editor-preview) {
  font-size: 15px;
  line-height: 1.8;
  color: var(--pkm-ink-primary);
}

.print-md-preview :deep(pre),
.print-md-preview :deep(table) {
  max-width: 100%;
  overflow-x: auto;
}

.print-md-preview :deep(a) {
  color: var(--pkm-accent);
}

.print-md-preview :deep(.pkm-wiki-link) {
  display: inline;
  padding: 1px 6px;
  margin: 0 1px;
  border: none;
  border-radius: var(--pkm-radius-sm);
  font: inherit;
  line-height: inherit;
  color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
}

@media (max-width: 899px) {
  .print-toolbar {
    padding: 10px 12px;
  }

  .toolbar-tip {
    display: none;
  }

  .print-container {
    margin-top: 12px;
    padding: 0 10px;
  }

  .print-sheet {
    padding: 22px 16px 28px;
    border-radius: var(--pkm-radius-lg);
  }

  .print-doc-title {
    font-size: 24px;
  }
}

@page {
  margin: 14mm 16mm;
}

@media print {
  .no-print {
    display: none !important;
  }

  .print-page {
    padding: 0 !important;
    margin: 0 !important;
    min-height: auto !important;
    background-color: #ffffff !important;
  }

  .print-container {
    max-width: 100% !important;
    margin: 0 !important;
    padding: 0 !important;
  }

  .print-sheet {
    max-width: 100% !important;
    margin: 0 !important;
    padding: 0 !important;
    background-color: #ffffff !important;
    border: none !important;
    border-radius: 0 !important;
    box-shadow: none !important;
  }

  .print-md-preview :deep(pre),
  .print-md-preview :deep(pre code) {
    white-space: pre-wrap !important;
    word-break: break-word !important;
  }

  .print-md-preview :deep(table),
  .print-md-preview :deep(blockquote),
  .print-md-preview :deep(.katex-display),
  .print-md-preview :deep(pre) {
    break-inside: avoid;
    page-break-inside: avoid;
  }

  .print-md-preview :deep(h1),
  .print-md-preview :deep(h2),
  .print-md-preview :deep(h3),
  .print-md-preview :deep(h4) {
    break-after: avoid;
    page-break-after: avoid;
  }
}
</style>
