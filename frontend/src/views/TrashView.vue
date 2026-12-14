<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  Delete,
  Folder,
  InfoFilled,
  Refresh,
  RefreshLeft,
  StarFilled,
} from "@element-plus/icons-vue";
import { extractApiError, formatDateTime } from "@/api/notes";
import {
  emptyTrashApi,
  fetchTrashApi,
  permanentDeleteTrashNoteApi,
  restoreTrashNoteApi,
  type TrashNoteItem,
} from "@/api/trash";
import WorkbenchPageShell from "@/components/workbench/WorkbenchPageShell.vue";
import { useAuthStore } from "@/stores/auth";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";
import { removeNoteDraft } from "@/utils/noteDraftStorage";

type RowPendingAction = "restore" | "delete";

const router = useRouter();
const authStore = useAuthStore();
const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

const items = ref<TrashNoteItem[]>([]);
const total = ref(0);
const page = ref(1);
const pageSize = ref(20);
const loading = ref(false);
const emptying = ref(false);
const errorMessage = ref<string | null>(null);
const pendingActions = reactive<Record<number, RowPendingAction | undefined>>({});

let trashRequestSeq = 0;

const hasPendingRowAction = computed(() => Object.keys(pendingActions).length > 0);

function isRowBusy(id: number): boolean {
  return Boolean(pendingActions[id]) || emptying.value;
}

function formatRetentionLabel(daysRemaining: number): string {
  if (daysRemaining <= 0) {
    return "即将过期";
  }
  return `剩余 ${daysRemaining} 天`;
}

async function loadTrash(): Promise<void> {
  const seq = ++trashRequestSeq;
  loading.value = true;
  errorMessage.value = null;

  try {
    const res = await fetchTrashApi({
      page: page.value,
      page_size: pageSize.value,
    });
    if (seq !== trashRequestSeq) return;

    if (res.results.length === 0 && page.value > 1) {
      const maxPage = Math.max(1, Math.ceil(res.count / pageSize.value));
      page.value = Math.min(page.value - 1, maxPage);
      await loadTrash();
      return;
    }

    items.value = res.results;
    total.value = res.count;
  } catch (err: unknown) {
    if (seq !== trashRequestSeq) return;
    errorMessage.value = extractApiError(err, "加载回收站失败，请稍后重试");
  } finally {
    if (seq === trashRequestSeq) {
      loading.value = false;
    }
  }
}

async function handleRestore(item: TrashNoteItem): Promise<void> {
  if (isRowBusy(item.id)) return;

  pendingActions[item.id] = "restore";
  try {
    const restored = await restoreTrashNoteApi(item.id);
    ElMessage.success(`已恢复笔记「${restored.title || "无标题笔记"}」`);

    if (items.value.length <= 1 && page.value > 1) {
      page.value -= 1;
    }

    await Promise.all([
      loadTrash(),
      notesStore.loadNotes(),
      taxonomyStore.loadTaxonomy(),
    ]);
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "恢复笔记失败"));
    await loadTrash();
  } finally {
    delete pendingActions[item.id];
  }
}

async function handlePermanentDelete(item: TrashNoteItem): Promise<void> {
  if (isRowBusy(item.id)) return;

  const title = item.title || "无标题笔记";
  try {
    await ElMessageBox.confirm(
      `确定彻底删除笔记「${title}」吗？\n此操作不可恢复，该笔记的全部历史版本与双链记录将被永久清理；关联的附件文件将继续保留在附件库中。`,
      "彻底删除笔记",
      {
        type: "warning",
        confirmButtonText: "确认彻底删除",
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger",
      },
    );
  } catch {
    return;
  }

  pendingActions[item.id] = "delete";
  try {
    await permanentDeleteTrashNoteApi(item.id);
    if (authStore.user?.id !== undefined) {
      removeNoteDraft(authStore.user.id, item.id);
    }
    ElMessage.success("已彻底删除该笔记");

    if (items.value.length <= 1 && page.value > 1) {
      page.value -= 1;
    }

    await loadTrash();
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "彻底删除笔记失败"));
    await loadTrash();
  } finally {
    delete pendingActions[item.id];
  }
}

async function handleEmptyTrash(): Promise<void> {
  if (loading.value || emptying.value || total.value === 0 || hasPendingRowAction.value) return;

  try {
    await ElMessageBox.confirm(
      `确定清空回收站中的全部 ${total.value} 篇笔记吗？\n此操作不可恢复，所有已删除笔记及其历史版本和双链记录将被永久清理；关联的附件文件将继续保留在附件库中。`,
      "清空回收站",
      {
        type: "warning",
        confirmButtonText: "确认清空",
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger",
      },
    );
  } catch {
    return;
  }

  if (hasPendingRowAction.value) return;

  emptying.value = true;
  try {
    const currentItems = [...items.value];
    const res = await emptyTrashApi();
    if (authStore.user?.id !== undefined) {
      for (const item of currentItems) {
        removeNoteDraft(authStore.user.id, item.id);
      }
    }
    ElMessage.success(`已清空回收站（共彻底删除 ${res.deleted_count} 篇笔记）`);
    page.value = 1;
    await loadTrash();
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "清空回收站失败"));
  } finally {
    emptying.value = false;
  }
}

