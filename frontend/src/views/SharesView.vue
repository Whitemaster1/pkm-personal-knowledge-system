<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import axios from "axios";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  CircleCheckFilled,
  CopyDocument,
  Delete,
  Document,
  Download,
  Folder,
  Link,
  Lock,
  Refresh,
  Setting,
  Timer,
  Unlock,
  UploadFilled,
  View,
  WarningFilled,
} from "@element-plus/icons-vue";
import {
  ALLOWED_IMPORT_ACCEPT,
  exportNotesZipApi,
  importNotesApi,
  validateImportFile,
  type ExportZipParams,
  type ImportNotesResult,
} from "@/api/exportImport";
import { extractApiError, formatDateTime } from "@/api/notes";
import {
  buildPublicShareUrl,
  copyTextToClipboard,
  deleteShareApi,
  fetchSharesApi,
  updateShareApi,
  type ShareRecord,
} from "@/api/shares";
import ShareNoteDialog from "@/components/workbench/ShareNoteDialog.vue";
import WorkbenchPageShell from "@/components/workbench/WorkbenchPageShell.vue";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

const router = useRouter();
const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

// ==================== 1. 批量导入状态 ====================
const importInputRef = ref<HTMLInputElement | null>(null);
const isDragOver = ref(false);
const queuedFiles = ref<File[]>([]);
const importCategoryId = ref<number | null>(null);
const importing = ref(false);
const importResult = ref<ImportNotesResult | null>(null);

// ==================== 2. 导出 ZIP 状态 ====================
const exportCategoryId = ref<number | null>(null);
const exportIncludeChildren = ref(true);
const exportingZip = ref(false);

// ==================== 3. 公开分享链接管理状态 ====================
const shares = ref<ShareRecord[]>([]);
const sharesLoading = ref(false);
const sharesError = ref<string | null>(null);
const pendingShareIds = reactive<Record<number, boolean | undefined>>({});
const editDialogVisible = ref(false);
const editingNoteId = ref<number | null>(null);
const editingNoteTitle = ref("");

let sharesRequestSeq = 0;

const activeShareCount = computed(
  () => shares.value.filter((item) => item.is_active && !item.is_expired).length,
);

function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

function getFileExtBadge(filename: string): string {
  const parts = filename.trim().split(".");
  if (parts.length <= 1) return "FILE";
  return parts[parts.length - 1].toUpperCase().slice(0, 4) || "FILE";
}

function triggerImportSelect(): void {
  if (importing.value) return;
  importInputRef.value?.click();
}

function appendImportFiles(candidates: File[]): void {
  if (candidates.length === 0) return;
  const existingKeys = new Set(
    queuedFiles.value.map((f) => `${f.name}::${f.size}::${f.lastModified}`),
  );
  const accepted: File[] = [];

  for (const file of candidates) {
    const errMsg = validateImportFile(file);
    if (errMsg) {
      ElMessage.error(errMsg);
      continue;
    }
    const key = `${file.name}::${file.size}::${file.lastModified}`;
    if (existingKeys.has(key)) continue;
    existingKeys.add(key);
    accepted.push(file);
  }

  if (accepted.length > 0) {
    queuedFiles.value = [...queuedFiles.value, ...accepted];
  }
}

function handleImportInputChange(e: Event): void {
  const input = e.target as HTMLInputElement;
  const files = input.files ? Array.from(input.files) : [];
  input.value = "";
  appendImportFiles(files);
}

function handleImportDrop(e: DragEvent): void {
  isDragOver.value = false;
  if (importing.value) return;
  const files = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
  appendImportFiles(files);
}

function removeQueuedFile(index: number): void {
  queuedFiles.value = queuedFiles.value.filter((_, idx) => idx !== index);
}

function clearQueuedFiles(): void {
  queuedFiles.value = [];
}

