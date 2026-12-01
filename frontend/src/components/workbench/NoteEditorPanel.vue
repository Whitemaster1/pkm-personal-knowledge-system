<script setup lang="ts">
import { computed, onMounted, onUnmounted } from "vue";
import { ElMessageBox } from "element-plus";
import {
  ArrowLeft,
  Check,
  Delete,
  Plus,
  Star,
  StarFilled,
} from "@element-plus/icons-vue";
import { formatDateTime, getIndexStatusMeta } from "@/api/notes";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

defineProps<{
  showAiStatus: boolean;
  isMobile: boolean;
}>();

const emit = defineEmits<{
  backToList: [];
  createNote: [];
}>();

const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

const saveStatusText = computed(() => {
  if (notesStore.saving) return "正在保存...";
  if (notesStore.isDirty) return "有未保存修改";
  return "已保存";
});

const activeIndexMeta = computed(() => {
  const status = notesStore.activeNote?.index_status ?? "pending";
  return getIndexStatusMeta(status);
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
  window.removeEventListener("keydown", handleKeydown);
});

async function handleSoftDelete() {
  const note = notesStore.activeNote;
  if (!note) return;

  try {
    await ElMessageBox.confirm(
      `确定删除笔记「${note.title || "无标题笔记"}」吗？删除后将移入回收站。`,
      "删除笔记",
      {
        type: "warning",
        confirmButtonText: "确认删除",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }

  await notesStore.softDeleteNote(note.id);
}

function handleConflictVisibleChange(visible: boolean) {
  if (!visible) {
    notesStore.dismissConflict();
  }
}
</script>

<template>
  <div class="editor-panel">
    <div v-if="notesStore.detailLoading" class="editor-loading">
      <el-skeleton :rows="7" animated />
    </div>

    <div v-else-if="!notesStore.activeNote" class="editor-empty">
      <el-empty description="选择左侧笔记开始编辑，或创建一篇新笔记">
        <el-button
          type="primary"
          :icon="Plus"
          :loading="notesStore.creating"
          @click="emit('createNote')"
        >
          新建笔记
        </el-button>
      </el-empty>
    </div>

    <template v-else>
      <div class="editor-topbar">
        <div class="topbar-left">
          <el-button
            v-if="isMobile"
            link
            :icon="ArrowLeft"
            @click="emit('backToList')"
          >
            列表
          </el-button>

          <span class="save-state" :class="{ 'is-dirty': notesStore.isDirty }">
            {{ saveStatusText }}
          </span>

          <template v-if="showAiStatus">
            <el-tooltip
              v-if="notesStore.activeNote.index_status === 'failed'"
              :content="notesStore.activeNote.index_error || '向量索引处理失败'"
              placement="bottom"
            >
              <el-tag size="small" :type="activeIndexMeta.tagType">
                {{ activeIndexMeta.label }}
              </el-tag>
            </el-tooltip>
            <el-tag v-else size="small" :type="activeIndexMeta.tagType">
              {{ activeIndexMeta.label }}
            </el-tag>
          </template>
        </div>

        <div class="topbar-right">
          <el-button
            circle
            size="small"
            :title="notesStore.activeNote.is_favorite ? '取消收藏' : '收藏笔记'"
            @click="notesStore.toggleFavorite(notesStore.activeNote.id)"
          >
            <el-icon :color="notesStore.activeNote.is_favorite ? '#f59e0b' : undefined">
              <StarFilled v-if="notesStore.activeNote.is_favorite" />
              <Star v-else />
            </el-icon>
          </el-button>

          <el-button
            type="primary"
            size="small"
            :icon="Check"
            :loading="notesStore.saving"
            :disabled="!notesStore.canSave"
            @click="notesStore.saveActiveNote()"
          >
            保存
          </el-button>

          <el-button
            type="danger"
            plain
            size="small"
            :icon="Delete"
            :loading="notesStore.deleting"
            @click="handleSoftDelete"
          >
            删除
          </el-button>
        </div>
      </div>

      <div class="editor-meta">
        <el-input
          v-model="notesStore.draft.title"
          maxlength="200"
          placeholder="请输入笔记标题（留空将保存为“无标题笔记”）"
          class="title-input"
        />

        <div class="meta-selectors">
          <el-tree-select
            v-model="notesStore.draft.category"
            :data="taxonomyStore.categoryTree"
            node-key="id"
            :props="{ label: 'name', children: 'children' }"
            :check-strictly="true"
            :render-after-expand="false"
            clearable
            :value-on-clear="null"
            placeholder="选择分类（未分类）"
            class="category-select"
          />

          <el-select
            v-model="notesStore.draft.tags"
            multiple
            filterable
            collapse-tags
            collapse-tags-tooltip
            placeholder="选择标签"
            class="tags-select"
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

      <div class="editor-body">
        <textarea
          v-model="notesStore.draft.content"
          class="note-textarea"
          placeholder="开始记录笔记正文（支持 Markdown 与 LaTeX 文本，M3 将升级所见即所得渲染）..."
        />
      </div>

      <div class="editor-statusbar">
        <span>{{ notesStore.wordCount }} 字符</span>
        <span>
          更新于 {{ formatDateTime(notesStore.activeNote.updated_at) }} · Ctrl/Cmd+S 保存
        </span>
      </div>
    </template>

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

.editor-loading {
  padding: 24px;
}

.editor-empty {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.editor-topbar {
  flex-shrink: 0;
  padding: 10px 16px;
  border-bottom: 1px solid #e5e7eb;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.topbar-left,
.topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.topbar-right :deep(.el-button + .el-button) {
  margin-left: 0;
}

.save-state {
  font-size: 12px;
  color: #6b7280;
}

.save-state.is-dirty {
  color: #d97706;
  font-weight: 600;
}

.editor-meta {
  flex-shrink: 0;
  padding: 12px 16px 10px;
  border-bottom: 1px solid #f3f4f6;
}

.title-input :deep(.el-input__inner) {
  font-size: 16px;
  font-weight: 600;
}

.meta-selectors {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 10px;
}

.category-select {
  flex: 1 1 180px;
}

.tags-select {
  flex: 2 1 220px;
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

.editor-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
}

.note-textarea {
  flex: 1;
  width: 100%;
  min-height: 0;
  padding: 16px;
  border: none;
  outline: none;
  resize: none;
  font-size: 14px;
  line-height: 1.75;
  color: #111827;
  background-color: #ffffff;
  font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, "PingFang SC",
    "Microsoft YaHei", monospace;
}

.editor-statusbar {
  flex-shrink: 0;
  padding: 6px 16px;
  border-top: 1px solid #e5e7eb;
  background-color: #f9fafb;
  font-size: 12px;
  color: #6b7280;
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}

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
  .editor-topbar {
    padding: 8px 12px;
  }

  .editor-meta {
    padding: 10px 12px 8px;
  }

  .note-textarea {
    padding: 12px;
  }

  .conflict-diff-grid {
    grid-template-columns: 1fr;
  }
}
</style>
