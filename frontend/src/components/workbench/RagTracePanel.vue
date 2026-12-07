<script setup lang="ts">
import { computed, ref } from "vue";
import { ArrowDown, ArrowRight, Document, Search } from "@element-plus/icons-vue";
import type { AiTraceEvent } from "@/api/ai";
import { useTaxonomyStore } from "@/stores/taxonomy";

const props = withDefaults(
  defineProps<{
    trace: AiTraceEvent | null;
    streaming?: boolean;
    defaultExpanded?: boolean;
  }>(),
  {
    streaming: false,
    defaultExpanded: false,
  },
);

const emit = defineEmits<{
  openNote: [noteId: number];
}>();

const taxonomyStore = useTaxonomyStore();
const expanded = ref(props.defaultExpanded);

const chunks = computed(() => props.trace?.chunks ?? []);

const summaryBadge = computed(() => {
  if (!props.trace) return "";
  return `命中 ${chunks.value.length} 段 · ${props.trace.retrieval_ms} ms`;
});

const scopeSummary = computed(() => {
  const scope = props.trace?.scope;
  if (!scope) return "范围：全部笔记";

  const parts: string[] = [];
  if (scope.category === "unclassified") {
    parts.push("分类：未分类");
  } else if (typeof scope.category === "number") {
    const catName = taxonomyStore.getCategoryName(scope.category);
    parts.push(`分类：${catName}${scope.include_children ? "（含子分类）" : ""}`);
  } else {
    parts.push("分类：全部分类");
  }

  if (Array.isArray(scope.tags) && scope.tags.length > 0) {
    const tagNames = scope.tags.map((id) => taxonomyStore.tagMap.get(id)?.name ?? `标签 #${id}`);
    parts.push(`标签：${tagNames.join("、")}`);
  }

  parts.push(`Top ${scope.top_k ?? 5}`);
  return parts.join(" · ");
});

function formatRank(rank: number | null): string {
  return rank !== null ? `#${rank}` : "未命中";
}

function formatScore(score: number): string {
  return Number.isFinite(score) ? score.toFixed(4) : "—";
}
</script>

<template>
  <section v-if="trace" class="rag-trace-panel" aria-label="检索过程详情">
    <button
      type="button"
      class="rag-trace-header"
      :aria-expanded="expanded"
      @click="expanded = !expanded"
    >
      <div class="rag-trace-header-left">
        <el-icon class="panel-toggle-icon">
          <ArrowDown v-if="expanded" />
          <ArrowRight v-else />
        </el-icon>
        <el-icon class="panel-brand-icon"><Search /></el-icon>
        <span class="panel-title">查看检索过程</span>
        <span class="panel-count-badge">{{ summaryBadge }}</span>
      </div>

      <span v-if="streaming" class="panel-streaming-hint">检索已就绪</span>
    </button>

    <div v-if="expanded" class="rag-trace-content">
      <div class="trace-scope-row">
        <span class="trace-scope-text">{{ scopeSummary }}</span>
      </div>

      <div v-if="chunks.length === 0" class="trace-empty-tip">
        当前检索范围内未命中匹配的笔记片段，回答仅基于通用上下文生成。
      </div>

      <div v-else class="trace-chunk-list">
        <article
          v-for="chunk in chunks"
          :key="`${chunk.citation_index}-${chunk.note_id}-${chunk.section_path}`"
          class="trace-chunk-card"
        >
          <div class="chunk-card-top">
            <span class="chunk-citation-tag">[{{ chunk.citation_index }}]</span>

            <button
              type="button"
              class="chunk-note-btn"
              :title="`打开笔记「${chunk.note_title || '无标题笔记'}」`"
              @click="emit('openNote', chunk.note_id)"
            >
              <el-icon class="chunk-note-icon"><Document /></el-icon>
              <span class="chunk-note-title">{{ chunk.note_title || "无标题笔记" }}</span>
            </button>

            <span v-if="chunk.section_path" class="chunk-section-path" :title="chunk.section_path">
              {{ chunk.section_path }}
            </span>
          </div>

          <div class="chunk-metrics-row">
            <span class="metric-pill" :class="{ 'is-miss': chunk.vector_rank === null }">
              向量排名：<strong>{{ formatRank(chunk.vector_rank) }}</strong>
            </span>
            <span class="metric-pill" :class="{ 'is-miss': chunk.bm25_rank === null }">
              BM25 排名：<strong>{{ formatRank(chunk.bm25_rank) }}</strong>
            </span>
            <span class="metric-pill is-rrf">
              RRF 融合分：<strong>{{ formatScore(chunk.rrf_score) }}</strong>
            </span>
          </div>

          <p class="chunk-snippet">{{ chunk.snippet }}</p>
        </article>
      </div>
    </div>
  </section>