async function handleBatchImport(): Promise<void> {
  if (importing.value || queuedFiles.value.length === 0) return;

  importing.value = true;
  try {
    const res = await importNotesApi(queuedFiles.value, importCategoryId.value);
    importResult.value = res;
    queuedFiles.value = [];
    await Promise.all([notesStore.loadNotes(), taxonomyStore.loadTaxonomy()]);

    if (res.imported_count > 0 && res.skipped_count === 0) {
      ElMessage.success(`成功导入 ${res.imported_count} 篇笔记`);
    } else if (res.imported_count > 0) {
      ElMessage.warning(
        `导入完成：成功 ${res.imported_count} 篇，跳过 ${res.skipped_count} 项`,
      );
    } else {
      ElMessage.warning(`未能导入新笔记（跳过 ${res.skipped_count} 项），请查看下方明细`);
    }
  } catch (err: unknown) {
    if (axios.isAxiosError(err)) {
      const data = err.response?.data as
        | (Partial<ImportNotesResult> & { detail?: unknown })
        | undefined;
      if (data && typeof data === "object" && Array.isArray(data.errors) && data.errors.length > 0) {
        importResult.value = {
          imported_count: typeof data.imported_count === "number" ? data.imported_count : 0,
          skipped_count:
            typeof data.skipped_count === "number" ? data.skipped_count : data.errors.length,
          notes: Array.isArray(data.notes) ? data.notes : [],
          errors: data.errors,
        };
        const firstReason =
          typeof data.errors[0]?.reason === "string" && data.errors[0].reason.trim()
            ? data.errors[0].reason.trim()
            : "";
        ElMessage.error(firstReason || extractApiError(err, "批量导入失败"));
        return;
      }
    }
    ElMessage.error(extractApiError(err, "批量导入失败，请检查文件格式与大小后重试"));
  } finally {
    importing.value = false;
  }
}

async function handleExportZip(): Promise<void> {
  if (exportingZip.value) return;
  exportingZip.value = true;
  try {
    const params: ExportZipParams = {};
    if (exportCategoryId.value !== null) {
      params.category = exportCategoryId.value;
      params.include_children = exportIncludeChildren.value;
    }
    const filename = await exportNotesZipApi(params);
    ElMessage.success(`已导出 ${filename}`);
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "导出 ZIP 归档失败"));
  } finally {
    exportingZip.value = false;
  }
}

async function loadShares(): Promise<void> {
  const seq = ++sharesRequestSeq;
  sharesLoading.value = true;
  sharesError.value = null;
  try {
    const list = await fetchSharesApi();
    if (seq !== sharesRequestSeq) return;
    shares.value = list;
  } catch (err: unknown) {
    if (seq !== sharesRequestSeq) return;
    sharesError.value = extractApiError(err, "加载公开分享列表失败");
  } finally {
    if (seq === sharesRequestSeq) {
      sharesLoading.value = false;
    }
  }
}

function getShareStatusTag(item: ShareRecord) {
  if (!item.is_active) {
    return { label: "已停用", type: "info" as const };
  }
  if (item.is_expired) {
    return { label: "已过期", type: "danger" as const };
  }
  return { label: "公开访问中", type: "success" as const };
}

async function handleToggleActive(item: ShareRecord, nextActive: boolean): Promise<void> {
  if (pendingShareIds[item.id]) return;
  pendingShareIds[item.id] = true;
  try {
    const updated = await updateShareApi(item.id, { is_active: nextActive });
    const idx = shares.value.findIndex((s) => s.id === item.id);
    if (idx !== -1) {
      shares.value[idx] = updated;
    }
    ElMessage.success(updated.is_active ? "已启用该分享链接" : "已停用该分享链接");
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "更新分享状态失败"));
    await loadShares();
  } finally {
    delete pendingShareIds[item.id];
  }
}

async function handleCopyShareLink(item: ShareRecord): Promise<void> {
  const fullUrl = buildPublicShareUrl(item.share_path);
  const ok = await copyTextToClipboard(fullUrl);
  if (ok) {
    ElMessage.success("分享链接已复制到剪贴板");
  } else {
    ElMessage.error(`复制失败，请手动复制：${fullUrl}`);
  }
}

