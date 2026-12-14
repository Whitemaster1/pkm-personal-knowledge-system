<script setup lang="ts">
import { computed, ref, watch } from "vue";
import axios from "axios";
import { ArrowDown, ArrowRight, Connection, Document, Link, Plus } from "@element-plus/icons-vue";
import {
  extractApiError,
  fetchNoteBacklinksApi,
  formatDateTime,
  type NoteBacklinkItem,
  type NoteOutlinkItem,
} from "@/api/notes";

const props = defineProps<{
  noteId: number | null;
  updatedAt?: string | null;
  refreshKey?: number;
}>();

const emit = defineEmits<{
  selectNote: [id: number];
  createByTitle: [title: string];
}>();

const collapsed = ref(false);
const loading = ref(false);
const errorMessage = ref<string | null>(null);
const backlinks = ref<NoteBacklinkItem[]>([]);
const outlinks = ref<NoteOutlinkItem[]>([]);

let fetchSeq = 0;

const totalCountLabel = computed(
  () => `反链 ${backlinks.value.length} · 出链 ${outlinks.value.length}`,
);

async function loadBacklinks() {
  const targetId = props.noteId;
  const seq = ++fetchSeq;

  if (!targetId) {
    backlinks.value = [];
    outlinks.value = [];
    errorMessage.value = null;
    loading.value = false;
    return;
  }

  loading.value = true;
  errorMessage.value = null;
  try {
    const res = await fetchNoteBacklinksApi(targetId);
    if (seq !== fetchSeq || props.noteId !== targetId) return;
    backlinks.value = res.backlinks;
    outlinks.value = res.outlinks;
  } catch (err: unknown) {
    if (seq !== fetchSeq || props.noteId !== targetId) return;
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      // 笔记可能已被删除，静默置空避免打断编辑流
      backlinks.value = [];
      outlinks.value = [];
      errorMessage.value = null;
      return;
    }
    errorMessage.value = extractApiError(err, "加载反向链接失败");
  } finally {
    if (seq === fetchSeq) {
      loading.value = false;
    }
  }
}

watch(
  () => [props.noteId, props.updatedAt, props.refreshKey] as const,
  () => {
    void loadBacklinks();
  },
  { immediate: true },
);

function handleOutlinkClick(item: NoteOutlinkItem) {
  if (item.exists && item.target_id !== null) {
    emit("selectNote", item.target_id);
  } else {
    emit("createByTitle", item.target_title);
  }
}
</script>

<template>
  <section class="backlinks-panel" aria-label="反向链接与出链">
    <button
      type="button"
      class="backlinks-header"
      :aria-expanded="!collapsed"
      @click="collapsed = !collapsed"
    >
      <div class="backlinks-header-left">
        <el-icon class="panel-toggle-icon">
          <ArrowRight v-if="collapsed" />
          <ArrowDown v-else />
        </el-icon>
        <el-icon class="panel-brand-icon"><Connection /></el-icon>
        <span class="panel-title">反向链接与出链</span>
        <span class="panel-count-badge">{{ totalCountLabel }}</span>
      </div>

      <span v-if="loading" class="panel-loading-hint">同步中...</span>
    </button>

    <div v-if="!collapsed" class="backlinks-content">
      <div v-if="errorMessage" class="panel-error-row">
        <span>{{ errorMessage }}</span>
        <el-button link type="primary" size="small" @click="loadBacklinks">重试</el-button>
      </div>

      <div
        v-else-if="!loading && backlinks.length === 0 && outlinks.length === 0"
        class="panel-empty-tip"
      >
        暂无双向链接记录，在正文输入 <code>[[笔记标题]]</code> 即可建立知识关联
      </div>

      <template v-else>
        <!-- 出链区 -->
        <div v-if="outlinks.length > 0" class="link-group">
          <div class="link-group-title">出链（本文引用）</div>
          <div class="outlink-chips">
            <button
              v-for="item in outlinks"
              :key="item.target_title"
              type="button"
              class="outlink-chip"
              :class="{ 'is-missing': !item.exists }"
              :title="
                item.exists
                  ? `打开「${item.target_title}」`
                  : `「${item.target_title}」尚未创建，点击立即新建并打开`
              "
              @click="handleOutlinkClick(item)"
            >
              <el-icon class="outlink-icon">
                <Link v-if="item.exists" />
                <Plus v-else />
              </el-icon>
              <span class="outlink-title">{{ item.target_title }}</span>
              <span v-if="!item.exists" class="outlink-missing-tag">未创建</span>
            </button>
          </div>
        </div>

        <!-- 反向链接区 -->
        <div v-if="backlinks.length > 0" class="link-group">
          <div class="link-group-title">反向链接（引用本文的笔记）</div>
          <div class="backlink-list">
            <button
              v-for="item in backlinks"
              :key="item.id"
              type="button"
              class="backlink-item"
              @click="emit('selectNote', item.id)"
            >
              <div class="backlink-item-top">
                <span class="backlink-item-title-wrap">
                  <el-icon class="backlink-item-icon"><Document /></el-icon>
                  <span class="backlink-item-title">{{ item.title || "无标题笔记" }}</span>
                </span>
                <span class="backlink-item-time">{{ formatDateTime(item.updated_at) }}</span>
              </div>
              <p v-if="item.excerpt" class="backlink-item-excerpt">
                {{ item.excerpt }}
              </p>
            </button>
          </div>
        </div>
      </template>
    </div>
  </section>
