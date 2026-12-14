<script setup lang="ts">
import { ref, watch } from "vue";
import axios from "axios";
import {
  ArrowDown,
  ArrowRight,
  Check,
  Document,
  Link,
  MagicStick,
  RefreshRight,
} from "@element-plus/icons-vue";
import {
  AiApiError,
  getRelatedNotes,
  type RelatedNoteItem,
  type RelatedStrategy,
} from "@/api/ai";
import { extractApiError } from "@/api/notes";

const props = withDefaults(
  defineProps<{
    noteId: number | null;
    refreshKey?: number;
    draftContent?: string;
  }>(),
  {
    refreshKey: 0,
    draftContent: "",
  },
);

const emit = defineEmits<{
  selectNote: [id: number];
  insertWikiLink: [item: RelatedNoteItem];
}>();

const collapsed = ref(true);
const loading = ref(false);
const errorMessage = ref<string | null>(null);
const strategy = ref<RelatedStrategy | null>(null);
const items = ref<RelatedNoteItem[]>([]);

let fetchSeq = 0;
let lastTargetId: number | null = null;

function stripFencedCodeBlocks(text: string): string {
  const lines = text.split("\n");
  const result: string[] = [];
  let inFence = false;
  let fenceChar = "";
  let fenceLen = 0;

  for (const line of lines) {
    if (!inFence) {
      const match = line.match(/^[ \t]*(`{3,}|~{3,})(.*)$/);
      if (match) {
        const seq = match[1];
        const info = match[2];
        if (!(seq[0] === "`" && info.includes("`"))) {
          inFence = true;
          fenceChar = seq[0];
          fenceLen = seq.length;
          result.push(" ".repeat(line.length));
          continue;
        }
      }
      result.push(line);
    } else {
      const trimmed = line.replace(/^[ \t]+|[ \t]+$/g, "");
      if (
        trimmed.length >= fenceLen &&
        trimmed.split("").every((ch) => ch === fenceChar)
      ) {
        inFence = false;
      }
      result.push(" ".repeat(line.length));
    }
  }
  return result.join("\n");
}

function stripInlineCodeSpans(text: string): string {
  const chunks = text.split(/(\n[ \t]*\n)/);
  const output: string[] = [];

  for (let idx = 0; idx < chunks.length; idx += 1) {
    const chunk = chunks[idx];
    if (idx % 2 === 1) {
      output.push(chunk);
      continue;
    }

    const n = chunk.length;
    let i = 0;
    let buf = "";

    while (i < n) {
      const ch = chunk[i];
      if (ch === "\\" && i + 1 < n) {
        const nxt = chunk[i + 1];
        if (nxt === "\\" || nxt === "`") {
          buf += "  ";
          i += 2;
          continue;
        }
        if (nxt === "[") {
          buf += "\n\n";
          i += 2;
          continue;
        }
      }

      if (ch === "`") {
        let tickLen = 1;
        while (i + tickLen < n && chunk[i + tickLen] === "`") {
          tickLen += 1;
        }

        let j = i + tickLen;
        let closeEnd = -1;
        while (j < n) {
          if (chunk[j] === "`") {
            let runLen = 1;
            while (j + runLen < n && chunk[j + runLen] === "`") {
              runLen += 1;
            }
            if (runLen === tickLen) {
              closeEnd = j + runLen;
              break;
            }
            j += runLen;
          } else {
            j += 1;
          }
        }

        if (closeEnd !== -1) {
          buf += "\n".repeat(closeEnd - i);
          i = closeEnd;
        } else {
          buf += chunk.slice(i, i + tickLen);
          i += tickLen;
        }
        continue;
      }

      buf += ch;
      i += 1;
    }

    output.push(buf);
  }

  return output.join("");
}