function handleOpenSharePage(item: ShareRecord): void {
  const fullUrl = buildPublicShareUrl(item.share_path);
  window.open(fullUrl, "_blank", "noopener,noreferrer");
}

function handleOpenConfigDialog(item: ShareRecord): void {
  editingNoteId.value = item.note_id;
  editingNoteTitle.value = item.note_title;
  editDialogVisible.value = true;
}

async function handleRevokeShare(item: ShareRecord): Promise<void> {
  if (pendingShareIds[item.id]) return;

  const title = item.note_title || "无标题笔记";
  try {
    await ElMessageBox.confirm(
      `确定撤销笔记「${title}」的公开分享链接吗？撤销后原链接将立即失效，访问统计将被清除。`,
      "撤销公开分享",
      {
        type: "warning",
        confirmButtonText: "确认撤销",
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger",
      },
    );
  } catch {
    return;
  }

  pendingShareIds[item.id] = true;
  try {
    await deleteShareApi(item.id);
    shares.value = shares.value.filter((s) => s.id !== item.id);
    ElMessage.success("已撤销该分享链接");
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "撤销分享失败"));
    await loadShares();
  } finally {
    delete pendingShareIds[item.id];
  }
}

async function handleOpenNoteInWorkbench(noteId: number): Promise<void> {
  const ok = await notesStore.selectNote(noteId);
  if (!ok) return;
  notesStore.mobileTab = "editor";
  await router.push("/");
}

onMounted(() => {
  void loadShares();
});

onUnmounted(() => {
  sharesRequestSeq += 1;
});
</script>

