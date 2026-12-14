<script setup lang="ts">
import { computed, ref, watch } from "vue";
import axios from "axios";
import { ElMessage, ElMessageBox } from "element-plus";
import { Clock, Document, Refresh, RefreshLeft, View } from "@element-plus/icons-vue";
import { extractApiError, formatDateTime, type NoteDetail } from "@/api/notes";
import {
  fetchNoteVersionDetailApi,
  fetchNoteVersionsApi,
  restoreNoteVersionApi,
  type NoteVersionDetail,
  type NoteVersionListItem,
} from "@/api/versions";

type HistoryViewMode = "diff" | "preview";

const props = withDefaults(
  defineProps<{
    visible: boolean;
    noteId: number | null;
    noteTitle?: string;
    noteUpdatedAt?: string | null;
    isDirty?: boolean;
    isMobile?: boolean;
  }>(),
  {
    noteTitle: "",
    noteUpdatedAt: null,
    isDirty: false,
    isMobile: false,
  },
);

const emit = defineEmits<{
  "update:visible": [value: boolean];
  restored: [note: NoteDetail];
}>();

const viewMode = ref<HistoryViewMode>("diff");
const versions = ref<NoteVersionListItem[]>([]);
const selectedVersionId = ref<number | null>(null);
const versionDetail = ref<NoteVersionDetail | null>(null);
const listLoading = ref(false);
const detailLoading = ref(false);
const restoring = ref(false);
const listError = ref<string | null>(null);
const detailError = ref<string | null>(null);

let listSeq = 0;
let detailSeq = 0;

const drawerWidth = computed(() => (props.isMobile ? "100%" : "min(960px, 84vw)"));

const selectedVersionItem = computed(
  () => versions.value.find((item) => item.id === selectedVersionId.value) ?? null,
);

const canRestore = computed(
  () =>
    Boolean(props.noteId) &&
    Boolean(selectedVersionId.value) &&
    Boolean(versionDetail.value) &&
    !listLoading.value &&
    !detailLoading.value &&
    !restoring.value,
);

function resetDrawerState(): void {
  listSeq += 1;
  detailSeq += 1;
  versions.value = [];
  selectedVersionId.value = null;
  versionDetail.value = null;
  listLoading.value = false;
  detailLoading.value = false;
  restoring.value = false;
  listError.value = null;
  detailError.value = null;
}

async function loadVersionDetail(noteId: number, versionId: number): Promise<void> {
  const seq = ++detailSeq;
  detailLoading.value = true;
  detailError.value = null;

  try {
    const detail = await fetchNoteVersionDetailApi(noteId, versionId);
    if (seq !== detailSeq || props.noteId !== noteId || selectedVersionId.value !== versionId) {
      return;
    }
    versionDetail.value = detail;
  } catch (err: unknown) {
    if (seq !== detailSeq || props.noteId !== noteId) return;
    versionDetail.value = null;
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      detailError.value = "该历史版本或笔记已不存在，请刷新版本列表";
    } else {
      detailError.value = extractApiError(err, "加载版本详情失败");
    }
  } finally {
    if (seq === detailSeq) {
      detailLoading.value = false;
    }
  }
}

async function loadVersions(): Promise<void> {
  const noteId = props.noteId;
  if (!noteId) {
    resetDrawerState();
    return;
  }

  const seq = ++listSeq;
  listLoading.value = true;
  listError.value = null;

  try {
    const list = await fetchNoteVersionsApi(noteId);
    if (seq !== listSeq || props.noteId !== noteId) return;

    versions.value = list;
    if (list.length === 0) {
      selectedVersionId.value = null;
      versionDetail.value = null;
      detailError.value = null;
      return;
    }

    const stillExists =
      selectedVersionId.value !== null &&
      list.some((item) => item.id === selectedVersionId.value);
    const targetId = stillExists ? selectedVersionId.value! : list[0].id;
    selectedVersionId.value = targetId;
    await loadVersionDetail(noteId, targetId);
  } catch (err: unknown) {
    if (seq !== listSeq || props.noteId !== noteId) return;
    versions.value = [];
    selectedVersionId.value = null;
    versionDetail.value = null;
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      listError.value = "该笔记不存在或已被移入回收站";
    } else {
      listError.value = extractApiError(err, "加载版本历史失败");
    }
  } finally {
    if (seq === listSeq) {
      listLoading.value = false;
    }
  }
}