function hasWikiLinkInText(content: string, rawTitle: string): boolean {
  const target = rawTitle.trim().toLowerCase();
  if (!target || !content) return false;
  const normalized = content.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const masked = stripInlineCodeSpans(stripFencedCodeBlocks(normalized));
  const regex = /\[\[((?:(?!\[\[|\]\]|\r|\n).)+)\]\]/g;
  let match: RegExpExecArray | null = regex.exec(masked);
  while (match !== null) {
    if (match[1].trim().toLowerCase() === target) {
      return true;
    }
    match = regex.exec(masked);
  }
  return false;
}

function isLinked(item: RelatedNoteItem): boolean {
  return item.already_linked || hasWikiLinkInText(props.draftContent, item.title);
}

function formatScorePercent(score: number): string {
  const clamped = Math.max(0, Math.min(1, Number.isFinite(score) ? score : 0));
  return `${Math.round(clamped * 100)}%`;
}

function resetRelatedPanelState() {
  items.value = [];
  strategy.value = null;
  errorMessage.value = null;
  collapsed.value = true;
}

async function loadRelatedNotes() {
  const targetId = props.noteId;
  const seq = ++fetchSeq;
  const noteChanged = targetId !== lastTargetId;
  lastTargetId = targetId ?? null;

  if (!targetId) {
    resetRelatedPanelState();
    loading.value = false;
    return;
  }

  if (noteChanged) {
    resetRelatedPanelState();
  } else {
    errorMessage.value = null;
  }

  loading.value = true;
  try {
    const res = await getRelatedNotes(targetId, 5);
    if (seq !== fetchSeq || props.noteId !== targetId) return;
    strategy.value = res.strategy;
    items.value = res.items;
  } catch (err: unknown) {
    if (seq !== fetchSeq || props.noteId !== targetId) return;
    const isNotFound =
      (err instanceof AiApiError && err.status === 404) ||
      (axios.isAxiosError(err) && err.response?.status === 404);
    if (isNotFound) {
      items.value = [];
      strategy.value = null;
      errorMessage.value = null;
      return;
    }
    errorMessage.value =
      err instanceof AiApiError ? err.message : extractApiError(err, "加载关联推荐失败");
  } finally {
    if (seq === fetchSeq) {
      loading.value = false;
    }
  }
}

watch(
  () => [props.noteId, props.refreshKey] as const,
  ([nextNoteId], prev) => {
    if (prev && nextNoteId !== prev[0]) {
      resetRelatedPanelState();
    }
    void loadRelatedNotes();
  },
  { immediate: true },
);
</script>

<template>
  <section class="related-panel" aria-label="关联推荐">
    <div class="related-header">
      <button
        type="button"
        class="related-toggle-btn"
        :aria-expanded="!collapsed"
        @click="collapsed = !collapsed"
      >
        <el-icon class="panel-toggle-icon">
          <ArrowRight v-if="collapsed" />
          <ArrowDown v-else />
        </el-icon>
        <el-icon class="panel-brand-icon"><MagicStick /></el-icon>
        <span class="panel-title">关联推荐</span>
        <span class="panel-count-badge">{{ items.length }} 篇</span>
        <span
          v-if="strategy"
          class="strategy-badge"
          :class="strategy === 'hybrid' ? 'is-hybrid' : 'is-fallback'"
        >
          {{ strategy === "hybrid" ? "混合推荐" : "关键词推荐" }}
        </span>
      </button>

      <div class="related-header-right">
        <span v-if="loading" class="panel-loading-hint">匹配中...</span>
        <el-button
          v-else
          link
          size="small"
          class="related-refresh-btn"
          :icon="RefreshRight"
          title="刷新关联推荐"
          aria-label="刷新关联推荐"
          @click="loadRelatedNotes"
        />
      </div>
    </div>

    <div v-if="!collapsed" class="related-content">
      <div v-if="errorMessage" class="panel-error-row">
        <span>{{ errorMessage }}</span>
        <el-button link type="primary" size="small" @click="loadRelatedNotes">重试</el-button>
      </div>

      <div v-else-if="loading && items.length === 0" class="panel-empty-tip">
        正在分析相关笔记...
      </div>

      <div v-else-if="!loading && items.length === 0" class="panel-empty-tip">
        暂无高相关性推荐，补充更多笔记内容后可点击刷新
      </div>

      <div v-else class="related-list">
        <div v-for="item in items" :key="item.note_id" class="related-item">
          <div class="related-item-top">
            <div class="related-item-title-wrap">
              <el-icon class="related-item-icon"><Document /></el-icon>
              <span class="related-item-title" :title="item.title || '无标题笔记'">
                {{ item.title || "无标题笔记" }}
              </span>
            </div>

            <div class="related-item-badges">
              <span
                class="score-badge"
                :title="`匹配得分: ${item.score.toFixed(2)}`"
              >
                相关度 {{ formatScorePercent(item.score) }}
              </span>
              <span v-if="isLinked(item)" class="linked-badge">
                已链接
              </span>
            </div>
          </div>

          <p v-if="item.snippet" class="related-item-snippet">
            {{ item.snippet }}
          </p>

          <div class="related-item-actions">
            <el-button size="small" text @click="emit('selectNote', item.note_id)">
              打开
            </el-button>
            <el-button
              size="small"
              type="primary"
              plain
              :icon="isLinked(item) ? Check : Link"
              :disabled="isLinked(item) || !item.title.trim()"
              @click="emit('insertWikiLink', item)"
            >
              {{ isLinked(item) ? "已链接" : "插入 [[双链]]" }}
            </el-button>
          </div>
        </div>
      </div>
    </div>
  </section>