<template>
  <WorkbenchPageShell page-title="分享与导入导出">
    <template #topbar-actions>
      <span class="shares-count-pill">
        有效分享 {{ activeShareCount }} 条
      </span>
      <el-button
        size="small"
        plain
        :icon="Refresh"
        :loading="sharesLoading"
        class="shares-refresh-btn"
        title="刷新分享列表"
        aria-label="刷新分享列表"
        @click="loadShares"
      >
        <span class="topbar-btn-label">刷新</span>
      </el-button>
    </template>

    <template #default>
      <div class="shares-page-scroll">
        <div class="shares-page-inner">
          <!-- 板块 1：批量导入 -->
          <section class="hub-card" aria-label="批量导入笔记">
            <header class="hub-card-header">
              <div class="header-text">
                <h2 class="hub-card-title">批量导入笔记</h2>
                <p class="hub-card-desc">
                  支持 .md（解析 Frontmatter 与标签）、.zip（按子目录自动映射分类树）与 .pdf（提取可选文本），单文件 ≤ 10MB
                </p>
              </div>
            </header>

            <div
              class="import-dropzone"
              :class="{ 'is-drag-over': isDragOver, 'is-busy': importing }"
              role="button"
              tabindex="0"
              aria-label="选择或拖拽 .md、.zip、.pdf 文件"
              @click="triggerImportSelect"
              @keydown.enter.prevent="triggerImportSelect"
              @dragover.prevent="isDragOver = true"
              @dragleave.prevent="isDragOver = false"
              @drop.prevent="handleImportDrop"
            >
              <input
                ref="importInputRef"
                type="file"
                multiple
                :accept="ALLOWED_IMPORT_ACCEPT"
                class="hidden-file-input"
                @change="handleImportInputChange"
              />
              <el-icon class="drop-icon"><UploadFilled /></el-icon>
              <div class="drop-text">
                <span class="drop-main">点击选择文件或拖拽到此处（支持多选）</span>
                <span class="drop-sub">
                  支持扩展名：.md / .zip / .pdf，导入后自动建立 [[双链]] 与知识图谱关联
                </span>
              </div>
              <el-button
                size="small"
                plain
                class="drop-pick-btn"
                @click.stop="triggerImportSelect"
              >
                选择文件
              </el-button>
            </div>

            <div v-if="queuedFiles.length > 0" class="queued-files-box">
              <div class="queued-header">
                <span class="queued-title">待导入文件（{{ queuedFiles.length }} 个）</span>
                <el-button link size="small" type="info" @click="clearQueuedFiles">
                  清空队列
                </el-button>
              </div>
              <ul class="queued-list">
                <li
                  v-for="(file, idx) in queuedFiles"
                  :key="`${file.name}-${file.size}-${file.lastModified}`"
                  class="queued-item"
                >
                  <span class="file-ext-pill">{{ getFileExtBadge(file.name) }}</span>
                  <span class="queued-name" :title="file.name">{{ file.name }}</span>
                  <span class="queued-size">{{ formatFileSize(file.size) }}</span>
                  <el-button
                    link
                    size="small"
                    type="danger"
                    :disabled="importing"
                    @click="removeQueuedFile(idx)"
                  >
                    移除
                  </el-button>
                </li>
              </ul>
            </div>

            <div class="hub-control-bar">
              <div class="control-group">
                <span class="control-label">导入到分类</span>
                <el-tree-select
                  v-model="importCategoryId"
                  :data="taxonomyStore.categoryTree"
                  node-key="id"
                  :props="{ label: 'name', children: 'children' }"
                  :check-strictly="true"
                  :render-after-expand="false"
                  clearable
                  :value-on-clear="null"
                  placeholder="默认（未分类或按 ZIP 目录自动建树）"
                  class="category-tree-select"
                />
              </div>

              <el-button
                type="primary"
                :icon="UploadFilled"
                :loading="importing"
                :disabled="queuedFiles.length === 0"
                @click="handleBatchImport"
              >
                开始批量导入
              </el-button>
            </div>

            <!-- 导入结果明细 -->
            <div v-if="importResult" class="import-result-panel">
              <div class="result-summary-row">
                <el-tag type="success" effect="light">
                  <span class="tag-inline">
                    <el-icon><CircleCheckFilled /></el-icon>
                    <span>成功导入 {{ importResult.imported_count }} 篇</span>
                  </span>
                </el-tag>
                <el-tag
                  :type="importResult.skipped_count > 0 ? 'warning' : 'info'"
                  effect="light"
                >
                  <span class="tag-inline">
                    <el-icon><WarningFilled /></el-icon>
                    <span>跳过 / 失败 {{ importResult.skipped_count }} 项</span>
                  </span>
                </el-tag>
              </div>

              <div v-if="importResult.notes.length > 0" class="result-subblock">
                <div class="subblock-title">已导入笔记（点击可在工作台打开）</div>
                <div class="imported-note-chips">
                  <button
                    v-for="item in importResult.notes"
                    :key="item.id"
                    type="button"
                    class="imported-note-btn"
                    @click="handleOpenNoteInWorkbench(item.id)"
                  >
                    <el-icon><Document /></el-icon>
                    <span class="imported-note-title">{{ item.title || "无标题笔记" }}</span>
                    <span class="imported-note-source">（{{ item.source_file }}）</span>
                  </button>
                </div>
              </div>

              <div v-if="importResult.errors.length > 0" class="result-subblock">
                <div class="subblock-title is-warn">跳过与错误明细</div>
                <ul class="import-error-list">
                  <li
                    v-for="(errItem, idx) in importResult.errors"
                    :key="`${errItem.file}-${idx}`"
                    class="import-error-item"
                  >
                    <span class="err-file">{{ errItem.file }}</span>
                    <span class="err-reason">{{ errItem.reason }}</span>
                  </li>
                </ul>
              </div>
            </div>
          </section>

          <!-- 板块 2：导出工作区笔记 -->
          <section class="hub-card" aria-label="导出工作区笔记">
            <header class="hub-card-header">
              <div class="header-text">
                <h2 class="hub-card-title">导出工作区笔记（ZIP 归档）</h2>
                <p class="hub-card-desc">
                  按分类目录结构打包全部或指定分类的 Markdown 文件（含 YAML Frontmatter），自动处理重名与安全路径
                </p>
              </div>
            </header>

            <div class="hub-control-bar">
              <div class="control-group">
                <span class="control-label">导出范围</span>
                <el-tree-select
                  v-model="exportCategoryId"
                  :data="taxonomyStore.categoryTree"
                  node-key="id"
                  :props="{ label: 'name', children: 'children' }"
                  :check-strictly="true"
                  :render-after-expand="false"
                  clearable
                  :value-on-clear="null"
                  placeholder="全部笔记（含未分类与完整分类树）"
                  class="category-tree-select"
                />
              </div>

              <el-switch
                v-if="exportCategoryId !== null"
                v-model="exportIncludeChildren"
                active-text="包含子分类"
              />

              <el-button
                type="primary"
                plain
                :icon="Download"
                :loading="exportingZip"
                @click="handleExportZip"
              >
                导出 ZIP 归档
              </el-button>
            </div>
          </section>

          <!-- 板块 3：我的公开分享链接 -->
          <section class="hub-card" aria-label="我的公开分享链接">
            <header class="hub-card-header">
              <div class="header-text">
                <h2 class="hub-card-title">我的公开分享链接</h2>
                <p class="hub-card-desc">
                  管理已创建的笔记公开链接，支持快速复制、启停切换、密码与有效期修改或永久撤销
                </p>
              </div>
              <span class="section-count-badge">共 {{ shares.length }} 条</span>
            </header>

            <div v-if="sharesLoading && shares.length === 0" class="shares-state-box">
              <el-skeleton :rows="4" animated />
            </div>

            <div v-else-if="sharesError" class="shares-empty-box is-error">
              <p class="empty-title">加载分享列表失败</p>
              <p class="empty-desc">{{ sharesError }}</p>
              <el-button type="primary" plain size="small" @click="loadShares">
                重新加载
              </el-button>
            </div>

            <div v-else-if="shares.length === 0" class="shares-empty-box">
              <el-icon class="empty-icon"><Link /></el-icon>
              <p class="empty-title">暂未创建任何公开分享</p>
              <p class="empty-desc">
                在工作台打开任意笔记并点击右上角「分享」，即可生成可带密码和有效期的公开链接。
              </p>
              <el-button type="primary" plain size="small" @click="router.push('/')">
                返回工作台
              </el-button>
            </div>

            <div v-else class="shares-list">
              <article v-for="item in shares" :key="item.id" class="share-item-card">
                <div class="share-item-top">
                  <button
                    type="button"
                    class="share-note-link"
                    :title="`在工作台打开「${item.note_title || '无标题笔记'}」`"
                    @click="handleOpenNoteInWorkbench(item.note_id)"
                  >
                    <el-icon><Folder /></el-icon>
                    <span>{{ item.note_title || "无标题笔记" }}</span>
                  </button>

                  <div class="share-badges">
                    <el-tag size="small" effect="light" :type="getShareStatusTag(item).type">
                      {{ getShareStatusTag(item).label }}
                    </el-tag>
                    <el-tag
                      size="small"
                      effect="plain"
                      :type="item.has_password ? 'warning' : 'info'"
                    >
                      <span class="tag-inline">
                        <el-icon>
                          <Lock v-if="item.has_password" />
                          <Unlock v-else />
                        </el-icon>
                        <span>{{ item.has_password ? "密码保护" : "免密" }}</span>
                      </span>
                    </el-tag>
                  </div>
                </div>

                <div class="share-item-meta">
                  <span class="meta-text">
                    <el-icon><View /></el-icon>
                    <span>{{ item.view_count }} 次浏览</span>
                  </span>
                  <span class="meta-text">
                    <el-icon><Timer /></el-icon>
                    <span>
                      {{ item.expires_at ? `有效期至 ${formatDateTime(item.expires_at)}` : "永久有效" }}
                    </span>
                  </span>
                  <span class="meta-text">创建于 {{ formatDateTime(item.created_at) }}</span>
                </div>

                <div class="share-item-footer">
                  <div class="active-switch-wrap">
                    <el-switch
                      :model-value="item.is_active"
                      size="small"
                      :loading="Boolean(pendingShareIds[item.id])"
                      :disabled="Boolean(pendingShareIds[item.id])"
                      active-text="已启用"
                      inactive-text="已停用"
                      @change="handleToggleActive(item, Boolean($event))"
                    />
                  </div>

                  <div class="share-item-actions">
                    <el-button
                      size="small"
                      type="primary"
                      plain
                      :icon="CopyDocument"
                      @click="handleCopyShareLink(item)"
                    >
                      复制链接
                    </el-button>
                    <el-button size="small" @click="handleOpenSharePage(item)">
                      打开
                    </el-button>
                    <el-button
                      size="small"
                      :icon="Setting"
                      @click="handleOpenConfigDialog(item)"
                    >
                      配置
                    </el-button>
                    <el-button
                      size="small"
                      type="danger"
                      plain
                      :icon="Delete"
                      :loading="Boolean(pendingShareIds[item.id])"
                      :disabled="Boolean(pendingShareIds[item.id])"
                      @click="handleRevokeShare(item)"
                    >
                      撤销
                    </el-button>
                  </div>
                </div>
              </article>
            </div>
          </section>
        </div>
      </div>

      <ShareNoteDialog
        v-model:visible="editDialogVisible"
        :note-id="editingNoteId"
        :note-title="editingNoteTitle"
        @updated="loadShares"
      />
    </template>
  </WorkbenchPageShell>