</template>

<style scoped>
.rag-trace-panel {
  margin-top: 10px;
  border-radius: 12px;
  border: 1px solid rgba(55, 53, 47, 0.08);
  background-color: #fafaf9;
  overflow: hidden;
}

.rag-trace-header {
  width: 100%;
  min-height: 36px;
  padding: 6px 12px;
  border: none;
  background: transparent;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  cursor: pointer;
  color: #37352f;
  text-align: left;
}

.rag-trace-header:hover {
  background-color: rgba(55, 53, 47, 0.04);
}

.rag-trace-header-left {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.panel-toggle-icon {
  font-size: 12px;
  color: #8f8e88;
  flex-shrink: 0;
}

.panel-brand-icon {
  font-size: 13px;
  color: #5f5e58;
  flex-shrink: 0;
}

.panel-title {
  font-size: 12px;
  font-weight: 600;
  color: #37352f;
}

.panel-count-badge {
  padding: 1px 8px;
  border-radius: 999px;
  background-color: rgba(55, 53, 47, 0.07);
  font-size: 11px;
  color: #6b6a65;
}

.panel-streaming-hint {
  font-size: 11px;
  color: #2563eb;
  flex-shrink: 0;
}

.rag-trace-content {
  max-height: clamp(200px, 34vh, 360px);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 8px 12px 12px;
  border-top: 1px solid rgba(55, 53, 47, 0.06);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.trace-scope-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 2px 2px 0;
}

.trace-scope-text {
  font-size: 11px;
  line-height: 1.5;
  color: #787774;
}

.trace-empty-tip {
  padding: 6px 2px;
  font-size: 12px;
  color: #8f8e88;
  line-height: 1.5;
}

.trace-chunk-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.trace-chunk-card {
  border: 1px solid rgba(55, 53, 47, 0.08);
  background-color: #ffffff;
  border-radius: 10px;
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 7px;
}

.chunk-card-top {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  min-width: 0;
}

.chunk-citation-tag {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 1px 6px;
  border-radius: 6px;
  background-color: rgba(37, 99, 235, 0.1);
  color: #1d4ed8;
  font-size: 11px;
  font-weight: 600;
  flex-shrink: 0;
}

.chunk-note-btn {
  border: none;
  background: transparent;
  padding: 2px 4px;
  margin: -2px 0;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  color: #1f2329;
  font-size: 13px;
  font-weight: 600;
  cursor: pointer;
  max-width: 100%;
  min-width: 0;
}

.chunk-note-btn:hover {
  background-color: rgba(37, 99, 235, 0.08);
  color: #1d4ed8;
}

.chunk-note-icon {
  font-size: 13px;
  color: #787774;
  flex-shrink: 0;
}

.chunk-note-btn:hover .chunk-note-icon {
  color: #1d4ed8;
}

.chunk-note-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chunk-section-path {
  font-size: 11px;
  color: #787774;
  padding: 1px 7px;
  border-radius: 6px;
  background-color: #f4f4f2;
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.chunk-metrics-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.metric-pill {
  display: inline-flex;
  align-items: center;
  gap: 2px;
  padding: 2px 8px;
  border-radius: 999px;
  background-color: rgba(55, 53, 47, 0.05);
  font-size: 11px;
  color: #5f5e58;
}

.metric-pill strong {
  font-weight: 600;
  color: #1f2329;
}

.metric-pill.is-miss {
  color: #9b9a97;
}

.metric-pill.is-miss strong {
  font-weight: 500;
  color: #8f8e88;
}

.metric-pill.is-rrf {
  background-color: rgba(16, 185, 129, 0.08);
  color: #047857;
}

.metric-pill.is-rrf strong {
  color: #065f46;
}

.chunk-snippet {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: #4b5563;
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
