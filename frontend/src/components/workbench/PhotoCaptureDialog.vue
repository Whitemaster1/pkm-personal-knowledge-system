<script setup lang="ts">
import { computed, onUnmounted, ref, watch } from "vue";
import { ElMessage } from "element-plus";
import {
  ArrowDown,
  ArrowRight,
  Camera,
  CircleCheckFilled,
  Delete,
  DocumentAdd,
  MagicStick,
  Picture,
  UploadFilled,
} from "@element-plus/icons-vue";
import {
  AiApiError,
  createNoteFromImage,
  type CreateNoteFromImageResponse,
} from "@/api/ai";
import {
  ALLOWED_IMAGE_EXTENSIONS,
  formatFileSize,
  validateAttachmentSize,
} from "@/api/attachments";
import { extractApiError } from "@/api/notes";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

const props = withDefaults(
  defineProps<{
    visible: boolean;
    isMobile?: boolean;
  }>(),
  {
    isMobile: false,
  },
);

const emit = defineEmits<{
  "update:visible": [value: boolean];
  created: [payload: CreateNoteFromImageResponse];
  selectNote: [noteId: number];
}>();

const ALLOWED_IMAGE_MIME_SET = new Set([
  "image/png",
  "image/jpeg",
  "image/jpg",
  "image/gif",
  "image/webp",
]);

const UPGRADE_REASON_LABELS: Record<string, string> = {
  prefer_vision: "用户已开启优先高精度识图",
  manual_prefer_vision: "用户已开启优先高精度识图",
  low_confidence: "本地识图置信度偏低，已自动升级 Vision LLM",
  short_text: "本地识图有效文本较少，已自动升级 Vision LLM",
  formula_detected: "检测到公式或复杂排版特征，已自动升级 Vision LLM",
  formula_or_handwriting: "检测到公式或手写特征，已自动升级 Vision LLM",
  rapidocr_unavailable: "本地 RapidOCR 暂不可用，已自动使用 Vision LLM",
};

const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

const fileInputRef = ref<HTMLInputElement | null>(null);
const selectedFile = ref<File | null>(null);
const previewUrl = ref<string | null>(null);
const isDragOver = ref(false);
const title = ref("");
const category = ref<number | null>(null);
const advancedExpanded = ref(false);
const preferVision = ref(false);
const submitting = ref(false);
const errorMessage = ref("");
const ocrResult = ref<CreateNoteFromImageResponse | null>(null);

const selectableCategoryTree = computed(() => taxonomyStore.getSelectableCategoryTree());

const resultEngineBadge = computed(() => {
  const ocr = ocrResult.value?.ocr;
  if (!ocr) return null;
  const isVision = ocr.engine === "vision_llm" || ocr.upgraded_to_vision;
  const confPercent =
    typeof ocr.confidence === "number" && ocr.confidence > 0
      ? `${Math.round(ocr.confidence * 100)}%`
      : "";
  if (isVision) {
    return {
      isVision: true,
      label: ocr.upgraded_to_vision ? "AI Vision 高精度升级" : "AI Vision 高精度识图",
      confLabel: confPercent ? `置信度 ${confPercent}` : "",
    };
  }
  return {
    isVision: false,
    label: "本地 RapidOCR",
    confLabel: confPercent ? `置信度 ${confPercent}` : "",
  };
});

const resultUpgradeReasonText = computed(() => {
  const reason = ocrResult.value?.ocr.upgrade_reason?.trim();
  if (!reason) return "";
  return UPGRADE_REASON_LABELS[reason] ?? reason;
});

const resultPreviewExcerpt = computed(() => {
  const content = ocrResult.value?.note.content?.trim() ?? "";
  if (!content) return "（未提取到有效正文内容）";
  return content.length > 180 ? `${content.slice(0, 180)}...` : content;
});

function revokePreviewUrl() {
  if (previewUrl.value) {
    URL.revokeObjectURL(previewUrl.value);
    previewUrl.value = null;
  }
}

