<script setup lang="ts">
import { computed, nextTick, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, ElMessageBox, type ElTree } from "element-plus";
import {
  ArrowDown,
  Camera,
  ChatDotRound,
  Close,
  Delete,
  Document,
  Edit,
  EditPen,
  Files,
  Fold,
  Folder,
  Link,
  Loading,
  Monitor,
  Notebook,
  Plus,
  PriceTag,
  Search,
  Share,
  Star,
  StarFilled,
  SwitchButton,
  User,
} from "@element-plus/icons-vue";
import type { CategoryDeleteStrategy, CategoryTreeNode } from "@/api/categories";
import {
  extractApiError,
  NOTE_ORDERING_OPTIONS,
  type NoteOrdering,
} from "@/api/notes";
import { useNotesStore, type NoteFilterMode } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";
import PhotoCaptureDialog from "@/components/workbench/PhotoCaptureDialog.vue";

const props = defineProps<{
  isMobile: boolean;
  displayName: string;
  healthStatus: "ok" | "degraded" | "error" | "unknown";
  healthLoading?: boolean;
}>();

const emit = defineEmits<{
  selectFilter: [];
  selectNote: [id: number];
  createNote: [];
  collapseSidebar: [];
  openStatus: [];
  goProfile: [];
  logout: [];
  openCategoryDialog: [
    payload: {
      mode: "create" | "edit";
      category?: CategoryTreeNode | null;
      defaultParentId?: number | null;
    },
  ];
  openTagManager: [];
}>();

const route = useRoute();
const router = useRouter();
const taxonomyStore = useTaxonomyStore();
const notesStore = useNotesStore();

const treeRef = ref<InstanceType<typeof ElTree> | null>(null);
const photoDialogVisible = ref(false);
const isHomeRoute = computed(() => route.name === "home");

function openPhotoCaptureDialog() {
  photoDialogVisible.value = true;
}

function handlePhotoNoteSelected(noteId: number) {
  if (props.isMobile) {
    emit("collapseSidebar");
  }
  emit("selectNote", noteId);
}

watch(
  () =>
    [
      route.name,
      notesStore.filterMode,
      notesStore.selectedCategoryId,
      taxonomyStore.categoryTree,
    ] as const,
  async ([routeName, mode, catId]) => {
    await nextTick();
    if (!treeRef.value) return;
    if (routeName === "home" && mode === "category" && catId !== null) {
      treeRef.value.setCurrentKey(catId);
    } else {
      treeRef.value.setCurrentKey(undefined);
    }
  },
  { immediate: true },
);