function handlePageChange(nextPage: number): void {
  page.value = Math.max(1, nextPage);
  void loadTrash();
}

function handlePageSizeChange(nextSize: number): void {
  pageSize.value = nextSize;
  page.value = 1;
  void loadTrash();
}

async function handleGoHome(): Promise<void> {
  await router.push("/");
}

onMounted(() => {
  void loadTrash();
});

onUnmounted(() => {
  trashRequestSeq += 1;
});
</script>

<template>
  <WorkbenchPageShell page-title="回收站">
    <template #topbar-actions>
      <span class="trash-count-pill">
        共 {{ total }} 篇<span class="pill-retention">（保留 30 天）</span>
      </span>

      <el-button
        class="trash-topbar-btn trash-refresh-btn"
        size="small"
        plain
        :icon="Refresh"
        :loading="loading"
        :disabled="emptying || hasPendingRowAction"
        title="刷新回收站"
        aria-label="刷新回收站"
        @click="loadTrash"
      >
        <span class="topbar-btn-label">刷新</span>
      </el-button>

      <el-button
        class="trash-topbar-btn"
        size="small"
        type="danger"
        plain
        :icon="Delete"
        :loading="emptying"
        :disabled="loading || emptying || total === 0 || hasPendingRowAction"
        @click="handleEmptyTrash"
      >
        清空回收站
      </el-button>
    </template>

    <template #default="{ isMobile }">
      <div class="trash-page-container">
        <section class="trash-notice-bar" aria-label="回收站说明">
          <el-icon class="notice-icon"><InfoFilled /></el-icon>
          <div class="notice-body">
            <span class="notice-count-pill">共 {{ total }} 篇</span>
            <span class="notice-text">
              移入回收站的笔记默认保留 30 天。恢复笔记时会自动重建双向链接与图谱关联；彻底删除后历史版本将被清理，附件保留在附件库中。
            </span>
          </div>
        </section>

        <div class="trash-list-scroll">
          <div v-if="loading && items.length === 0" class="trash-state-box">
            <el-skeleton :rows="6" animated />
          </div>

          <div v-else-if="errorMessage" class="trash-empty-card is-error">
            <p class="empty-title">加载回收站失败</p>
            <p class="empty-desc">{{ errorMessage }}</p>
            <el-button type="primary" plain @click="loadTrash">重新加载</el-button>
          </div>

          <div v-else-if="items.length === 0" class="trash-empty-card">
            <el-icon class="empty-icon"><Delete /></el-icon>
            <p class="empty-title">回收站空空如也</p>
            <p class="empty-desc">
              被软删除的笔记会暂存在这里，方便你随时找回或彻底清理。
            </p>
            <el-button type="primary" plain size="small" @click="handleGoHome">
              返回全部笔记
            </el-button>
          </div>

          <div v-else class="trash-card-list">
            <article v-for="item in items" :key="item.id" class="trash-card">
              <div class="trash-card-header">
                <div class="trash-title-wrap">
                  <h2 class="trash-card-title" :title="item.title || '无标题笔记'">
                    {{ item.title || "无标题笔记" }}
                  </h2>
                  <el-icon v-if="item.is_favorite" class="trash-fav-icon" title="已收藏">
                    <StarFilled />
                  </el-icon>
                </div>

                <span
                  class="retention-badge"
                  :class="{ 'is-urgent': item.days_remaining <= 3 }"
                >
                  {{ formatRetentionLabel(item.days_remaining) }}
                </span>
              </div>

              <p class="trash-card-excerpt">
                {{ item.excerpt || "（无正文内容）" }}
              </p>

              <div class="trash-card-footer">
                <div class="trash-meta-row">
                  <span class="meta-chip is-category">
                    <el-icon><Folder /></el-icon>
                    <span>{{ item.category_detail?.name || "未分类" }}</span>
                  </span>

                  <span
                    v-for="tag in item.tags_detail"
                    :key="tag.id"
                    class="meta-chip is-tag"
                  >
                    <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
                    <span>{{ tag.name }}</span>
                  </span>

                  <span class="trash-deleted-time">
                    删除于 {{ formatDateTime(item.deleted_at) }}
                  </span>
                </div>

                <div class="trash-card-actions">
                  <el-button
                    size="small"
                    type="primary"
                    plain
                    :icon="RefreshLeft"
                    :loading="pendingActions[item.id] === 'restore'"
                    :disabled="isRowBusy(item.id)"
                    @click="handleRestore(item)"
                  >
                    恢复
                  </el-button>

                  <el-button
                    size="small"
                    type="danger"
                    plain
                    :icon="Delete"
                    :loading="pendingActions[item.id] === 'delete'"
                    :disabled="isRowBusy(item.id)"
                    @click="handlePermanentDelete(item)"
                  >
                    彻底删除
                  </el-button>
                </div>
              </div>
            </article>
          </div>
        </div>

        <div v-if="total > 0" class="trash-pagination-bar">
          <el-pagination
            :current-page="page"
            :page-size="pageSize"
            :page-sizes="[10, 20, 50]"
            :total="total"
            :pager-count="isMobile ? 5 : 7"
            :layout="isMobile ? 'prev, pager, next' : 'total, sizes, prev, pager, next'"
            @current-change="handlePageChange"
            @size-change="handlePageSizeChange"
          />
        </div>
      </div>
    </template>
  </WorkbenchPageShell>