function resetSelectedFile() {
  selectedFile.value = null;
  revokePreviewUrl();
  if (fileInputRef.value) {
    fileInputRef.value.value = "";
  }
}

function resetAllState() {
  resetSelectedFile();
  isDragOver.value = false;
  title.value = "";
  category.value = null;
  advancedExpanded.value = false;
  preferVision.value = false;
  submitting.value = false;
  errorMessage.value = "";
  ocrResult.value = null;
}

watch(
  () => props.visible,
  (open) => {
    if (open) {
      errorMessage.value = "";
      if (taxonomyStore.categoriesFlat.length === 0 && !taxonomyStore.loading) {
        void taxonomyStore.loadTaxonomy();
      }
    } else if (!submitting.value) {
      resetAllState();
    }
  },
);

onUnmounted(() => {
  revokePreviewUrl();
});

function validateImageFile(file: File): string | null {
  if (file.size <= 0) {
    return "图片文件为空，请重新选择";
  }

  const sizeErr = validateAttachmentSize(file);
  if (sizeErr) {
    return sizeErr;
  }

  const rawName = (file.name || "").replace(/\\/g, "/");
  const baseName = (rawName.split("/").pop() ?? "").trim().toLowerCase();
  const lastDot = baseName.lastIndexOf(".");
  const ext = lastDot > 0 ? baseName.slice(lastDot) : "";
  const mime = (file.type || "").split(";")[0].trim().toLowerCase();

  if (
    !ext ||
    !ALLOWED_IMAGE_EXTENSIONS.includes(ext as (typeof ALLOWED_IMAGE_EXTENSIONS)[number])
  ) {
    return "仅支持 PNG、JPG、JPEG、GIF、WEBP 格式图片（不支持无扩展名或 SVG 等格式）";
  }

  if (mime && !ALLOWED_IMAGE_MIME_SET.has(mime)) {
    return "仅支持 PNG、JPG、JPEG、GIF、WEBP 格式图片（不支持无扩展名或 SVG 等格式）";
  }

  return null;
}

function acceptFile(file: File) {
  const err = validateImageFile(file);
  if (err) {
    errorMessage.value = err;
    ElMessage.error(err);
    return;
  }
  errorMessage.value = "";
  revokePreviewUrl();
  selectedFile.value = file;
  previewUrl.value = URL.createObjectURL(file);
}

function triggerFileSelect() {
  if (submitting.value) return;
  fileInputRef.value?.click();
}

function handleFileInputChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const file = input.files?.[0];
  input.value = "";
  if (!file) return;
  acceptFile(file);
}

function handleDragOver(e: DragEvent) {
  if (submitting.value) return;
  e.preventDefault();
  isDragOver.value = true;
}

function handleDragLeave(e: DragEvent) {
  e.preventDefault();
  isDragOver.value = false;
}

function handleDrop(e: DragEvent) {
  e.preventDefault();
  isDragOver.value = false;
  if (submitting.value) return;
  const file = e.dataTransfer?.files?.[0];
  if (!file) return;
  acceptFile(file);
}

function handleDialogVisibleChange(nextVisible: boolean) {
  if (submitting.value && !nextVisible) return;
  emit("update:visible", nextVisible);
}

async function handleSubmit() {
  if (!selectedFile.value || submitting.value) return;

  submitting.value = true;
  errorMessage.value = "";
  try {
    const res = await createNoteFromImage({
      image: selectedFile.value,
      title: title.value,
      category: category.value,
      prefer_vision: preferVision.value,
    });

    ocrResult.value = res;
    submitting.value = false;
    emit("created", res);

    const refreshListPromise =
      notesStore.page !== 1 ? notesStore.setPage(1) : notesStore.loadNotes();
    await Promise.allSettled([refreshListPromise, taxonomyStore.loadTaxonomy()]);

    if (res.ocr.warning) {
      ElMessage.warning({
        message: res.ocr.warning,
        duration: 5000,
        showClose: true,
      });
    } else {
      ElMessage.success("识图并创建笔记成功");
    }
  } catch (err: unknown) {
    const msg =
      err instanceof AiApiError ? err.message : extractApiError(err, "拍照识图失败，请稍后重试");
    errorMessage.value = msg;
  } finally {
    submitting.value = false;
  }
}