const currentFilterLabel = computed(() => {
  switch (notesStore.filterMode) {
    case "favorite":
      return "我的收藏";
    case "unclassified":
      return "未分类";
    case "category":
      return taxonomyStore.getCategoryName(notesStore.selectedCategoryId);
    case "tag": {
      const tag =
        notesStore.selectedTagId !== null
          ? taxonomyStore.tagMap.get(notesStore.selectedTagId)
          : undefined;
      return tag ? `# ${tag.name}` : "标签筛选";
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

async function handleQuickFilter(mode: Exclude<NoteFilterMode, "category" | "tag">) {
  await notesStore.applyFilter(mode);
  emit("selectFilter");
}

async function handleNodeClick(data: CategoryTreeNode) {
  await notesStore.applyFilter("category", data.id);
  emit("selectFilter");
}

async function handleSelectTag(tagId: number) {
  await notesStore.applyFilter("tag", tagId);
  emit("selectFilter");
}

async function handleResetFilter() {
  await notesStore.resetFilter();
  emit("selectFilter");
}

async function handleGoPage(targetName: "search" | "graph" | "ai" | "trash" | "shares") {
  // 仅在手机端收起抽屉，避免 PC 端误触发折叠状态
  if (props.isMobile) {
    emit("collapseSidebar");
  }
  if (route.name === targetName) return;
  await router.push({ name: targetName });
}

function handlePageChange(nextPage: number) {
  void notesStore.setPage(nextPage);
}

function handleAccountCommand(command: string) {
  if (command === "profile") {
    emit("goProfile");
  } else if (command === "status") {
    emit("openStatus");
  } else if (command === "swagger") {
    window.open("/api/docs/", "_blank", "noopener,noreferrer");
  } else if (command === "logout") {
    emit("logout");
  }
}

async function executeDeleteCategory(id: number, strategy?: CategoryDeleteStrategy) {
  try {
    await taxonomyStore.deleteCategory(id, strategy);
    await notesStore.syncAfterCategoryDeleted(id);
    ElMessage.success("分类已删除");
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "删除分类失败"));
  }
}

async function handleDeleteCategory(cat: CategoryTreeNode) {
  const hasChildren = cat.children.length > 0;

  if (!hasChildren) {
    try {
      await ElMessageBox.confirm(
        `确定删除分类「${cat.name}」吗？该分类下的笔记不会被删除，将自动归入「未分类」。`,
        "删除分类",
        {
          type: "warning",
          confirmButtonText: "确认删除",
          cancelButtonText: "取消",
        },
      );
    } catch {
      return;
    }
    await executeDeleteCategory(cat.id);
    return;
  }

  try {
    await ElMessageBox.confirm(
      `分类「${cat.name}」下包含子分类，默认不允许直接删除。\n是否删除该分类并将直属子分类上移至上一级？`,
      "存在子分类",
      {
        type: "warning",
        confirmButtonText: "删除并上移子分类",
        cancelButtonText: "取消",
        distinguishCancelAndClose: true,
      },
    );
  } catch {
    return;
  }

  await executeDeleteCategory(cat.id, "promote");
}
</script>

<template>
  <div class="sidebar-shell">
    <!-- 侧栏顶部：PKM 品牌、账号菜单、系统状态绿点与快捷操作 -->
    <div class="sidebar-header">
      <div class="brand-account-wrap">
        <span class="brand-badge" aria-hidden="true">P</span>

        <el-dropdown trigger="click" placement="bottom-start" @command="handleAccountCommand">
          <button type="button" class="account-trigger" :title="displayName">
            <span class="brand-name">PKM</span>
            <span class="account-divider">·</span>
            <span class="account-name">{{ displayName }}</span>
            <el-icon class="account-arrow"><ArrowDown /></el-icon>
          </button>

          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item command="profile" :icon="User">
                个人中心
              </el-dropdown-item>
              <el-dropdown-item command="status" :icon="Monitor">
                系统状态弹窗
              </el-dropdown-item>
              <el-dropdown-item command="swagger" :icon="Document">
                Swagger 文档
              </el-dropdown-item>
              <el-dropdown-item divided command="logout" :icon="SwitchButton">
                <span class="logout-item-text">退出登录</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>

      <div class="sidebar-header-actions">
        <button
          type="button"
          class="icon-action-btn"
          :title="healthLoading ? '正在检测系统状态...' : '系统运行状态'"
          aria-label="系统运行状态"
          @click="emit('openStatus')"
        >
          <span class="status-dot" :class="['is-' + healthStatus, { 'is-pulsing': healthLoading }]" />
        </button>

        <button
          type="button"
          class="icon-action-btn"
          :disabled="notesStore.creating"
          title="新建笔记"
          aria-label="新建笔记"
          @click="emit('createNote')"
        >
          <el-icon><EditPen /></el-icon>
        </button>

        <button
          type="button"
          class="icon-action-btn"
          :title="isMobile ? '关闭侧栏' : '收起侧栏'"
          :aria-label="isMobile ? '关闭侧栏' : '收起侧栏'"
          @click="emit('collapseSidebar')"
        >
          <el-icon>
            <Close v-if="isMobile" />
            <Fold v-else />
          </el-icon>
        </button>
      </div>
    </div>

    <!-- 侧栏可滚动导航与当前视角极简文档列表 -->
    <div class="sidebar-scroll">
      <!-- 快捷视图 -->
      <section class="nav-section">
        <div class="section-header">
          <span class="section-title">快捷视图</span>
        </div>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': isHomeRoute && notesStore.filterMode === 'all' }"
          @click="handleQuickFilter('all')"
        >
          <el-icon class="item-icon"><Notebook /></el-icon>
          <span>全部笔记</span>
        </button>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': isHomeRoute && notesStore.filterMode === 'favorite' }"
          @click="handleQuickFilter('favorite')"
        >
          <el-icon class="item-icon"><Star /></el-icon>
          <span>我的收藏</span>
        </button>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': isHomeRoute && notesStore.filterMode === 'unclassified' }"
          @click="handleQuickFilter('unclassified')"
        >
          <el-icon class="item-icon"><Files /></el-icon>
          <span>未分类</span>
        </button>
      </section>

      <!-- 知识探索（拍照识图、全文搜索 & 知识图谱） -->
      <section class="nav-section">
        <div class="section-header">
          <span class="section-title">知识探索</span>
        </div>

        <button
          type="button"
          class="quick-item"
          data-testid="sidebar-photo-capture-btn"
          @click="openPhotoCaptureDialog"
        >
          <el-icon class="item-icon"><Camera /></el-icon>
          <span>拍照识图</span>
        </button>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': route.name === 'search' }"
          @click="handleGoPage('search')"
        >
          <el-icon class="item-icon"><Search /></el-icon>
          <span>全文搜索</span>
        </button>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': route.name === 'graph' }"
          @click="handleGoPage('graph')"
        >
          <el-icon class="item-icon"><Share /></el-icon>
          <span>知识图谱</span>
        </button>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': route.name === 'ai' }"
          @click="handleGoPage('ai')"
        >
          <el-icon class="item-icon"><ChatDotRound /></el-icon>
          <span>AI 问答</span>
        </button>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': route.name === 'trash' }"
          @click="handleGoPage('trash')"
        >
          <el-icon class="item-icon"><Delete /></el-icon>
          <span>回收站</span>
        </button>

        <button
          type="button"
          class="quick-item"
          :class="{ 'is-active': route.name === 'shares' }"
          @click="handleGoPage('shares')"
        >
          <el-icon class="item-icon"><Link /></el-icon>
          <span>分享与导入导出</span>
        </button>
      </section>

      <!-- 分类目录树 -->
      <section class="nav-section">
        <div class="section-header">
          <span class="section-title">分类目录</span>
          <el-button
            link
            size="small"
            class="section-action-btn"
            :icon="Plus"
            @click="emit('openCategoryDialog', { mode: 'create', defaultParentId: null })"
          >
            新建
          </el-button>
        </div>

        <el-tree
          ref="treeRef"
          :data="taxonomyStore.categoryTree"
          node-key="id"
          :props="{ label: 'name', children: 'children' }"
          default-expand-all
          :expand-on-click-node="false"
          :highlight-current="true"
          empty-text="暂无分类"
          @node-click="handleNodeClick"
        >
          <template #default="{ data }">
            <div class="tree-node-row">
              <div class="tree-node-main">
                <el-icon class="node-icon"><Folder /></el-icon>
                <span class="node-name" :title="(data as CategoryTreeNode).name">
                  {{ (data as CategoryTreeNode).name }}
                </span>
                <span class="node-count">{{ (data as CategoryTreeNode).note_count }}</span>
              </div>

              <div class="tree-node-actions" @click.stop>
                <el-button
                  link
                  size="small"
                  :icon="Plus"
                  title="新建子分类"
                  @click="
                    emit('openCategoryDialog', {
                      mode: 'create',
                      defaultParentId: (data as CategoryTreeNode).id,
                    })
                  "
                />
                <el-button
                  link
                  size="small"
                  :icon="Edit"
                  title="编辑分类"
                  @click="
                    emit('openCategoryDialog', {
                      mode: 'edit',
                      category: data as CategoryTreeNode,
                    })
                  "
                />
                <el-button
                  link
                  type="danger"
                  size="small"
                  :icon="Delete"
                  title="删除分类"
                  @click="handleDeleteCategory(data as CategoryTreeNode)"
                />
              </div>
            </div>
          </template>
        </el-tree>
      </section>

      <!-- 标签列表 -->
      <section class="nav-section">
        <div class="section-header">
          <span class="section-title">标签</span>
          <el-button
            link
            size="small"
            class="section-action-btn"
            :icon="PriceTag"
            @click="emit('openTagManager')"
          >
            管理
          </el-button>
        </div>

        <div v-if="taxonomyStore.tags.length === 0" class="empty-tip">
          暂无标签，点击右上角「管理」创建
        </div>

        <div v-else class="tag-list">
          <button
            v-for="tag in taxonomyStore.tags"
            :key="tag.id"
            type="button"
            class="tag-nav-item"
            :class="{
              'is-active':
                isHomeRoute &&
                notesStore.filterMode === 'tag' &&
                notesStore.selectedTagId === tag.id,
            }"
            @click="handleSelectTag(tag.id)"
          >
            <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
            <span class="tag-name" :title="tag.name">{{ tag.name }}</span>
            <span class="tag-count">{{ tag.note_count }}</span>
          </button>
        </div>
      </section>

      <!-- 当前视角极简文档列表 -->
      <section class="nav-section doc-list-section">
        <div class="section-header doc-list-header">
          <div class="doc-list-title-wrap">
            <span class="section-title doc-view-label" :title="currentFilterLabel">
              {{ currentFilterLabel }}
            </span>
            <span class="doc-total-badge">{{ notesStore.total }}</span>
            <el-button
              v-if="notesStore.filterMode !== 'all'"
              link
              size="small"
              class="reset-filter-btn"
              @click="handleResetFilter"
            >
              重置
            </el-button>
          </div>

          <el-button
            link
            size="small"
            class="section-action-btn"
            :icon="Plus"
            :loading="notesStore.creating"
            @click="emit('createNote')"
          >
            新建
          </el-button>
        </div>

        <div class="doc-list-controls">
          <el-switch
            v-if="notesStore.filterMode === 'category'"
            v-model="includeChildrenModel"
            size="small"
            active-text="含子分类"
            class="include-children-switch"
          />

          <el-select
            v-model="orderingModel"
            size="small"
            aria-label="排序方式"
            class="sidebar-ordering-select"
          >
            <el-option
              v-for="opt in NOTE_ORDERING_OPTIONS"
              :key="opt.value"
              :label="opt.label"
              :value="opt.value"
            />
          </el-select>
        </div>

        <div v-if="notesStore.listLoading && notesStore.notes.length === 0" class="doc-list-loading">
          <el-skeleton :rows="3" animated />
        </div>

        <div
          v-else-if="notesStore.notes.length === 0 && notesStore.filterMode === 'favorite'"
          class="doc-empty-card is-favorite"
        >
          <el-icon class="doc-empty-icon"><Star /></el-icon>
          <p class="doc-empty-title">暂无收藏笔记</p>
          <p class="doc-empty-desc">
            点击笔记旁的星标按钮，即可将常用文档固定到「我的收藏」
          </p>
          <div class="doc-empty-actions">
            <el-button
              type="primary"
              plain
              size="small"
              @click="handleResetFilter"
            >
              查看全部笔记
            </el-button>
            <el-button
              link
              size="small"
              type="primary"
              :disabled="notesStore.creating"
              @click="emit('createNote')"
            >
              新建收藏
            </el-button>
          </div>
        </div>

        <div v-else-if="notesStore.notes.length === 0" class="empty-tip doc-empty-tip">
          <span>当前视角暂无笔记</span>
          <div class="doc-empty-inline-actions">
            <el-button
              v-if="notesStore.filterMode !== 'all'"
              link
              size="small"
              @click="handleResetFilter"
            >
              全部笔记
            </el-button>
            <el-button
              link
              size="small"
              type="primary"
              :disabled="notesStore.creating"
              @click="emit('createNote')"
            >
              立即新建
            </el-button>
          </div>
        </div>

        <div v-else class="doc-items">
          <div
            v-for="note in notesStore.notes"
            :key="note.id"
            class="doc-item-row"
            :class="{ 'is-active': notesStore.activeNote?.id === note.id }"
          >
            <button
              type="button"
              class="doc-item-btn"
              :title="note.title || '无标题笔记'"
              @click="emit('selectNote', note.id)"
            >
              <el-icon class="doc-item-icon"><Document /></el-icon>
              <span class="doc-item-title">{{ note.title || "无标题笔记" }}</span>
            </button>

            <button
              type="button"
              class="doc-fav-btn"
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

        <div v-if="notesStore.total > notesStore.pageSize" class="sidebar-pagination">
          <el-pagination
            :current-page="notesStore.page"
            :page-size="notesStore.pageSize"
            :total="notesStore.total"
            :pager-count="5"
            size="small"
            layout="prev, pager, next"
            @current-change="handlePageChange"
          />
        </div>
      </section>
    </div>

    <PhotoCaptureDialog
      v-model:visible="photoDialogVisible"
      :is-mobile="isMobile"
      @select-note="handlePhotoNoteSelected"
    />
  </div>
</template>

<style scoped>
.sidebar-shell {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: #f7f7f5;
  color: #37352f;
}

.sidebar-header {
  flex-shrink: 0;
  height: 46px;
  padding: 0 10px 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  border-bottom: 1px solid rgba(55, 53, 47, 0.07);
}

.brand-account-wrap {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex: 1;
}

.brand-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 22px;
  height: 22px;
  flex-shrink: 0;
  border-radius: 6px;
  background-color: #2f2e2a;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.4px;
}