</template>

<style scoped>
.related-panel {
  flex-shrink: 0;
  margin-top: 8px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  overflow: hidden;
}

.related-header {
  width: 100%;
  min-height: 36px;
  padding: 4px 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.related-header:hover {
  background-color: var(--pkm-hover-bg);
}

.related-toggle-btn {
  flex: 1;
  min-width: 0;
  min-height: 28px;
  height: auto;
  border: none;
  background: transparent;
  padding: 2px 0;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  cursor: pointer;
  color: var(--pkm-ink-primary);
  text-align: left;
}

.panel-toggle-icon {
  font-size: 12px;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.panel-brand-icon {
  font-size: 14px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.panel-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  flex-shrink: 0;
}

.panel-count-badge {
  padding: 1px 7px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.strategy-badge {
  padding: 1px 7px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
  flex-shrink: 0;
}

.strategy-badge.is-hybrid {
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
}

.strategy-badge.is-fallback {
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
}

.related-header-right {
  display: inline-flex;
  align-items: center;
  flex-shrink: 0;
}

.panel-loading-hint {
  font-size: 11px;
  color: var(--pkm-ink-muted);
}

.related-refresh-btn {
  color: var(--pkm-ink-secondary);
  padding: 2px 4px;
}

.related-refresh-btn:hover {
  color: var(--pkm-ink-primary);
}

.related-content {
  max-height: clamp(140px, 22vh, 200px);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 6px 12px 10px;
  border-top: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.panel-error-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  font-size: 12px;
  color: var(--pkm-danger);
  padding: 4px 0;
}

.panel-error-row > span {
  min-width: 0;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.panel-empty-tip {
  padding: 6px 2px 2px;
  font-size: 12px;
  color: var(--pkm-ink-muted);
  line-height: 1.5;
}

.related-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.related-item {
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-elevated);
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.related-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.related-item-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  flex: 1;
}

.related-item-icon {
  font-size: 13px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.related-item-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.related-item-badges {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-shrink: 0;
}

.score-badge {
  padding: 1px 6px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.linked-badge {
  padding: 1px 6px;
  border-radius: 999px;
  background-color: var(--pkm-success-soft);
  color: var(--pkm-success);
  font-size: 11px;
  font-weight: 500;
}

.related-item-snippet {
  margin: 0;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  line-height: 1.45;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.related-item-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 6px;
}

.related-item-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}
</style>