</template>

<style scoped>
.shares-count-pill {
  padding: 3px 10px;
  border-radius: 999px;
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.shares-page-scroll {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
  overscroll-behavior: contain;
  padding: 20px 28px 32px;
}

.shares-page-inner {
  width: 100%;
  max-width: 940px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.hub-card {
  width: 100%;
  min-width: 0;
  padding: 20px 22px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-paper);
  border: 1px solid var(--pkm-border);
  box-shadow: none;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.hub-card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.header-text {
  min-width: 0;
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.hub-card-title {
  margin: 0;
  font-size: 16px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.hub-card-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.55;
  color: var(--pkm-ink-secondary);
}

.section-count-badge {
  flex-shrink: 0;
  padding: 2px 10px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

/* 批量导入区 */
.import-dropzone {
  display: flex;
  align-items: center;
  gap: 14px;
  padding: 18px 18px;
  border-radius: var(--pkm-radius-lg);
  border: 1px dashed var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.import-dropzone:hover,
.import-dropzone.is-drag-over {
  border-color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
}

.import-dropzone.is-busy {
  opacity: 0.7;
  cursor: wait;
}

.hidden-file-input {
  display: none;
}

.drop-icon {
  font-size: 28px;
  color: var(--pkm-accent);
  flex-shrink: 0;
}

.drop-text {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 3px;
}

.drop-main {
  font-size: 14px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.drop-sub {
  font-size: 12px;
  color: var(--pkm-ink-muted);
  line-height: 1.45;
}

.drop-pick-btn {
  flex-shrink: 0;
}

.queued-files-box {
  padding: 12px 14px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.queued-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.queued-title {
  font-size: 12px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.queued-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.queued-item {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  padding: 6px 10px;
  border-radius: var(--pkm-radius-md);
  background-color: var(--pkm-bg-paper);
  border: 1px solid var(--pkm-border);
}

.file-ext-pill {
  flex-shrink: 0;
  padding: 1px 6px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-regular);
  font-family: var(--pkm-font-mono);
  font-size: 11px;
  font-weight: 700;
}

.queued-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: var(--pkm-ink-primary);
}

.queued-size {
  flex-shrink: 0;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.hub-control-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px;
}

.control-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  min-width: 0;
  flex: 1;
}

.control-label {
  font-size: 13px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.category-tree-select {
  width: min(320px, 100%);
  min-width: 180px;
}

.category-tree-select :deep(.el-select__wrapper) {
  border-radius: var(--pkm-radius-md);
}

.import-result-panel {
  padding: 14px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.result-summary-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.tag-inline {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.result-subblock {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
}

.subblock-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--pkm-ink-secondary);
}

.subblock-title.is-warn {
  color: var(--pkm-amber);
}

.imported-note-chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  min-width: 0;
}

.imported-note-btn {
  max-width: 100%;
  min-width: 0;
  border: 1px solid var(--pkm-accent-border);
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  border-radius: var(--pkm-radius-md);
  padding: 5px 10px;
  font-size: 12px;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  cursor: pointer;
}

.imported-note-btn:hover {
  background-color: rgba(30, 90, 110, 0.16);
  border-color: var(--pkm-accent);
  color: var(--pkm-accent-hover);
}

.imported-note-title {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 500;
}

.imported-note-source {
  color: var(--pkm-ink-muted);
  max-width: 45%;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex-shrink: 1;
}

.import-error-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.import-error-item {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  padding: 7px 10px;
  border-radius: var(--pkm-radius-md);
  background-color: var(--pkm-amber-soft);
  border: 1px solid rgba(180, 105, 30, 0.24);
  font-size: 12px;
}

.err-file {
  font-weight: 600;
  color: var(--pkm-amber);
  word-break: break-all;
}

.err-reason {
  color: var(--pkm-ink-regular);
  word-break: break-word;
}

/* 分享链接管理列表 */
.shares-state-box {
  padding: 12px 4px;
}

.shares-empty-box {
  padding: 32px 20px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px dashed var(--pkm-border-strong);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.shares-empty-box.is-error {
  border-style: solid;
  border-color: rgba(184, 59, 59, 0.24);
}

.empty-icon {
  font-size: 28px;
  color: var(--pkm-ink-muted);
}

.empty-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 16px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.empty-desc {
  margin: 0;
  max-width: 460px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--pkm-ink-secondary);
}

.shares-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.share-item-card {
  padding: 14px 16px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.share-item-card:hover {
  border-color: var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  box-shadow: none;
}

.share-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px 12px;
}

.share-note-link {
  border: none;
  background: transparent;
  padding: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 15px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  cursor: pointer;
  min-width: 0;
  max-width: 100%;
  text-align: left;
}

.share-note-link span {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.share-note-link:hover {
  color: var(--pkm-accent);
}

.share-badges {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  flex-shrink: 0;
}

.share-item-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.meta-text {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.share-item-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding-top: 4px;
  border-top: 1px solid var(--pkm-border);
}

.active-switch-wrap {
  display: inline-flex;
  align-items: center;
}

.share-item-actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.share-item-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 899px) {
  .shares-count-pill,
  .topbar-btn-label {
    display: none;
  }

  .shares-refresh-btn {
    width: 28px;
    padding: 0;
  }

  .shares-refresh-btn :deep(.el-icon + span) {
    display: none;
    margin-left: 0;
  }

  .shares-page-scroll {
    padding: 12px 12px 24px;
  }

  .hub-card {
    padding: 14px;
    gap: 12px;
  }

  .import-dropzone {
    flex-direction: column;
    align-items: flex-start;
    padding: 14px;
    gap: 10px;
  }

  .hub-control-bar {
    flex-direction: column;
    align-items: stretch;
  }

  .control-group {
    flex-direction: column;
    align-items: stretch;
    gap: 6px;
  }

  .category-tree-select {
    width: 100%;
    min-width: 0;
  }

  .share-item-card {
    padding: 12px;
  }

  .share-item-footer {
    flex-direction: column;
    align-items: stretch;
  }

  .share-item-actions {
    justify-content: flex-end;
  }
}
</style>