.brand-account-wrap :deep(.el-dropdown) {
  min-width: 0;
  flex: 1;
}

.account-trigger {
  max-width: 100%;
  border: none;
  background: transparent;
  padding: 4px 6px;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
  color: #37352f;
  cursor: pointer;
  min-width: 0;
}

.account-trigger:hover {
  background-color: rgba(55, 53, 47, 0.06);
}

.brand-name {
  font-weight: 600;
  flex-shrink: 0;
}

.account-divider {
  color: #b4b2ac;
  flex-shrink: 0;
}

.account-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #5f5e58;
  font-size: 12px;
}

.account-arrow {
  font-size: 11px;
  color: #8f8e88;
  flex-shrink: 0;
}

.logout-item-text {
  color: #dc2626;
}

.sidebar-header-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}

.icon-action-btn {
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
  padding: 0;
}

.icon-action-btn:hover:not(:disabled) {
  background-color: rgba(55, 53, 47, 0.07);
  color: #2f2e2a;
}

.icon-action-btn:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}

.status-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: #9ca3af;
}

.status-dot.is-ok {
  background-color: #10b981;
  box-shadow: 0 0 0 2px rgba(16, 185, 129, 0.18);
}

.status-dot.is-degraded {
  background-color: #f59e0b;
  box-shadow: 0 0 0 2px rgba(245, 158, 11, 0.18);
}