function handleContinueCapture() {
  if (submitting.value) return;
  resetSelectedFile();
  title.value = "";
  errorMessage.value = "";
  ocrResult.value = null;
}

function handleOpenCreatedNote() {
  const createdId = ocrResult.value?.note.id;
  if (!createdId) return;
  // 不提前赋值 notesStore.activeNote，交由上层 selectNote 执行草稿保护与跨路由跳转
  emit("update:visible", false);
  emit("selectNote", createdId);
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="ocrResult ? '识图创建成功' : '拍照识图新建笔记'"
    width="min(520px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!submitting"
    :close-on-press-escape="!submitting"
    :show-close="!submitting"
    class="photo-capture-dialog"
    @update:model-value="handleDialogVisibleChange"
  >
    <div class="capture-dialog-body">
      <el-alert
        v-if="errorMessage"
        :title="errorMessage"
        type="error"
        show-icon
        :closable="false"
      />

      <!-- 识别成功结果摘要态 -->
      <template v-if="ocrResult">
        <div class="ocr-result-card">
          <div class="ocr-result-header">
            <div class="ocr-result-status">
              <el-icon class="ocr-success-icon"><CircleCheckFilled /></el-icon>
              <span>笔记已创建并存入「{{ ocrResult.note.category_detail?.name || "未分类收件箱" }}」</span>
            </div>

            <div v-if="resultEngineBadge" class="ocr-engine-badges">
              <el-tag
                size="small"
                effect="light"
                :type="resultEngineBadge.isVision ? 'primary' : 'success'"
              >
                {{ resultEngineBadge.label }}
              </el-tag>
              <span v-if="resultEngineBadge.confLabel" class="ocr-conf-pill">
                {{ resultEngineBadge.confLabel }}
              </span>
            </div>
          </div>

          <p v-if="resultUpgradeReasonText" class="ocr-upgrade-reason">
            {{ resultUpgradeReasonText }}
          </p>

          <el-alert
            v-if="ocrResult.ocr.warning"
            :title="ocrResult.ocr.warning"
            type="warning"
            show-icon
            :closable="false"
            class="ocr-warning-alert"
          />

          <div class="ocr-note-preview">
            <div class="ocr-note-title">{{ ocrResult.note.title || "无标题笔记" }}</div>
            <p class="ocr-note-excerpt">{{ resultPreviewExcerpt }}</p>
          </div>
        </div>
      </template>

      <!-- 选图与识图表单态 -->
      <template v-else>
        <input
          ref="fileInputRef"
          type="file"
          accept="image/png,image/jpeg,image/gif,image/webp"
          capture="environment"
          class="hidden-file-input"
          @change="handleFileInputChange"
        />

        <!-- 选图 / 拖拽 / 预览区 -->
        <div
          v-if="!selectedFile"
          role="button"
          tabindex="0"
          class="capture-dropzone"
          :class="{ 'is-drag-over': isDragOver }"
          @click="triggerFileSelect"
          @keydown.enter.prevent="triggerFileSelect"
          @keydown.space.prevent="triggerFileSelect"
          @dragover="handleDragOver"
          @dragleave="handleDragLeave"
          @drop="handleDrop"
        >
          <div class="dropzone-icon-wrap">
            <el-icon class="dropzone-icon">
              <Camera v-if="isMobile" />
              <UploadFilled v-else />
            </el-icon>
          </div>
          <div class="dropzone-title">
            {{ isMobile ? "点击拍照或从相册选择图片" : "点击选图或拖拽图片到此处" }}
          </div>
          <div class="dropzone-subtitle">
            支持 PNG / JPG / GIF / WEBP，大小 ≤ 10MB，零必填默认存入「未分类收件箱」
          </div>
        </div>

        <div
          v-else
          class="capture-preview-card"
          @dragover="handleDragOver"
          @dragleave="handleDragLeave"
          @drop="handleDrop"
        >
          <div class="preview-image-wrap">
            <img
              v-if="previewUrl"
              :src="previewUrl"
              :alt="selectedFile.name"
              class="preview-image"
            />
          </div>
          <div class="preview-meta-row">
            <div class="preview-file-info">
              <el-icon class="preview-file-icon"><Picture /></el-icon>
              <span class="preview-file-name" :title="selectedFile.name">
                {{ selectedFile.name }}
              </span>
              <span class="preview-file-size">{{ formatFileSize(selectedFile.size) }}</span>
            </div>
            <div class="preview-actions">
              <el-button size="small" :disabled="submitting" @click="triggerFileSelect">
                重新选图
              </el-button>
              <el-button
                size="small"
                text
                type="danger"
                :icon="Delete"
                :disabled="submitting"
                @click="resetSelectedFile"
              >
                清除
              </el-button>
            </div>
          </div>
        </div>

        <!-- 高精度识图勾选项 -->
        <div class="vision-option-box">
          <el-checkbox v-model="preferVision" :disabled="submitting">
            <span class="vision-checkbox-label">
              <el-icon><MagicStick /></el-icon>
              <span>含公式 / 手写（优先高精度识图）</span>
            </span>
          </el-checkbox>
          <p class="vision-hint">
            未勾选时优先使用本地 RapidOCR（遇公式/手写或低置信度且已配 AI 时自动升级 Vision）；勾选后优先调用 AI Vision（无 Key 自动降级本地识图）。
          </p>
        </div>

        <!-- 可折叠高级选项（零必填） -->
        <div class="advanced-section">
          <button
            type="button"
            class="advanced-toggle-btn"
            :aria-expanded="advancedExpanded"
            :disabled="submitting"
            @click="advancedExpanded = !advancedExpanded"
          >
            <el-icon class="advanced-arrow">
              <ArrowDown v-if="advancedExpanded" />
              <ArrowRight v-else />
            </el-icon>
            <span>可选设置（自定义标题与目标分类，默认入未分类收件箱）</span>
          </button>

          <div v-if="advancedExpanded" class="advanced-fields">
            <div class="advanced-field-row">
              <label class="advanced-label">自定义标题</label>
              <el-input
                v-model="title"
                maxlength="200"
                clearable
                :disabled="submitting"
                placeholder="留空则根据识图内容自动提取标题"
              />
            </div>

            <div class="advanced-field-row">
              <label class="advanced-label">目标分类</label>
              <el-tree-select
                v-model="category"
                :data="selectableCategoryTree"
                node-key="id"
                :props="{ label: 'name', children: 'children', disabled: 'disabled' }"
                :check-strictly="true"
                :render-after-expand="false"
                clearable
                :value-on-clear="null"
                :disabled="submitting"
                placeholder="未分类收件箱（默认）"
                class="advanced-tree-select"
              />
            </div>
          </div>
        </div>
      </template>
    </div>

    <template #footer>
      <div class="capture-dialog-footer">
        <template v-if="ocrResult">
          <el-button @click="handleContinueCapture">
            继续识图
          </el-button>
          <el-button type="primary" :icon="DocumentAdd" @click="handleOpenCreatedNote">
            打开新建笔记
          </el-button>
        </template>
        <template v-else>
          <el-button :disabled="submitting" @click="handleDialogVisibleChange(false)">
            取消
          </el-button>
          <el-button
            type="primary"
            :icon="Camera"
            :loading="submitting"
            :disabled="!selectedFile || submitting"
            @click="handleSubmit"
          >
            {{ submitting ? "正在识图并创建..." : "开始识图并创建笔记" }}
          </el-button>
        </template>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.hidden-file-input {
  display: none;
}

.capture-dialog-body {
  max-height: min(72dvh, 640px);
  overflow-y: auto;
  overscroll-behavior: contain;
  display: flex;
  flex-direction: column;
  gap: 14px;
  padding-right: 2px;
}

.capture-dropzone {
  min-height: 148px;
  padding: 20px 16px;
  border-radius: var(--pkm-radius-lg);
  border: 1.5px dashed var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 8px;
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.capture-dropzone:hover,
.capture-dropzone.is-drag-over {
  border-color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
}

.dropzone-icon-wrap {
  width: 44px;
  height: 44px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.dropzone-icon {
  font-size: 22px;
}

.dropzone-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.dropzone-subtitle {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  line-height: 1.5;
}

.capture-preview-card {
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.preview-image-wrap {
  width: 100%;
  border-radius: var(--pkm-radius-md);
  background-color: var(--pkm-bg-elevated);
  border: 1px solid var(--pkm-border);
  padding: 8px;
  display: flex;
  align-items: center;
  justify-content: center;
  overflow: hidden;
}

.preview-image {
  max-width: 100%;
  max-height: 220px;
  object-fit: contain;
  border-radius: var(--pkm-radius-sm);
}

.preview-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.preview-file-info {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.preview-file-icon {
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.preview-file-name {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.preview-file-size {
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.preview-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.vision-option-box {
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.vision-option-box :deep(.el-checkbox) {
  height: auto;
  align-items: flex-start;
  white-space: normal;
}

.vision-option-box :deep(.el-checkbox__label) {
  white-space: normal;
  line-height: 1.4;
}

.vision-checkbox-label {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.vision-hint {
  margin: 0;
  padding-left: 22px;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  line-height: 1.5;
}

.advanced-section {
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  overflow: hidden;
}

.advanced-toggle-btn {
  width: 100%;
  border: none;
  background: transparent;
  padding: 10px 12px;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--pkm-ink-secondary);
  cursor: pointer;
  text-align: left;
}

.advanced-toggle-btn:hover:not(:disabled) {
  background-color: var(--pkm-hover-bg);
  color: var(--pkm-ink-primary);
}

.advanced-arrow {
  font-size: 12px;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.advanced-fields {
  padding: 4px 12px 12px;
  border-top: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.advanced-field-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.advanced-label {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
}

.advanced-tree-select {
  width: 100%;
}

.ocr-result-card {
  min-width: 0;
  max-width: 100%;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  padding: 12px;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.ocr-result-header {
  min-width: 0;
  max-width: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ocr-result-status {
  min-width: 0;
  max-width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.ocr-result-status > span {
  flex: 1;
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.ocr-success-icon {
  font-size: 16px;
  color: var(--pkm-success);
  flex-shrink: 0;
}

.ocr-engine-badges {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.ocr-conf-pill {
  padding: 2px 8px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  font-size: 11px;
  color: var(--pkm-ink-secondary);
}

.ocr-upgrade-reason {
  margin: 0;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.ocr-warning-alert {
  border-radius: var(--pkm-radius-md);
}

.ocr-warning-alert :deep(.el-alert__content),
.ocr-warning-alert :deep(.el-alert__title) {
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.ocr-note-preview {
  min-width: 0;
  max-width: 100%;
  border-radius: var(--pkm-radius-md);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  padding: 10px 12px;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.ocr-note-title {
  min-width: 0;
  max-width: 100%;
  font-family: var(--pkm-font-serif);
  font-size: 14px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  overflow-wrap: anywhere;
  word-break: break-word;
}

.ocr-note-excerpt {
  margin: 0;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
}

.capture-dialog-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.capture-dialog-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 899px) {
  .capture-dropzone {
    min-height: 132px;
    padding: 16px 12px;
  }

  .capture-dialog-footer {
    justify-content: stretch;
  }

  .capture-dialog-footer :deep(.el-button) {
    flex: 1 1 auto;
  }
}
</style>
