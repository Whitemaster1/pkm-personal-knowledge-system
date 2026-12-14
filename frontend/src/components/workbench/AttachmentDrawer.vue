<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  CopyDocument,
  Delete,
  Document,
  Picture,
  Plus,
  Refresh,
  UploadFilled,
} from "@element-plus/icons-vue";
import {
  ALLOWED_ATTACHMENT_ACCEPT,
  buildAttachmentMarkdown,
  deleteAttachmentApi,
  fetchAttachmentsApi,
  formatFileSize,
  getAttachmentExtension,
  uploadAttachmentApi,
  validateAttachmentExtension,
  validateAttachmentSize,
  type AttachmentItem,
  type AttachmentQueryParams,
} from "@/api/attachments";
import { extractApiError, formatDateTime } from "@/api/notes";

type AttachmentScope = "current" | "all";

const props = withDefaults(
  defineProps<{
    visible: boolean;
    activeNoteId: number | null;
    isMobile?: boolean;
    refreshKey?: number;
  }>(),
  {
    isMobile: false,
    refreshKey: 0,
  },
);

const emit = defineEmits<{
  "update:visible": [value: boolean];
  insertMarkdown: [markdown: string];
}>();

const scope = ref<AttachmentScope>(props.activeNoteId ? "current" : "all");
const items = ref<AttachmentItem[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = 20;
const loading = ref(false);
const uploading = ref(false);
const deletingId = ref<number | null>(null);
const isDragOver = ref(false);
const fileInputRef = ref<HTMLInputElement | null>(null);

let loadSeq = 0;

const drawerWidth = computed(() => (props.isMobile ? "100%" : "440px"));

const imagePreviewUrls = computed(() =>
  items.value.filter((item) => item.is_image).map((item) => item.url),
);

const imagePreviewIndexMap = computed(() => {
  const map = new Map<number, number>();
  let idx = 0;
  for (const item of items.value) {
    if (item.is_image) {
      map.set(item.id, idx);
      idx += 1;
    }
  }
  return map;
});

async function loadAttachments(): Promise<void> {
  if (scope.value === "current" && !props.activeNoteId) {
    items.value = [];
    total.value = 0;
    return;
  }

  const seq = ++loadSeq;
  loading.value = true;
  try {
    const params: AttachmentQueryParams = {
      page: page.value,
      page_size: pageSize,
    };
    if (scope.value === "current" && props.activeNoteId) {
      params.note = props.activeNoteId;
    }

    const res = await fetchAttachmentsApi(params);
    if (seq !== loadSeq) return;

    if (res.results.length === 0 && page.value > 1) {
      const maxPage = Math.max(1, Math.ceil(res.count / pageSize));
      page.value = Math.min(page.value - 1, maxPage);
      await loadAttachments();
      return;
    }

    items.value = res.results;
    total.value = res.count;
  } catch (err: unknown) {
    if (seq !== loadSeq) return;
    ElMessage.error(extractApiError(err, "加载附件列表失败"));
  } finally {
    if (seq === loadSeq) {
      loading.value = false;
    }
  }
}

watch(
  () => props.visible,
  (open) => {
    if (!open) return;
    if (!props.activeNoteId && scope.value === "current") {
      scope.value = "all";
    }
    page.value = 1;
    void loadAttachments();
  },
);

watch(
  () => props.activeNoteId,
  (nextId) => {
    if (!nextId && scope.value === "current") {
      scope.value = "all";
    }
    if (props.visible) {
      page.value = 1;
      void loadAttachments();
    }
  },
);

watch(
  () => props.refreshKey,
  () => {
    if (props.visible) {
      page.value = 1;
      void loadAttachments();
    }
  },
);

function handleScopeChange(nextScope: AttachmentScope) {
  if (nextScope === "current" && !props.activeNoteId) return;
  if (scope.value === nextScope) return;
  scope.value = nextScope;
  page.value = 1;
  void loadAttachments();
}

function handlePageChange(nextPage: number) {
  page.value = nextPage;
  void loadAttachments();
}

function triggerFileSelect() {
  if (uploading.value) return;
  fileInputRef.value?.click();
}

async function uploadFiles(fileList: File[]) {
  if (fileList.length === 0 || uploading.value) return;

  // 入口快照目标笔记 ID，避免批量上传过程中外部切换笔记导致后续文件错绑
  const targetNoteId = props.activeNoteId;
  uploading.value = true;
  let successCount = 0;
  try {
    for (const file of fileList) {
      const extErr = validateAttachmentExtension(file);
      if (extErr) {
        ElMessage.error(extErr);
        continue;
      }

      const sizeErr = validateAttachmentSize(file);
      if (sizeErr) {
        ElMessage.error(sizeErr);
        continue;
      }

      try {
        await uploadAttachmentApi(file, targetNoteId);
        successCount += 1;
      } catch (err: unknown) {
        ElMessage.error(extractApiError(err, `上传「${file.name || "附件"}」失败`));
      }
    }

    if (successCount > 0) {
      ElMessage.success(
        successCount === 1 ? "附件上传成功" : `成功上传 ${successCount} 个附件`,
      );
      page.value = 1;
      await loadAttachments();
    }
  } finally {
    uploading.value = false;
  }
}

function handleFileInputChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const files = input.files ? Array.from(input.files) : [];
  input.value = "";
  void uploadFiles(files);
}