.status-dot.is-error {
  background-color: #ef4444;
  box-shadow: 0 0 0 2px rgba(239, 68, 68, 0.18);
}

.status-dot.is-pulsing {
  opacity: 0.6;
}

.sidebar-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 10px 8px 20px;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.nav-section {
  display: flex;
  flex-direction: column;
  gap: 2px;
  padding: 8px;
  border-radius: 12px;
  background-color: rgba(255, 255, 255, 0.52);
  border: 1px solid rgba(55, 53, 47, 0.05);
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 6px 4px;
  gap: 6px;
}

.section-title {
  font-size: 11px;
  font-weight: 600;
  color: #8f8e88;
  letter-spacing: 0.02em;
}

.section-action-btn {
  font-size: 12px;
  color: #6b6a65;
  padding: 0 4px;
}

.section-action-btn:hover {
  color: #2f2e2a;
}

.quick-item,
.tag-nav-item {
  width: 100%;
  border: none;
  background: transparent;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 8px;
  border-radius: 9px;
  font-size: 13px;
  color: #37352f;
  cursor: pointer;
  text-align: left;
}

.item-icon {
  color: #787774;
  flex-shrink: 0;
}

.quick-item:hover,
.tag-nav-item:hover {
  background-color: rgba(55, 53, 47, 0.05);
}

