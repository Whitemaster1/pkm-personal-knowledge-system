<script setup lang="ts">
import { computed } from "vue";
import { Plus, Star, StarFilled } from "@element-plus/icons-vue";
import {
  formatDateTime,
  getIndexStatusMeta,
  NOTE_ORDERING_OPTIONS,
  type NoteOrdering,
} from "@/api/notes";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

defineProps<{
  showAiStatus: boolean;
}>();

const emit = defineEmits<{
  selectNote: [id: number];
  createNote: [];
}>();

const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

const filterLabel = computed(() => {
  switch (notesStore.filterMode) {
    case "favorite":
      return "我的收藏";
    case "unclassified":
      return "未分类";
    case "category":
      return `分类：${taxonomyStore.getCategoryName(notesStore.selectedCategoryId)}`;
    case "tag": {
      const tag =
        notesStore.selectedTagId !== null
          ? taxonomyStore.tagMap.get(notesStore.selectedTagId)
          : undefined;
      return tag ? `标签：${tag.name}` : "标签筛选";
    }
    default:
      return "全部笔记";
  }
});

const includeChildrenModel = computed({
  get: () => notesStore.includeChildren,
  set: (val: boolean) => {
    void notesStore.setIncludeChildren(val);
  },
});

const orderingModel = computed({
  get: () => notesStore.ordering,
  set: (val: NoteOrdering) => {
    void notesStore.setOrdering(val);
  },
});

function handlePageChange(nextPage: number) {
  void notesStore.setPage(nextPage);
}

function handleSizeChange(nextSize: number) {
  void notesStore.setPageSize(nextSize);
}
</script>

<template>
  <div class="note-list-panel">
    <div class="list-toolbar">
      <div class="toolbar-row">
        <div class="filter-chip-group">
          <el-tag type="info" effect="plain" size="small" class="filter-chip">
            {{ filterLabel }}
          </el-tag>
          <el-button
            v-if="notesStore.filterMode !== 'all'"
            link
            type="primary"
            size="small"
            @click="notesStore.resetFilter()"
          >
            重置
          </el-button>
        </div>

        <el-button
          type="primary"
          size="small"
          :icon="Plus"
          :loading="notesStore.creating"
          @click="emit('createNote')"
        >
          新建笔记
        </el-button>
      </div>

      <div class="toolbar-row toolbar-sub">
        <el-switch
          v-if="notesStore.filterMode === 'category'"
          v-model="includeChildrenModel"
          size="small"
          active-text="包含子分类"
        />

        <el-select
          v-model="orderingModel"
          size="small"
          aria-label="排序方式"
          class="ordering-select"
        >
          <el-option
            v-for="opt in NOTE_ORDERING_OPTIONS"
            :key="opt.value"
            :label="opt.label"
            :value="opt.value"
          />
        </el-select>
      </div>
    </div>

    <div v-loading="notesStore.listLoading" class="list-scroll">
      <el-empty
        v-if="!notesStore.listLoading && notesStore.notes.length === 0"
        description="当前视图暂无笔记"
        :image-size="64"
      >
        <el-button type="primary" size="small" :icon="Plus" @click="emit('createNote')">
          新建笔记
        </el-button>
      </el-empty>

      <div v-else class="note-cards">
        <div
          v-for="note in notesStore.notes"
          :key="note.id"
          class="note-card"
          :class="{ 'is-active': notesStore.activeNote?.id === note.id }"
          @click="emit('selectNote', note.id)"
        >
          <div class="note-card-header">
            <div class="note-card-title" :title="note.title">
              {{ note.title || "无标题笔记" }}
            </div>
            <button
              type="button"
              class="fav-icon-btn"
              :class="{ 'is-fav': note.is_favorite }"
              :title="note.is_favorite ? '取消收藏' : '收藏笔记'"
              @click.stop="notesStore.toggleFavorite(note.id)"
            >
              <el-icon>
                <StarFilled v-if="note.is_favorite" />
                <Star v-else />
              </el-icon>
            </button>
          </div>

          <p class="note-card-excerpt">
            {{ note.excerpt || "（空白笔记）" }}
          </p>

          <div class="note-card-meta">
            <span class="meta-cat">
              {{ note.category_detail?.name ?? "未分类" }}
            </span>

            <span
              v-for="tag in note.tags_detail"
              :key="tag.id"
              class="meta-tag"
            >
              <i class="tag-dot" :style="{ backgroundColor: tag.color }" />
              <span>{{ tag.name }}</span>
            </span>

            <el-tag
              v-if="showAiStatus"
              size="small"
              :type="getIndexStatusMeta(note.index_status).tagType"
            >
              {{ getIndexStatusMeta(note.index_status).label }}
            </el-tag>

            <span class="meta-time">{{ formatDateTime(note.updated_at) }}</span>
          </div>
        </div>
      </div>
    </div>

    <div v-if="notesStore.total > 0" class="list-pagination">
      <el-pagination
        :current-page="notesStore.page"
        :page-size="notesStore.pageSize"
        :total="notesStore.total"
        :page-sizes="[10, 20, 50]"
        :pager-count="5"
        size="small"
        background
        layout="total, sizes, prev, pager, next"
        @current-change="handlePageChange"
        @size-change="handleSizeChange"
      />
    </div>
  </div>