function handleDropFiles(e: DragEvent) {
  isDragOver.value = false;
  const files = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
  if (files.length === 0) return;
  void uploadFiles(files);
}

function handleInsert(item: AttachmentItem) {
  if (!props.activeNoteId) {
    ElMessage.warning("请先打开一篇笔记后再插入附件");
    return;
  }
  emit("insertMarkdown", buildAttachmentMarkdown(item));
  ElMessage.success("已插入到正文光标处");
}

function fallbackCopyText(text: string): boolean {
  if (typeof document === "undefined") return false;
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.top = "-9999px";
  textarea.style.left = "-9999px";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  textarea.setSelectionRange(0, text.length);

  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  } finally {
    document.body.removeChild(textarea);
  }
  return copied;
}

async function handleCopyLink(item: AttachmentItem) {
  const text = item.url;
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      ElMessage.success("链接已复制");
      return;
    }
  } catch {
    // 非 HTTPS 局域网或权限受限时降级 execCommand
  }

  if (fallbackCopyText(text)) {
    ElMessage.success("链接已复制");
  } else {
    ElMessage.error("复制失败，请手动复制：" + text);
  }
}

async function handleDelete(item: AttachmentItem) {
  if (deletingId.value !== null) return;

  try {
    await ElMessageBox.confirm(
      `确定删除附件「${item.original_name}」吗？删除后物理文件将被彻底清理，且无法恢复。`,
      "删除附件",
      {
        type: "warning",
        confirmButtonText: "删除",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }

  deletingId.value = item.id;
  try {
    await deleteAttachmentApi(item.id);
    ElMessage.success("附件已删除");
    if (items.value.length <= 1 && page.value > 1) {
      page.value -= 1;
    }
    await loadAttachments();
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "删除附件失败"));
  } finally {
    deletingId.value = null;
  }
}
</script>