</template>

<style scoped>
.trash-count-pill {
  padding: 3px 10px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}

.trash-topbar-btn + .trash-topbar-btn {
  margin-left: 0;
}

.trash-page-container {
  width: 100%;
  max-width: 940px;
  margin: 0 auto;
  padding: 20px 28px 14px;
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 14px;
  overflow: hidden;
}

.trash-notice-bar {
  flex-shrink: 0;
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  color: var(--pkm-ink-secondary);
  font-size: 13px;
  line-height: 1.55;
}

.notice-icon {
  font-size: 16px;
  color: var(--pkm-accent);
  margin-top: 2px;
  flex-shrink: 0;
}

.notice-body {
  min-width: 0;
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 4px;
}

.notice-count-pill {
  display: none;
  padding: 2px 9px;
  border-radius: 999px;
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  line-height: 1.4;
}

.notice-text {
  min-width: 0;
}

.trash-list-scroll {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 2px 2px 12px;
}

.trash-state-box {
  padding: 16px 8px;
}

.trash-empty-card {
  margin: 24px auto 0;
  max-width: 460px;
  padding: 34px 24px;
  border-radius: var(--pkm-radius-xl);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.trash-empty-card.is-error {
  border-color: rgba(184, 59, 59, 0.24);
}

.empty-icon {
  font-size: 28px;
  color: var(--pkm-ink-muted);
}

.empty-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 17px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.empty-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.6;
  color: var(--pkm-ink-secondary);
}

.trash-card-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.trash-card {
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  border-radius: var(--pkm-radius-lg);
  padding: 14px 16px;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.trash-card:hover {
  border-color: var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  box-shadow: none;
}

.trash-card-header {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}

.trash-title-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.trash-card-title {
  margin: 0;
  font-size: 15px;
  font-weight: 600;
  line-height: 1.45;
  color: var(--pkm-ink-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.trash-fav-icon {
  font-size: 14px;
  color: var(--pkm-amber);
  flex-shrink: 0;
}

.retention-badge {
  flex-shrink: 0;
  padding: 2px 9px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 11px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
}

.retention-badge.is-urgent {
  background-color: var(--pkm-danger-soft);
  color: var(--pkm-danger);
  font-weight: 600;
}

.trash-card-excerpt {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--pkm-ink-secondary);
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
  word-break: break-word;
}

.trash-card-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding-top: 2px;
}

.trash-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 8px;
  min-width: 0;
  flex: 1;
}

.meta-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
  font-size: 11px;
  color: var(--pkm-ink-secondary);
}

.tag-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.trash-deleted-time {
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.trash-card-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.trash-card-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.trash-pagination-bar {
  flex-shrink: 0;
  display: flex;
  justify-content: center;
  max-width: 100%;
  overflow-x: auto;
  padding-top: 6px;
  border-top: 1px solid var(--pkm-border);
}

@media (max-width: 899px) {
  .trash-count-pill,
  .pill-retention {
    display: none;
  }

  .trash-refresh-btn {
    width: 28px;
    padding: 0;
  }

  .topbar-btn-label {
    display: none;
  }

  .trash-refresh-btn :deep(.el-icon + span) {
    display: none;
    margin-left: 0;
  }

  .notice-count-pill {
    display: inline-flex;
    align-items: center;
  }

  .trash-page-container {
    padding: 12px 12px 10px;
    gap: 10px;
  }

  .trash-notice-bar {
    padding: 10px 12px;
    font-size: 12px;
  }

  .trash-card {
    padding: 12px;
  }

  .trash-card-footer {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }

  .trash-card-actions {
    justify-content: flex-end;
  }
}
</style>