function selectVersion(versionId: number): void {
  if (!props.noteId || restoring.value) return;
  if (selectedVersionId.value === versionId && versionDetail.value && !detailError.value) {
    return;
  }
  selectedVersionId.value = versionId;
  void loadVersionDetail(props.noteId, versionId);
}

async function handleRestoreVersion(): Promise<void> {
  const noteId = props.noteId;
  const versionId = selectedVersionId.value;
  const targetVer = versionDetail.value?.version_number ?? selectedVersionItem.value?.version_number;
  if (!noteId || !versionId || !targetVer || !canRestore.value) return;

  const dirtyWarning = props.isDirty
    ? "\n\n注意：当前编辑器有未保存修改，回滚将覆盖当前未保存的编辑内容与本地草稿缓存。"
    : "";

  try {
    await ElMessageBox.confirm(
      `确定将笔记回滚到版本 v${targetVer} 吗？\n系统会自动将当前状态另存为备份版本，本次回滚可逆。${dirtyWarning}`,
      `回滚到版本 v${targetVer}`,
      {
        type: "warning",
        confirmButtonText: "确认回滚",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }

  const targetNoteId = noteId;
  restoring.value = true;
  try {
    const restored = await restoreNoteVersionApi(targetNoteId, versionId);
    ElMessage.success(`已回滚到版本 v${targetVer}`);
    emit("restored", restored);
    if (props.noteId === targetNoteId) {
      emit("update:visible", false);
    }
  } catch (err: unknown) {
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      ElMessage.warning("目标版本或笔记已不存在，正在刷新列表");
      if (props.noteId === targetNoteId) {
        await loadVersions();
      }
    } else {
      ElMessage.error(extractApiError(err, "回滚版本失败，请稍后重试"));
    }
  } finally {
    if (props.noteId === targetNoteId) {
      restoring.value = false;
    }
  }
}

watch(
  () => props.noteId,
  () => {
    resetDrawerState();
    if (props.visible && props.noteId) {
      void loadVersions();
    }
  },
);

watch(
  () => props.visible,
  (open) => {
    if (open && props.noteId) {
      void loadVersions();
    }
  },
);

watch(
  () => props.noteUpdatedAt,
  (nextVal, prevVal) => {
    if (nextVal !== prevVal && props.visible && props.noteId && !restoring.value) {
      void loadVersions();
    }
  },
);
</script>

<template>
  <el-drawer
    :model-value="visible"
    title="版本历史"
    :size="drawerWidth"
    append-to-body
    class="version-history-drawer"
    @update:model-value="emit('update:visible', $event)"
  >
    <div class="vh-shell">
      <!-- 顶部工具栏：版本统计、刷新、视图切换、回滚操作 -->
      <div class="vh-toolbar">
        <div class="vh-toolbar-left">
          <span class="vh-count-badge">共 {{ versions.length }} 个版本</span>
          <span v-if="noteTitle" class="vh-note-name" :title="noteTitle">
            {{ noteTitle }}
          </span>
          <el-button
            size="small"
            text
            :icon="Refresh"
            :loading="listLoading"
            :disabled="!noteId || restoring"
            @click="loadVersions"
          >
            刷新
          </el-button>
        </div>

        <div class="vh-toolbar-right">
          <div class="scope-tabs" role="tablist" aria-label="版本视图模式">
            <button
              type="button"
              role="tab"
              class="scope-tab"
              :class="{ 'is-active': viewMode === 'diff' }"
              :aria-selected="viewMode === 'diff'"
              @click="viewMode = 'diff'"
            >
              <el-icon><Document /></el-icon>
              <span>行级 Diff</span>
            </button>
            <button
              type="button"
              role="tab"
              class="scope-tab"
              :class="{ 'is-active': viewMode === 'preview' }"
              :aria-selected="viewMode === 'preview'"
              @click="viewMode = 'preview'"
            >
              <el-icon><View /></el-icon>
              <span>纯预览</span>
            </button>
          </div>

          <el-button
            type="primary"
            size="small"
            :icon="RefreshLeft"
            :loading="restoring"
            :disabled="!canRestore"
            @click="handleRestoreVersion"
          >
            回滚到此版本
          </el-button>
        </div>
      </div>

      <!-- 主体双栏工作区 -->
      <div v-if="listLoading && versions.length === 0" class="vh-loading-wrap">
        <el-skeleton :rows="8" animated />
      </div>

      <div v-else-if="listError" class="vh-empty-center">
        <p class="vh-empty-title">无法加载版本历史</p>
        <p class="vh-empty-desc">{{ listError }}</p>
        <el-button type="primary" plain size="small" @click="loadVersions">重试</el-button>
      </div>

      <div v-else-if="versions.length === 0" class="vh-empty-center">
        <el-icon class="vh-empty-icon"><Clock /></el-icon>
        <p class="vh-empty-title">暂无历史版本</p>
        <p class="vh-empty-desc">
          当笔记标题或正文发生变化并保存后，系统会自动在此生成历史快照（最多保留 50 个版本）。
        </p>
      </div>

      <div v-else class="vh-workspace">
        <!-- 左侧（手机端上方）独立滚动时间线 -->
        <aside class="vh-timeline-pane" aria-label="版本时间线">
          <button
            v-for="(item, idx) in versions"
            :key="item.id"
            type="button"
            class="vh-version-item"
            :class="{ 'is-active': item.id === selectedVersionId }"
            @click="selectVersion(item.id)"
          >
            <div class="vh-item-top">
              <span class="vh-ver-tag">
                v{{ item.version_number }}
                <span v-if="idx === 0" class="vh-latest-pill">最新</span>
              </span>
              <span class="vh-item-time">{{ formatDateTime(item.created_at) }}</span>
            </div>

            <div class="vh-item-title" :title="item.title || '无标题笔记'">
              {{ item.title || "无标题笔记" }}
            </div>

            <div class="vh-item-summary">
              {{ item.change_summary || "内容更新" }}
            </div>
          </button>
        </aside>

        <!-- 右侧（手机端下方）详情与 Diff/纯预览独立滚动区 -->
        <section class="vh-detail-pane" aria-label="版本详情对比">
          <div v-if="detailLoading" class="vh-detail-loading">
            <el-skeleton :rows="8" animated />
          </div>

          <div v-else-if="detailError" class="vh-empty-center">
            <p class="vh-empty-title">加载版本详情失败</p>
            <p class="vh-empty-desc">{{ detailError }}</p>
            <el-button
              v-if="noteId && selectedVersionId"
              type="primary"
              plain
              size="small"
              @click="loadVersionDetail(noteId, selectedVersionId)"
            >
              重试
            </el-button>
          </div>

          <template v-else-if="versionDetail">
            <header class="vh-detail-header">
              <div class="vh-detail-title-row">
                <h3 class="vh-detail-title">
                  {{ versionDetail.title || "无标题笔记" }}
                </h3>
                <span class="vh-detail-ver-chip">
                  v{{ versionDetail.version_number }} · {{ versionDetail.change_summary || "内容更新" }}
                </span>
              </div>

              <div
                v-if="versionDetail.title !== versionDetail.current_title"
                class="vh-title-diff-tip"
              >
                <span>历史标题：{{ versionDetail.title || "无标题笔记" }}</span>
                <span class="vh-title-arrow">→</span>
                <span>当前标题：{{ versionDetail.current_title || "无标题笔记" }}</span>
              </div>

              <div class="vh-detail-meta-row">
                <span class="vh-detail-time">
                  快照时间：{{ formatDateTime(versionDetail.created_at) }}
                </span>

                <div v-if="viewMode === 'diff'" class="vh-diff-stats">
                  <span class="diff-stat-pill is-added">
                    +{{ versionDetail.diff_stats.added }} 新增
                  </span>
                  <span class="diff-stat-pill is-removed">
                    -{{ versionDetail.diff_stats.removed }} 删除
                  </span>
                  <span
                    v-if="
                      versionDetail.diff_stats.added === 0 &&
                      versionDetail.diff_stats.removed === 0
                    "
                    class="diff-stat-pill is-same"
                  >
                    正文与当前一致
                  </span>
                </div>
              </div>
            </header>

            <div class="vh-detail-scroll">
              <!-- 行级 Diff 模式（纯文本插值防 XSS） -->
              <div v-if="viewMode === 'diff'" class="diff-box">
                <div v-if="versionDetail.diff_lines.length === 0" class="vh-plain-empty">
                  （历史版本与当前版本正文均为空）
                </div>

                <div
                  v-for="(line, index) in versionDetail.diff_lines"
                  :key="index"
                  class="diff-line"
                  :class="{
                    'is-insert': line.type === 'insert',
                    'is-delete': line.type === 'delete',
                    'is-equal': line.type === 'equal',
                  }"
                >
                  <span class="diff-ln">{{ line.old_line ?? "" }}</span>
                  <span class="diff-ln">{{ line.new_line ?? "" }}</span>
                  <span class="diff-marker">
                    {{ line.type === "insert" ? "+" : line.type === "delete" ? "-" : " " }}
                  </span>
                  <pre class="diff-line-text">{{ line.text }}</pre>
                </div>
              </div>

              <!-- 纯预览模式（纯文本插值防 XSS） -->
              <div v-else class="preview-box">
                <pre v-if="versionDetail.content" class="preview-plain-content">{{
                  versionDetail.content
                }}</pre>
                <div v-else class="vh-plain-empty">（该版本正文为空）</div>
              </div>
            </div>
          </template>
        </section>
      </div>
    </div>
  </el-drawer>