<template>
  <el-drawer
    :model-value="visible"
    title="附件管理"
    :size="drawerWidth"
    append-to-body
    class="attachment-drawer"
    @update:model-value="emit('update:visible', $event)"
  >
    <div class="drawer-body">
      <!-- 作用域切换与刷新栏 -->
      <div class="drawer-toolbar">
        <div class="scope-tabs" role="tablist" aria-label="附件范围">
          <button
            type="button"
            class="scope-tab"
            :class="{ 'is-active': scope === 'current' }"
            :disabled="!activeNoteId"
            @click="handleScopeChange('current')"
          >
            当前笔记
          </button>
          <button
            type="button"
            class="scope-tab"
            :class="{ 'is-active': scope === 'all' }"
            @click="handleScopeChange('all')"
          >
            全部附件
          </button>
        </div>

        <el-button
          size="small"
          text
          :icon="Refresh"
          :loading="loading"
          @click="loadAttachments"
        >
          刷新
        </el-button>
      </div>

      <!-- 点击/拖拽上传区 -->
      <div
        class="upload-dropzone"
        :class="{ 'is-drag-over': isDragOver, 'is-uploading': uploading }"
        role="button"
        tabindex="0"
        aria-label="选择或拖拽上传附件"
        @click="triggerFileSelect"
        @keydown.enter.prevent="triggerFileSelect"
        @dragover.prevent="isDragOver = true"
        @dragleave.prevent="isDragOver = false"
        @drop.prevent="handleDropFiles"
      >
        <input
          ref="fileInputRef"
          type="file"
          multiple
          :accept="ALLOWED_ATTACHMENT_ACCEPT"
          class="hidden-file-input"
          @change="handleFileInputChange"
        />
        <el-icon class="upload-icon"><UploadFilled /></el-icon>
        <div class="upload-text">
          <span class="upload-main">
            {{ uploading ? "正在上传附件..." : "点击选择或拖拽文件到此处上传" }}
          </span>
          <span class="upload-sub">
            支持图片 / PDF / Office / Markdown / ZIP，单文件 ≤ 10MB
            <template v-if="activeNoteId">（自动关联当前笔记）</template>
          </span>
        </div>
      </div>

      <!-- 附件列表 -->
      <div class="attachment-list-wrap">
        <el-skeleton v-if="loading && items.length === 0" :rows="5" animated />

        <div v-else-if="items.length === 0" class="attachment-empty">
          <el-icon class="empty-icon"><Document /></el-icon>
          <p class="empty-title">
            {{ scope === "current" ? "当前笔记暂无关联附件" : "还没有上传过任何附件" }}
          </p>
          <p class="empty-tip">点击上方区域上传，或在编辑器中直接粘贴/拖拽图片</p>
        </div>

        <ul v-else class="attachment-list">
          <li v-for="item in items" :key="item.id" class="attachment-card">
            <div class="att-preview">
              <el-image
                v-if="item.is_image"
                :src="item.url"
                :preview-src-list="imagePreviewUrls"
                :initial-index="imagePreviewIndexMap.get(item.id) ?? 0"
                preview-teleported
                fit="cover"
                lazy
                class="att-thumb"
              >
                <template #error>
                  <div class="att-thumb-fallback">
                    <el-icon><Picture /></el-icon>
                  </div>
                </template>
              </el-image>
              <div v-else class="att-ext-badge">
                {{ getAttachmentExtension(item.original_name) }}
              </div>
            </div>

            <div class="att-main">
              <div class="att-title-row">
                <span class="att-name" :title="item.original_name">
                  {{ item.original_name }}
                </span>
                <span
                  v-if="scope === 'all' && activeNoteId && item.note === activeNoteId"
                  class="att-note-badge"
                >
                  当前笔记
                </span>
              </div>
              <div class="att-meta">
                <span>{{ formatFileSize(item.size) }}</span>
                <span>·</span>
                <span>{{ formatDateTime(item.created_at) }}</span>
              </div>
              <div class="att-actions">
                <el-button
                  size="small"
                  type="primary"
                  plain
                  :icon="Plus"
                  :disabled="!activeNoteId"
                  @click="handleInsert(item)"
                >
                  插入正文
                </el-button>
                <el-button
                  size="small"
                  :icon="CopyDocument"
                  @click="handleCopyLink(item)"
                >
                  复制链接
                </el-button>
                <el-button
                  size="small"
                  type="danger"
                  text
                  :icon="Delete"
                  :loading="deletingId === item.id"
                  @click="handleDelete(item)"
                >
                  删除
                </el-button>
              </div>
            </div>
          </li>
        </ul>
      </div>

      <!-- 分页 -->
      <div v-if="total > pageSize" class="drawer-pagination">
        <el-pagination
          background
          :layout="isMobile ? 'prev, pager, next' : 'total, prev, pager, next'"
          :pager-count="isMobile ? 5 : 7"
          size="small"
          :total="total"
          :page-size="pageSize"
          :current-page="page"
          @current-change="handlePageChange"
        />
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.drawer-body {
  height: 100%;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.drawer-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.scope-tabs {
  display: inline-flex;
  padding: 3px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-rail);
  border: 1px solid var(--pkm-border);
}