</template>

<style scoped>
.backlinks-panel {
  flex-shrink: 0;
  margin-top: 10px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  overflow: hidden;
}

.backlinks-header {
  width: 100%;
  min-height: 36px;
  height: auto;
  padding: 6px 12px;
  border: none;
  background: transparent;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  cursor: pointer;
  color: var(--pkm-ink-primary);
  text-align: left;
}

.backlinks-header:hover {
  background-color: var(--pkm-hover-bg);
}

.backlinks-header-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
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

.panel-loading-hint {
  font-size: 11px;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.backlinks-content {
  max-height: clamp(140px, 24vh, 220px);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 4px 12px 10px;
  border-top: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 10px;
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

.panel-empty-tip code {
  padding: 1px 5px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
  font-family: var(--pkm-font-mono);
  font-size: 11px;
  color: var(--pkm-ink-primary);
}

.link-group {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.link-group-title {
  font-size: 11px;
  font-weight: 600;
  color: var(--pkm-ink-muted);
}

.outlink-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.outlink-chip {
  border: 1px solid var(--pkm-accent-border);
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  border-radius: var(--pkm-radius-lg);
  padding: 4px 9px;
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
  max-width: 100%;
  min-width: 0;
}

.outlink-chip:hover {
  background-color: rgba(30, 90, 110, 0.14);
  border-color: var(--pkm-accent);
  color: var(--pkm-accent-hover);
}

.outlink-chip.is-missing {
  border-style: dashed;
  border-color: rgba(180, 105, 30, 0.38);
  background-color: var(--pkm-amber-soft);
  color: var(--pkm-amber);
}

.outlink-chip.is-missing:hover {
  background-color: rgba(180, 105, 30, 0.16);
}

.outlink-icon {
  font-size: 12px;
  flex-shrink: 0;
}

.outlink-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.outlink-missing-tag {
  font-size: 10px;
  padding: 0 4px;
  border-radius: var(--pkm-radius-sm);
  background-color: rgba(180, 105, 30, 0.16);
  flex-shrink: 0;
}

.backlink-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.backlink-item {
  width: 100%;
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-elevated);
  border-radius: var(--pkm-radius-lg);
  padding: 8px 10px;
  display: flex;
  flex-direction: column;
  gap: 4px;
  cursor: pointer;
  text-align: left;
}

.backlink-item:hover {
  border-color: var(--pkm-accent-border);
  background-color: var(--pkm-bg-list);
}

.backlink-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.backlink-item-title-wrap {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  flex: 1;
}

.backlink-item-icon {
  font-size: 13px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.backlink-item-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.backlink-item-time {
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.backlink-item-excerpt {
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
</style>
