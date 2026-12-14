<script setup lang="ts">
import { computed } from "vue";
import { Expand, Loading, Menu, Plus, Star, StarFilled } from "@element-plus/icons-vue";
import {
  formatDateTime,
  getIndexStatusMeta,
  NOTE_ORDERING_OPTIONS,
  type NoteOrdering,
} from "@/api/notes";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

withDefaults(
  defineProps<{
    showAiStatus: boolean;
    isMobile?: boolean;
    sidebarCollapsed?: boolean;
  }>(),
  {
    isMobile: false,
    sidebarCollapsed: false,
  },
);

const emit = defineEmits<{
  selectNote: [id: number];
  createNote: [];
  openMobileDrawer: [];
  expandSidebar: [];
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
        <div class="toolbar-left-group">
          <button
            v-if="isMobile"
            type="button"
            class="list-nav-btn"
            title="打开导航"
            aria-label="打开导航"
            @click="emit('openMobileDrawer')"
          >
            <el-icon><Menu /></el-icon>
          </button>

          <button
            v-else-if="sidebarCollapsed"
            type="button"
            class="list-nav-btn"
            title="展开导航栏"
            aria-label="展开导航栏"
            @click="emit('expandSidebar')"
          >
            <el-icon><Expand /></el-icon>
          </button>

          <h2 class="list-view-title" :title="filterLabel">{{ filterLabel }}</h2>
          <span class="list-count tabular-nums">{{ notesStore.total }}</span>
          <el-button
            v-if="notesStore.filterMode !== 'all'"
            link
            type="primary"
            size="small"
            class="reset-btn"
            @click="notesStore.resetFilter()"
          >
            重置
          </el-button>
        </div>

        <el-button
          type="primary"
          size="small"
          class="create-note-btn"
          :icon="Plus"
          :loading="notesStore.creating"
          @click="emit('createNote')"
        >
          新建
        </el-button>
      </div>

      <div class="toolbar-row toolbar-sub">
        <el-switch
          v-if="notesStore.filterMode === 'category'"
          v-model="includeChildrenModel"
          size="small"
          active-text="含子分类"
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

    <div
      v-loading="notesStore.listLoading && notesStore.notes.length > 0"
      class="list-scroll"
    >
      <div v-if="notesStore.listLoading && notesStore.notes.length === 0" class="list-skeleton">
        <el-skeleton :rows="4" animated />
      </div>

      <div
        v-else-if="notesStore.notes.length === 0 && notesStore.filterMode === 'favorite'"
        class="list-empty-card is-favorite"
      >
        <el-icon class="empty-fav-icon"><Star /></el-icon>
        <p class="empty-card-title">暂无收藏笔记</p>
        <p class="empty-card-desc">
          点击笔记旁的星标按钮，即可将常用文档固定到「我的收藏」
        </p>
        <div class="empty-card-actions">
          <el-button
            type="primary"
            plain
            size="small"
            @click="notesStore.resetFilter()"
          >
            查看全部笔记
          </el-button>
          <el-button
            link
            type="primary"
            size="small"
            :disabled="notesStore.creating"
            @click="emit('createNote')"
          >
            新建收藏
          </el-button>
        </div>
      </div>

      <div v-else-if="notesStore.notes.length === 0" class="list-empty-card">
        <p class="empty-card-title">当前视图暂无笔记</p>
        <p class="empty-card-desc">
          {{ notesStore.filterMode !== 'all' ? "当前筛选条件下暂无匹配文档，可切换视图或新建笔记" : "写下第一篇笔记，开启你的青石书房知识库" }}
        </p>
        <div class="empty-card-actions">
          <el-button
            v-if="notesStore.filterMode !== 'all'"
            plain
            size="small"
            @click="notesStore.resetFilter()"
          >
            查看全部笔记
          </el-button>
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
      </div>

      <div v-else class="note-items" role="list">
        <div
          v-for="note in notesStore.notes"
          :key="note.id"
          role="listitem"
          class="note-item"
          :class="{ 'is-active': notesStore.activeNote?.id === note.id }"
        >
          <button
            type="button"
            class="note-item-main"
            :aria-current="notesStore.activeNote?.id === note.id ? 'true' : undefined"
            @click="emit('selectNote', note.id)"
          >
            <div class="note-item-title-row">
              <span class="note-item-title" :title="note.title || '无标题笔记'">
                {{ note.title || "无标题笔记" }}
              </span>
            </div>

            <p class="note-item-excerpt">
              {{ note.excerpt || "（空白笔记）" }}
            </p>

            <div class="note-item-meta">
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

              <span class="meta-time tabular-nums">{{ formatDateTime(note.updated_at) }}</span>
            </div>
          </button>

          <button
            type="button"
            class="fav-icon-btn"
            :class="{
              'is-fav': note.is_favorite,
              'is-pending': notesStore.isFavoritePending(note.id),
            }"
            :disabled="notesStore.isFavoritePending(note.id)"
            :aria-busy="notesStore.isFavoritePending(note.id)"
            :title="
              notesStore.isFavoritePending(note.id)
                ? '正在同步收藏状态...'
                : note.is_favorite
                  ? '取消收藏'
                  : '收藏笔记'
            "
            :aria-label="note.is_favorite ? '取消收藏' : '收藏笔记'"
            @click.stop="notesStore.toggleFavorite(note.id)"
          >
            <el-icon :class="{ 'is-loading': notesStore.isFavoritePending(note.id) }">
              <Loading v-if="notesStore.isFavoritePending(note.id)" />
              <StarFilled v-else-if="note.is_favorite" />
              <Star v-else />
            </el-icon>
          </button>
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
  background-color: var(--pkm-bg-list, #F7F8FA);
  color: var(--pkm-ink-primary, #18222F);
}

.list-toolbar {
  flex-shrink: 0;
  padding: 10px 12px;
  background-color: var(--pkm-bg-list, #F7F8FA);
  border-bottom: 1px solid var(--pkm-border);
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

.toolbar-left-group {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.list-nav-btn {
  width: 28px;
  height: 28px;
  border: none;
  background: transparent;
  border-radius: var(--pkm-radius-md);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--pkm-ink-secondary);
  cursor: pointer;
  flex-shrink: 0;
  padding: 0;
}

.list-nav-btn:hover {
  background-color: var(--pkm-hover-bg);
  color: var(--pkm-ink-primary);
}

.list-view-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  min-width: 0;
}

.list-count {
  font-size: 12px;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.reset-btn {
  padding: 0 2px;
  flex-shrink: 0;
}

.create-note-btn {
  flex-shrink: 0;
}

.ordering-select {
  width: 118px;
  margin-left: auto;
}

.list-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 0;
}

.list-skeleton {
  padding: 16px 14px;
}

.list-empty-card {
  margin: 18px 14px;
  padding: 20px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-paper);
  border: 1px dashed var(--pkm-border-strong);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.empty-fav-icon {
  font-size: 22px;
  color: var(--pkm-amber, #B4691E);
}

.empty-card-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.empty-card-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.55;
  color: var(--pkm-ink-secondary);
}

.empty-card-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
  margin-top: 4px;
}

.empty-card-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.note-items {
  display: flex;
  flex-direction: column;
}

.note-item {
  position: relative;
  border-bottom: 1px solid var(--pkm-border);
  border-left: 3px solid transparent;
  transition: background-color 0.15s ease, border-left-color 0.15s ease;
}

.note-item:hover {
  background-color: var(--pkm-hover-bg);
}

.note-item.is-active {
  background-color: var(--pkm-accent-soft);
  border-left-color: var(--pkm-accent);
}

.note-item-main {
  width: 100%;
  border: none;
  background: transparent;
  text-align: left;
  padding: 11px 14px 11px 11px;
  cursor: pointer;
  display: block;
}

.note-item-title-row {
  padding-right: 26px;
  min-width: 0;
}

.note-item-title {
  display: block;
  font-size: 14px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  line-height: 1.4;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.note-item.is-active .note-item-title {
  color: var(--pkm-accent);
}

.fav-icon-btn {
  position: absolute;
  top: 9px;
  right: 10px;
  border: none;
  background: transparent;
  padding: 3px;
  border-radius: var(--pkm-radius-sm);
  color: var(--pkm-ink-muted);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
  opacity: 0;
  transition: opacity 0.15s ease, color 0.15s ease;
}

.note-item:hover .fav-icon-btn,
.note-item:focus-within .fav-icon-btn,
.fav-icon-btn.is-fav,
.fav-icon-btn.is-pending {
  opacity: 1;
}

.fav-icon-btn.is-fav,
.fav-icon-btn:hover:not(:disabled) {
  color: var(--pkm-amber, #B4691E);
}

.fav-icon-btn:disabled {
  cursor: wait;
  opacity: 0.72;
}

.note-item-excerpt {
  margin: 5px 0 8px;
  font-size: 12px;
  line-height: 1.5;
  color: var(--pkm-ink-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

.note-item-meta {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 11px;
  color: var(--pkm-ink-secondary);
}

.meta-cat {
  padding: 1px 6px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-regular);
}

.meta-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 1px 6px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-paper);
  border: 1px solid var(--pkm-border);
  color: var(--pkm-ink-regular);
}

.tag-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
}

.meta-time {
  margin-left: auto;
  color: var(--pkm-ink-muted);
}

.list-pagination {
  flex-shrink: 0;
  padding: 8px;
  background-color: var(--pkm-bg-list, #F7F8FA);
  border-top: 1px solid var(--pkm-border);
  display: flex;
  justify-content: center;
}

.list-pagination :deep(.el-pagination) {
  flex-wrap: wrap;
  justify-content: center;
  gap: 4px;
}

@media (hover: none), (max-width: 899px) {
  .fav-icon-btn {
    opacity: 1;
  }
}
</style>