</template>

<style>
.version-history-drawer .el-drawer__header {
  margin-bottom: 0;
  padding: 14px 18px;
  border-bottom: 1px solid var(--pkm-border);
}

.version-history-drawer .el-drawer__body {
  padding: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  min-height: 0;
}

@media (max-width: 899px) {
  .el-drawer.version-history-drawer {
    border-radius: 0 !important;
  }
}
</style>

<style scoped>
.vh-shell {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: var(--pkm-bg-paper);
}

.vh-toolbar {
  flex-shrink: 0;
  padding: 10px 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  background-color: var(--pkm-bg-list);
  border-bottom: 1px solid var(--pkm-border);
}

.vh-toolbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.vh-count-badge {
  padding: 2px 9px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.vh-note-name {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  max-width: 220px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.vh-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.vh-toolbar-right :deep(.el-button + .el-button) {
  margin-left: 0;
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
  padding: 4px 10px;
  border-radius: var(--pkm-radius-md);
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  white-space: nowrap;
}

.scope-tab:hover {
  color: var(--pkm-ink-primary);
}

.scope-tab.is-active {
  background-color: var(--pkm-bg-elevated);
  color: var(--pkm-ink-primary);
  font-weight: 600;
  box-shadow: var(--pkm-shadow-subtle);
}

.vh-loading-wrap,
.vh-detail-loading {
  padding: 20px;
}

.vh-empty-center {
  flex: 1;
  min-height: 0;
  padding: 36px 24px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  text-align: center;
  gap: 10px;
}

.vh-empty-icon {
  font-size: 28px;
  color: var(--pkm-ink-disabled);
}

.vh-empty-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.vh-empty-desc {
  margin: 0;
  max-width: 360px;
  font-size: 13px;
  line-height: 1.6;
  color: var(--pkm-ink-secondary);
}

.vh-workspace {
  flex: 1;
  min-height: 0;
  display: grid;
  grid-template-columns: 280px minmax(0, 1fr);
  overflow: hidden;
}

.vh-timeline-pane {
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 12px 10px;
  border-right: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vh-version-item {
  width: 100%;
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-elevated);
  border-radius: var(--pkm-radius-lg);
  padding: 10px 11px;
  text-align: left;
  cursor: pointer;
  display: flex;
  flex-direction: column;
  gap: 5px;
}

.vh-version-item:hover {
  border-color: var(--pkm-border-strong);
  background-color: var(--pkm-bg-elevated);
}

.vh-version-item.is-active {
  border-color: var(--pkm-accent-border);
  background-color: var(--pkm-accent-soft);
  box-shadow: inset 3px 0 0 var(--pkm-accent);
}

.vh-item-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.vh-ver-tag {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  font-size: 12px;
  font-weight: 700;
  color: var(--pkm-ink-primary);
}

.vh-latest-pill {
  padding: 1px 6px;
  border-radius: 999px;
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  font-family: var(--pkm-font-sans);
  font-size: 10px;
  font-weight: 600;
}

.vh-item-time {
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.vh-item-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.vh-item-summary {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.vh-detail-pane {
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: var(--pkm-bg-paper);
}

.vh-detail-header {
  flex-shrink: 0;
  padding: 12px 16px;
  border-bottom: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.vh-detail-title-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.vh-detail-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  min-width: 0;
  word-break: break-word;
}

.vh-detail-ver-chip {
  padding: 2px 8px;
  border-radius: var(--pkm-radius-md);
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 11px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  max-width: 100%;
  word-break: break-word;
}

.vh-title-diff-tip {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 6px 10px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-amber-soft);
  border: 1px solid rgba(180, 105, 30, 0.26);
  font-size: 12px;
  color: var(--el-color-warning-dark-2);
  word-break: break-word;
}

.vh-title-arrow {
  color: var(--pkm-amber);
  font-weight: 600;
}

.vh-detail-meta-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.vh-detail-time {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.vh-diff-stats {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.diff-stat-pill {
  padding: 2px 8px;
  border-radius: 999px;
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  font-size: 11px;
  font-weight: 600;
}

.diff-stat-pill.is-added {
  background-color: var(--pkm-success-soft);
  color: var(--pkm-success);
}

.diff-stat-pill.is-removed {
  background-color: var(--pkm-danger-soft);
  color: var(--pkm-danger);
}

.diff-stat-pill.is-same {
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-family: var(--pkm-font-sans);
  font-weight: 500;
}

.vh-detail-scroll {
  flex: 1;
  min-height: 0;
  overflow: auto;
  overscroll-behavior: contain;
  padding: 12px 16px 18px;
}

.diff-box,
.preview-box {
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  overflow: hidden;
  background-color: var(--pkm-bg-elevated);
}

.diff-line {
  display: grid;
  grid-template-columns: 44px 44px 20px minmax(0, 1fr);
  min-height: 22px;
  align-items: stretch;
  font-size: 12px;
  line-height: 1.6;
  border-left: 3px solid transparent;
}

.diff-line.is-insert {
  background-color: var(--pkm-success-soft);
  border-left-color: var(--pkm-success);
  color: var(--el-color-success-dark-2);
}

.diff-line.is-delete {
  background-color: var(--pkm-danger-soft);
  border-left-color: var(--pkm-danger);
  color: var(--el-color-danger-dark-2);
}

.diff-line.is-equal {
  background-color: var(--pkm-bg-elevated);
  color: var(--pkm-ink-primary);
}

.diff-ln {
  padding: 1px 6px;
  text-align: right;
  font-size: 11px;
  color: var(--pkm-ink-muted);
  user-select: none;
  border-right: 1px solid var(--pkm-border);
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
}

.diff-marker {
  text-align: center;
  font-weight: 700;
  user-select: none;
  padding-top: 1px;
  font-family: var(--pkm-font-mono);
}

.diff-line-text {
  margin: 0;
  padding: 1px 10px 1px 4px;
  min-width: 0;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  font-family: var(--pkm-font-mono);
  font-size: 12px;
  line-height: 1.6;
}

.preview-plain-content {
  margin: 0;
  padding: 14px 16px;
  min-width: 0;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-wrap: anywhere;
  font-family: var(--pkm-font-mono);
  font-size: 13px;
  line-height: 1.7;
  color: var(--pkm-ink-regular);
}

.vh-plain-empty {
  padding: 28px 16px;
  text-align: center;
  font-size: 13px;
  color: var(--pkm-ink-muted);
}

@media (max-width: 899px) {
  .vh-toolbar {
    padding: 10px 12px;
    gap: 8px;
  }

  .vh-note-name {
    display: none;
  }

  .vh-workspace {
    display: flex;
    flex-direction: column;
  }

  .vh-timeline-pane {
    flex: 0 0 auto;
    max-height: 36vh;
    min-height: 120px;
    border-right: none;
    border-bottom: 1px solid var(--pkm-border);
    padding: 8px 10px;
  }

  .vh-detail-pane {
    flex: 1 1 0%;
    min-height: 0;
  }

  .vh-detail-header {
    padding: 10px 12px;
  }

  .vh-detail-scroll {
    padding: 10px 12px 16px;
  }

  .diff-line {
    grid-template-columns: 34px 34px 18px minmax(0, 1fr);
  }
}
</style>