</template>

<style scoped>
.note-list-panel {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.list-toolbar {
  flex-shrink: 0;
  padding: 10px 12px;
  background-color: #ffffff;
  border-bottom: 1px solid #e5e7eb;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.toolbar-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.toolbar-sub {
  min-height: 24px;
}

.filter-chip-group {
  display: flex;
  align-items: center;
  gap: 4px;
  min-width: 0;
  flex: 1;
}

.filter-chip {
  max-width: 100%;
  overflow: hidden;
  text-overflow: ellipsis;
}

.ordering-select {
  width: 120px;
  margin-left: auto;
}

.list-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 8px;
}

.note-cards {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.note-card {
  padding: 10px 12px;
  border-radius: 8px;
  border: 1px solid #e5e7eb;
  background-color: #ffffff;
  cursor: pointer;
  transition: border-color 0.15s, background-color 0.15s, box-shadow 0.15s;
}

.note-card:hover {
  border-color: #93c5fd;
}

.note-card.is-active {
  border-color: #2563eb;
  background-color: #eff6ff;
  box-shadow: 0 0 0 1px rgba(37, 99, 235, 0.12);
}

.note-card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 8px;
}

.note-card-title {
  font-size: 14px;
  font-weight: 600;
  color: #111827;
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1;
  min-width: 0;
}

.fav-icon-btn {
  border: none;
  background: transparent;
  padding: 2px;
  color: #9ca3af;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  font-size: 16px;
}

.fav-icon-btn:hover,
.fav-icon-btn.is-fav {
  color: #f59e0b;
}

.note-card-excerpt {
  margin: 6px 0 8px;
  font-size: 12px;
  line-height: 1.5;
  color: #6b7280;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

.note-card-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: #6b7280;
}

.meta-cat {
  padding: 1px 6px;
  border-radius: 4px;
  background-color: #f3f4f6;
  color: #374151;
}

.meta-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 6px;
  border-radius: 4px;
  background-color: #f9fafb;
  border: 1px solid #e5e7eb;
  color: #374151;
}

.tag-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.meta-time {
  margin-left: auto;
  color: #9ca3af;
}

.list-pagination {
  flex-shrink: 0;
  padding: 8px;
  background-color: #ffffff;
  border-top: 1px solid #e5e7eb;
  display: flex;
  justify-content: center;
}

.list-pagination :deep(.el-pagination) {
  flex-wrap: wrap;
  justify-content: center;
  gap: 4px;
}
</style>