.quick-item.is-active,
.tag-nav-item.is-active {
  background-color: rgba(55, 53, 47, 0.09);
  color: #1f2329;
  font-weight: 600;
}

.quick-item.is-active .item-icon {
  color: #1f2329;
}

.sidebar-scroll :deep(.el-tree) {
  background-color: transparent;
  color: #37352f;
}

.sidebar-scroll :deep(.el-tree-node__content) {
  height: 30px;
  border-radius: 9px;
  background-color: transparent;
}

.sidebar-scroll :deep(.el-tree-node__content:hover) {
  background-color: rgba(55, 53, 47, 0.05);
}

.sidebar-scroll :deep(.el-tree-node.is-current > .el-tree-node__content) {
  background-color: rgba(55, 53, 47, 0.09);
  color: #1f2329;
  font-weight: 600;
}

.sidebar-scroll :deep(.el-tree__empty-text) {
  font-size: 12px;
  color: #9b9a97;
}

.tree-node-row {
  flex: 1;
  min-width: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 4px;
  padding-right: 4px;
}

.tree-node-main {
  min-width: 0;
  flex: 1;
  display: flex;
  align-items: center;
  gap: 6px;
}

.node-icon {
  color: #787774;
  flex-shrink: 0;
}

.node-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: inherit;
}

.node-count {
  font-size: 11px;
  color: #9b9a97;
  flex-shrink: 0;
}

.tree-node-actions {
  display: none;
  align-items: center;
  gap: 2px;
  flex-shrink: 0;
}

.tree-node-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.tree-node-row:hover .tree-node-actions,
.tree-node-row:focus-within .tree-node-actions {
  display: flex;
}

