<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { ElMessageBox } from "element-plus";
import {
  Check,
  Delete,
  Expand,
  Fold,
  Folder,
  MoreFilled,
  Plus,
  PriceTag,
  Star,
  StarFilled,
} from "@element-plus/icons-vue";
import { formatDateTime, getIndexStatusMeta } from "@/api/notes";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

const props = defineProps<{
  showAiStatus: boolean;
  isMobile: boolean;
  sidebarCollapsed: boolean;
  breadcrumb: string;
}>();

const emit = defineEmits<{
  toggleSidebar: [];
  createNote: [];
}>();

const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();
const titleRef = ref<HTMLTextAreaElement | null>(null);
const bodyRef = ref<HTMLTextAreaElement | null>(null);
let titleResizeObserver: ResizeObserver | null = null;

function adjustTitleHeight() {
  const el = titleRef.value;
  if (!el) return;
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight}px`;
}

function handleTitleInput(e: Event) {
  const el = e.target as HTMLTextAreaElement;
  if (/[\r\n]/.test(el.value)) {
    // 标题不允许换行，清理粘贴带入的换行符
    const sanitized = el.value.replace(/[\r\n]+/g, " ");
    notesStore.draft.title = sanitized;
    el.value = sanitized;
  }
  adjustTitleHeight();
}

function handleTitleEnter(e: KeyboardEvent) {
  // 中文输入法（IME）拼字选词按 Enter 时不拦截，避免打断输入并误跳转焦点
  if (e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  bodyRef.value?.focus();
}

watch(
  () => notesStore.draft.title,
  async () => {
    await nextTick();
    adjustTitleHeight();
  },
  { flush: "post" },
);

watch(
  titleRef,
  (el, _prev, onCleanup) => {
    if (!el) return;
    adjustTitleHeight();
    if (typeof ResizeObserver !== "undefined") {
      titleResizeObserver = new ResizeObserver(() => {
        adjustTitleHeight();
      });
      titleResizeObserver.observe(el);
      onCleanup(() => {
        titleResizeObserver?.disconnect();
        titleResizeObserver = null;
      });
    }
  },
  { flush: "post" },
);

const saveStatusText = computed(() => {
  if (notesStore.saving) return "正在保存...";
  if (notesStore.isDirty) return "有未保存修改";
  return "已保存";
});

const activeIndexMeta = computed(() => {
  const status = notesStore.activeNote?.index_status ?? "pending";
  return getIndexStatusMeta(status);
});

const activeNoteTitle = computed(() => {
  if (!notesStore.activeNote) return "";
  return notesStore.draft.title.trim() || "无标题笔记";
});

const sidebarToggleTitle = computed(() => {
  if (props.isMobile) return "展开侧栏";
  return props.sidebarCollapsed ? "展开侧栏" : "收起侧栏";
});

function handleKeydown(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    if (notesStore.conflictDialogVisible) return;
    if (notesStore.canSave) {
      void notesStore.saveActiveNote();
    }
  }
}

onMounted(() => {
  window.addEventListener("keydown", handleKeydown);
});

onUnmounted(() => {
  titleResizeObserver?.disconnect();
  titleResizeObserver = null;
  window.removeEventListener("keydown", handleKeydown);
});

async function handleSoftDelete() {
  const note = notesStore.activeNote;
  if (!note) return;

  try {
    await ElMessageBox.confirm(
      `确定将笔记「${note.title || "无标题笔记"}」移入回收站吗？`,
      "移入回收站",
      {
        type: "warning",
        confirmButtonText: "移入回收站",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }

  await notesStore.softDeleteNote(note.id);
}

function handleMoreCommand(command: string) {
  if (command === "trash") {
    void handleSoftDelete();
  }
}

function handleConflictVisibleChange(visible: boolean) {
  if (!visible) {
    notesStore.dismissConflict();
  }
}
</script>

<template>
  <div class="editor-panel">
    <!-- 右侧极简轻量文档头栏 -->
    <header class="doc-topbar">
      <div class="topbar-left">
        <button
          type="button"
          class="sidebar-toggle-btn"
          :title="sidebarToggleTitle"
          :aria-label="sidebarToggleTitle"
          @click="emit('toggleSidebar')"
        >
          <el-icon>
            <Expand v-if="isMobile || sidebarCollapsed" />
            <Fold v-else />
          </el-icon>
        </button>

        <nav class="doc-breadcrumb" aria-label="文档路径">
          <span class="crumb-scope" :title="breadcrumb">{{ breadcrumb }}</span>
          <template v-if="notesStore.activeNote">
            <span class="crumb-sep">/</span>
            <span class="crumb-title" :title="activeNoteTitle">{{ activeNoteTitle }}</span>
          </template>
        </nav>
      </div>

      <div v-if="notesStore.activeNote" class="topbar-right">
        <span
          class="save-state"
          :class="{ 'is-dirty': notesStore.isDirty, 'is-saving': notesStore.saving }"
        >
          <span class="save-dot" />
          <span>{{ saveStatusText }}</span>
        </span>

        <!-- 仅在 ai_configured === true 时展示 AI 索引处理状态 -->
        <template v-if="showAiStatus">
          <el-tooltip
            v-if="notesStore.activeNote.index_status === 'failed'"
            :content="notesStore.activeNote.index_error || '向量索引处理失败'"
            placement="bottom"
          >
            <el-tag size="small" effect="light" :type="activeIndexMeta.tagType">
              {{ activeIndexMeta.label }}
            </el-tag>
          </el-tooltip>
          <el-tag v-else size="small" effect="light" :type="activeIndexMeta.tagType">
            {{ activeIndexMeta.label }}
          </el-tag>
        </template>

        <button
          type="button"
          class="topbar-icon-btn"
          :class="{ 'is-fav': notesStore.activeNote.is_favorite }"
          :title="notesStore.activeNote.is_favorite ? '取消收藏' : '收藏笔记'"
          :aria-label="notesStore.activeNote.is_favorite ? '取消收藏' : '收藏笔记'"
          @click="notesStore.toggleFavorite(notesStore.activeNote.id)"
        >
          <el-icon>
            <StarFilled v-if="notesStore.activeNote.is_favorite" />
            <Star v-else />
          </el-icon>
        </button>

        <el-button
          type="primary"
          size="small"
          class="doc-save-btn"
          :icon="Check"
          :loading="notesStore.saving"
          :disabled="!notesStore.canSave"
          @click="notesStore.saveActiveNote()"
        >
          保存
        </el-button>

        <el-dropdown trigger="click" placement="bottom-end" @command="handleMoreCommand">
          <button
            type="button"
            class="topbar-icon-btn"
            title="更多操作"
            aria-label="更多操作"
          >
            <el-icon><MoreFilled /></el-icon>
          </button>

          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item
                command="trash"
                :icon="Delete"
                :disabled="notesStore.deleting"
              >
                <span class="trash-item-text">移入回收站</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>

    <!-- 加载骨架态 -->
    <div v-if="notesStore.detailLoading" class="doc-canvas-scroll">
      <div class="doc-sheet doc-loading-sheet">
        <el-skeleton :rows="8" animated />
      </div>
    </div>

    <!-- 空状态画布 -->
    <div v-else-if="!notesStore.activeNote" class="doc-empty-wrap">
      <div class="doc-empty-card">
        <p class="empty-title">开始记录你的想法</p>
        <p class="empty-desc">从左侧边栏选择一篇笔记，或直接创建新文档</p>
        <el-button
          type="primary"
          :icon="Plus"
          :loading="notesStore.creating"
          @click="emit('createNote')"
        >
          新建笔记
        </el-button>
      </div>
    </div>

    <!-- 居中超大沉浸文档画布 -->
    <div v-else class="doc-canvas-scroll">
      <div class="doc-sheet">
        <!-- 无框大号标题输入（支持长标题自动折行） -->
        <textarea
          ref="titleRef"
          v-model="notesStore.draft.title"
          rows="1"
          maxlength="200"
          placeholder="无标题笔记"
          aria-label="笔记标题"
          class="doc-title-input"
          @input="handleTitleInput"
          @keydown.enter="handleTitleEnter"
        />

        <!-- 弱化边框的分类与标签属性行 -->
        <div class="doc-properties">
          <div class="prop-row">
            <span class="prop-label">
              <el-icon><Folder /></el-icon>
              <span>分类</span>
            </span>
            <div class="prop-control">
              <el-tree-select
                v-model="notesStore.draft.category"
                :data="taxonomyStore.categoryTree"
                node-key="id"
                :props="{ label: 'name', children: 'children' }"
                :check-strictly="true"
                :render-after-expand="false"
                clearable
                :value-on-clear="null"
                placeholder="未分类"
                class="subtle-select category-select"
              />
            </div>
          </div>

          <div class="prop-row">
            <span class="prop-label">
              <el-icon><PriceTag /></el-icon>
              <span>标签</span>
            </span>
            <div class="prop-control">
              <el-select
                v-model="notesStore.draft.tags"
                multiple
                filterable
                collapse-tags
                collapse-tags-tooltip
                placeholder="添加标签"
                class="subtle-select tags-select"
              >
                <el-option
                  v-for="tag in taxonomyStore.tags"
                  :key="tag.id"
                  :label="tag.name"
                  :value="tag.id"
                >
                  <span class="tag-option">
                    <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
                    <span>{{ tag.name }}</span>
                  </span>
                </el-option>
              </el-select>
            </div>
          </div>
        </div>

        <!-- 舒展易读正文区 -->
        <div class="doc-body">
          <textarea
            ref="bodyRef"
            v-model="notesStore.draft.content"
            class="doc-textarea"
            placeholder="输入正文内容（支持 Markdown 与 LaTeX 文本）..."
            aria-label="笔记正文"
          />
        </div>

        <div class="doc-footer-meta">
          <span>{{ notesStore.wordCount }} 字符</span>
          <span>
            更新于 {{ formatDateTime(notesStore.activeNote.updated_at) }} · Ctrl/Cmd+S 保存
          </span>
        </div>
      </div>
    </div>

    <!-- 409 乐观锁并发冲突弹窗 -->
    <el-dialog
      :model-value="notesStore.conflictDialogVisible"
      title="版本冲突：笔记已被其他端修改"
      width="min(780px, 94vw)"
      :close-on-click-modal="false"
      @update:model-value="handleConflictVisibleChange"
    >
      <el-alert
        type="warning"
        show-icon
        :closable="false"
        :title="
          notesStore.conflictData?.detail ||
          '检测到并发修改冲突，请比对本地草稿与云端最新版本后选择处理方式。'
        "
        class="conflict-alert"
      />

      <div v-if="notesStore.conflictData" class="conflict-diff-grid">
        <div class="conflict-col">
          <div class="conflict-col-header">
            <strong>本地草稿</strong>
            <span>基准：{{ formatDateTime(notesStore.activeNote?.updated_at) }}</span>
          </div>
          <div class="conflict-title">
            标题：{{ notesStore.draft.title || "无标题笔记" }}
          </div>
          <textarea
            readonly
            class="conflict-textarea"
            :value="notesStore.draft.content"
          />
        </div>

        <div class="conflict-col">
          <div class="conflict-col-header">
            <strong>云端最新（server_note）</strong>
            <span>更新于：{{ formatDateTime(notesStore.conflictData.server_updated_at) }}</span>
          </div>
          <div class="conflict-title">
            标题：{{ notesStore.conflictData.server_note.title || "无标题笔记" }}
          </div>
          <textarea
            readonly
            class="conflict-textarea"
            :value="notesStore.conflictData.server_note.content"
          />
        </div>
      </div>

      <template #footer>
        <div class="conflict-footer">
          <el-button @click="notesStore.dismissConflict()">
            暂不处理（继续编辑本地）
          </el-button>
          <el-button
            type="primary"
            plain
            @click="notesStore.resolveConflictUseServer()"
          >
            加载云端最新（放弃本地修改）
          </el-button>
          <el-button
            type="danger"
            :loading="notesStore.saving"
            @click="notesStore.resolveConflictOverwrite()"
          >
            以本地覆盖云端
          </el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.editor-panel {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: #ffffff;
}

/* 极简轻量文档头栏 */
.doc-topbar {
  flex-shrink: 0;
  height: 46px;
  padding: 0 18px 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background-color: rgba(255, 255, 255, 0.94);
  border-bottom: 1px solid rgba(55, 53, 47, 0.06);
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.sidebar-toggle-btn,
.topbar-icon-btn {
  width: 28px;
  height: 28px;
  border: none;
  background: transparent;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #6b6a65;
  cursor: pointer;
  flex-shrink: 0;
  padding: 0;
}

.sidebar-toggle-btn:hover,
.topbar-icon-btn:hover {
  background-color: rgba(55, 53, 47, 0.06);
  color: #2f2e2a;
}

.topbar-icon-btn.is-fav {
  color: #f59e0b;
}

.doc-breadcrumb {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 13px;
  color: #787774;
}

.crumb-scope {
  flex-shrink: 0;
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.crumb-sep {
  color: #c7c5bf;
  flex-shrink: 0;
}

.crumb-title {
  color: #37352f;
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.topbar-right :deep(.el-button + .el-button) {
  margin-left: 0;
}

.save-state {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: #9b9a97;
}

.save-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: #d1d5db;
}

.save-state.is-dirty {
  color: #b45309;
  font-weight: 500;
}

.save-state.is-dirty .save-dot {
  background-color: #f59e0b;
}

.save-state.is-saving .save-dot {
  background-color: #3b82f6;
}

.doc-save-btn {
  border-radius: 6px;
}

.trash-item-text {
  color: #dc2626;
}

/* 空状态画布 */
.doc-empty-wrap {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background-color: #ffffff;
}

.doc-empty-card {
  text-align: center;
  max-width: 360px;
}

.empty-title {
  margin: 0 0 8px;
  font-size: 18px;
  font-weight: 600;
  color: #37352f;
}

.empty-desc {
  margin: 0 0 20px;
  font-size: 13px;
  color: #8f8e88;
}

/* 居中超大沉浸文档画布 */
.doc-canvas-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  background-color: #ffffff;
}

.doc-sheet {
  width: 100%;
  max-width: 800px;
  margin: 0 auto;
  padding: 40px 56px 24px;
  flex: 1;
  display: flex;
  flex-direction: column;
  min-height: 100%;
}

.doc-loading-sheet {
  padding-top: 48px;
}

/* 无框大号标题输入 */
.doc-title-input {
  display: block;
  width: 100%;
  border: none;
  outline: none;
  background: transparent;
  padding: 0;
  margin: 0 0 18px;
  resize: none;
  overflow: hidden;
  overflow-wrap: break-word;
  font-size: 32px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.015em;
  color: #1f2329;
  font-family: inherit;
}

.doc-title-input::placeholder {
  color: #c9cdd4;
}

/* 弱化边框的分类与标签属性行 */
.doc-properties {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding-bottom: 16px;
  margin-bottom: 20px;
  border-bottom: 1px solid rgba(55, 53, 47, 0.08);
}

.prop-row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 32px;
}

.prop-label {
  width: 68px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: #8f8e88;
}

.prop-control {
  flex: 1;
  min-width: 0;
}

.subtle-select {
  width: 100%;
}

.subtle-select :deep(.el-select__wrapper) {
  background-color: transparent;
  box-shadow: 0 0 0 1px transparent inset;
  border-radius: 6px;
  padding: 2px 8px;
  transition: background-color 0.16s ease, box-shadow 0.16s ease;
}

.subtle-select :deep(.el-select__wrapper:hover) {
  background-color: rgba(55, 53, 47, 0.04);
}

.subtle-select :deep(.el-select__wrapper.is-focused) {
  background-color: rgba(55, 53, 47, 0.04);
  box-shadow: 0 0 0 1px rgba(55, 53, 47, 0.16) inset;
}

.tag-option {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tag-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

/* 舒展易读正文区 */
.doc-body {
  flex: 1;
  min-height: 320px;
  display: flex;
  flex-direction: column;
}

.doc-textarea {
  flex: 1;
  width: 100%;
  min-height: 320px;
  padding: 4px 0 24px;
  border: none;
  outline: none;
  resize: none;
  background-color: transparent;
  font-size: 16px;
  line-height: 1.8;
  color: #2f3136;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "PingFang SC",
    "Hiragino Sans GB", "Microsoft YaHei", sans-serif;
}

.doc-textarea::placeholder {
  color: #bbbfc4;
}

.doc-footer-meta {
  flex-shrink: 0;
  padding-top: 12px;
  border-top: 1px solid rgba(55, 53, 47, 0.06);
  font-size: 12px;
  color: #9b9a97;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}

/* 409 冲突弹窗样式 */
.conflict-alert {
  margin-bottom: 12px;
}

.conflict-diff-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.conflict-col {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.conflict-col-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: #4b5563;
}

.conflict-title {
  font-size: 13px;
  font-weight: 500;
  color: #111827;
  padding: 6px 8px;
  border-radius: 6px;
  background-color: #f9fafb;
  border: 1px solid #e5e7eb;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conflict-textarea {
  width: 100%;
  height: 240px;
  padding: 10px;
  border-radius: 6px;
  border: 1px solid #d1d5db;
  background-color: #f9fafb;
  resize: vertical;
  font-size: 12px;
  line-height: 1.6;
  color: #1f2937;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.conflict-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.conflict-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 767px) {
  .doc-topbar {
    padding: 0 10px;
    gap: 8px;
  }

  .topbar-right {
    gap: 4px;
  }

  .crumb-scope,
  .crumb-sep {
    display: none;
  }

  .save-state span:last-child {
    display: none;
  }

  .doc-sheet {
    padding: 20px 18px 20px;
  }

  .doc-title-input {
    font-size: 24px;
    margin-bottom: 14px;
  }

  .prop-label {
    width: 56px;
  }

  .doc-textarea {
    font-size: 15px;
    line-height: 1.75;
  }

  .conflict-diff-grid {
    grid-template-columns: 1fr;
  }
}
</style>