.scope-tab {
  border: none;
  background: transparent;
  padding: 5px 12px;
  border-radius: var(--pkm-radius-md);
  font-size: 13px;
  color: var(--pkm-ink-secondary);
  cursor: pointer;
}

.scope-tab:hover:not(:disabled) {
  color: var(--pkm-ink-primary);
}

.scope-tab.is-active {
  background-color: var(--pkm-bg-elevated);
  color: var(--pkm-ink-primary);
  font-weight: 500;
  box-shadow: var(--pkm-shadow-subtle);
}

.scope-tab:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.upload-dropzone {
  position: relative;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 14px 16px;
  border-radius: var(--pkm-radius-lg);
  border: 1px dashed var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.upload-dropzone:hover,
.upload-dropzone.is-drag-over {
  border-color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
}

.upload-dropzone.is-uploading {
  opacity: 0.7;
  cursor: wait;
}

.hidden-file-input {
  display: none;
}

.upload-icon {
  font-size: 24px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.upload-text {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.upload-main {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.upload-sub {
  font-size: 12px;
  color: var(--pkm-ink-muted);
  line-height: 1.4;
}

.attachment-list-wrap {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 2px;
}

.attachment-empty {
  padding: 40px 16px;
  text-align: center;
  color: var(--pkm-ink-muted);
}

.empty-icon {
  font-size: 32px;
  color: var(--pkm-ink-disabled);
  margin-bottom: 8px;
}

.empty-title {
  margin: 0 0 4px;
  font-size: 14px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.empty-tip {
  margin: 0;
  font-size: 12px;
}

.attachment-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.attachment-card {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 10px 12px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-elevated);
  transition: border-color 0.16s ease;
}

.attachment-card:hover {
  border-color: var(--pkm-border-strong);
}

.att-preview {
  width: 56px;
  height: 56px;
  flex-shrink: 0;
  border-radius: var(--pkm-radius-lg);
  overflow: hidden;
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  display: flex;
  align-items: center;
  justify-content: center;
}

.att-thumb {
  width: 100%;
  height: 100%;
  cursor: zoom-in;
}

.att-thumb-fallback {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  color: var(--pkm-ink-muted);
  font-size: 20px;
}

.att-ext-badge {
  font-family: var(--pkm-font-mono);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.03em;
  color: var(--pkm-ink-regular);
  padding: 3px 6px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
}

.att-main {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.att-title-row {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}

.att-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.att-note-badge {
  flex-shrink: 0;
  font-size: 11px;
  color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
  padding: 1px 6px;
  border-radius: 999px;
}

.att-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.att-actions {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.att-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.drawer-pagination {
  flex-shrink: 0;
  padding-top: 6px;
  border-top: 1px solid var(--pkm-border);
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
}

@media (max-width: 899px) {
  .drawer-toolbar {
    flex-wrap: wrap;
  }

  .drawer-pagination {
    justify-content: center;
  }

  .drawer-pagination :deep(.el-pagination) {
    flex-wrap: wrap;
    justify-content: center;
    gap: 4px;
  }
}
</style>