.tag-list {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.tag-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.tag-name {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tag-count {
  font-size: 11px;
  color: #9b9a97;
  flex-shrink: 0;
}

/* 当前视角极简文档列表 */
.doc-list-section {
  gap: 6px;
}

.doc-list-header {
  padding-bottom: 0;
}

.doc-list-title-wrap {
  display: flex;
  align-items: center;
  gap: 5px;
  min-width: 0;
  flex: 1;
}

.doc-view-label {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: #5f5e58;
}

.doc-total-badge {
  font-size: 11px;
  color: #9b9a97;
  flex-shrink: 0;
}

.reset-filter-btn {
  font-size: 11px;
  padding: 0 2px;
  flex-shrink: 0;
}

.doc-list-controls {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
  padding: 0 4px;
}

.include-children-switch {
  flex-shrink: 0;
}

.sidebar-ordering-select {
  width: 108px;
  margin-left: auto;
}

.sidebar-ordering-select :deep(.el-select__wrapper) {
  background-color: rgba(55, 53, 47, 0.04);
  box-shadow: none;
  border-radius: 9px;
  min-height: 24px;
  padding: 0 8px;
  font-size: 12px;
}

.sidebar-ordering-select :deep(.el-select__wrapper:hover) {
  background-color: rgba(55, 53, 47, 0.07);
}

.doc-list-loading {
  padding: 6px 8px;
}

.doc-items {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.doc-item-row {
  display: flex;
  align-items: center;
  gap: 2px;
  border-radius: 9px;
  padding-right: 4px;
  transition: background-color 0.15s;
}

.doc-item-row:hover {
  background-color: rgba(55, 53, 47, 0.05);
}

.doc-item-row.is-active {
  background-color: rgba(55, 53, 47, 0.09);
}

.doc-item-btn {
  flex: 1;
  min-width: 0;
  border: none;
  background: transparent;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 6px 6px 8px;
  font-size: 13px;
  color: #37352f;
  cursor: pointer;
  text-align: left;
}

.doc-item-row.is-active .doc-item-btn {
  color: #1f2329;
  font-weight: 600;
}

.doc-item-icon {
  font-size: 14px;
  color: #9b9a97;
  flex-shrink: 0;
}

.doc-item-row.is-active .doc-item-icon {
  color: #37352f;
}

.doc-item-title {
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.doc-fav-btn {
  border: none;
  background: transparent;
  padding: 3px;
  border-radius: 4px;
  color: #9b9a97;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
  opacity: 0;
  font-size: 13px;
}

.doc-item-row:hover .doc-fav-btn,
.doc-fav-btn.is-fav,
.doc-fav-btn.is-pending {
  opacity: 1;
}

.doc-fav-btn.is-fav,
.doc-fav-btn:hover:not(:disabled) {
  color: #f59e0b;
}

.doc-fav-btn:disabled {
  cursor: wait;
  opacity: 0.72;
}

.empty-tip {
  padding: 6px 8px;
  font-size: 12px;
  color: #9b9a97;
}

.doc-empty-tip {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 6px;
}

.doc-empty-inline-actions {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-shrink: 0;
}

.doc-empty-inline-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.doc-empty-card.is-favorite {
  margin: 4px 2px;
  padding: 14px 12px;
  border-radius: 10px;
  background-color: #fafaf9;
  border: 1px dashed rgba(55, 53, 47, 0.14);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 6px;
}

.doc-empty-icon {
  font-size: 20px;
  color: #f59e0b;
}

.doc-empty-title {
  margin: 0;
  font-size: 13px;
  font-weight: 600;
  color: #37352f;
}

.doc-empty-desc {
  margin: 0;
  font-size: 12px;
  line-height: 1.5;
  color: #787774;
}

.doc-empty-actions {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 4px;
}

.doc-empty-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.sidebar-pagination {
  display: flex;
  justify-content: center;
  padding-top: 4px;
}

.sidebar-pagination :deep(.el-pagination) {
  flex-wrap: wrap;
  justify-content: center;
}

.sidebar-pagination :deep(.btn-prev),
.sidebar-pagination :deep(.btn-next),
.sidebar-pagination :deep(.el-pager li) {
  background-color: transparent;
  min-width: 22px;
  height: 22px;
  line-height: 22px;
  font-size: 12px;
}

@media (hover: none), (max-width: 767px) {
  .tree-node-actions {
    display: flex;
  }

  .doc-fav-btn {
    opacity: 1;
  }
}
</style>
