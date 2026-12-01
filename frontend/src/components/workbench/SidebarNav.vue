<script setup lang="ts">
import { nextTick, ref, watch } from "vue";
import { ElMessage, ElMessageBox, type ElTree } from "element-plus";
import {
  Delete,
  Edit,
  Files,
  Folder,
  Notebook,
  Plus,
  PriceTag,
  Star,
} from "@element-plus/icons-vue";
import type { CategoryDeleteStrategy, CategoryTreeNode } from "@/api/categories";
import { extractApiError } from "@/api/notes";
import { useNotesStore, type NoteFilterMode } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

const emit = defineEmits<{
  selectFilter: [];
  openCategoryDialog: [
    payload: {
      mode: "create" | "edit";
      category?: CategoryTreeNode | null;
      defaultParentId?: number | null;
    },
  ];
  openTagManager: [];
}>();

const taxonomyStore = useTaxonomyStore();
const notesStore = useNotesStore();

const treeRef = ref<InstanceType<typeof ElTree> | null>(null);

watch(
  () => [notesStore.filterMode, notesStore.selectedCategoryId, taxonomyStore.categoryTree] as const,
  async ([mode, catId]) => {
    await nextTick();
    if (!treeRef.value) return;
    if (mode === "category" && catId !== null) {
      treeRef.value.setCurrentKey(catId);
    } else {
      treeRef.value.setCurrentKey(undefined);
    }
  },
  { immediate: true },
);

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
  <div class="sidebar-nav">
    <section class="nav-section">
      <div class="section-header">
        <span class="section-title">快捷视图</span>
      </div>

      <button
        type="button"
        class="quick-item"
        :class="{ 'is-active': notesStore.filterMode === 'all' }"
        @click="handleQuickFilter('all')"
      >
        <el-icon><Notebook /></el-icon>
        <span>全部笔记</span>
      </button>

      <button
        type="button"
        class="quick-item"
        :class="{ 'is-active': notesStore.filterMode === 'favorite' }"
        @click="handleQuickFilter('favorite')"
      >
        <el-icon><Star /></el-icon>
        <span>我的收藏</span>
      </button>

      <button
        type="button"
        class="quick-item"
        :class="{ 'is-active': notesStore.filterMode === 'unclassified' }"
        @click="handleQuickFilter('unclassified')"
      >
        <el-icon><Files /></el-icon>
        <span>未分类</span>
      </button>
    </section>

    <section class="nav-section">
      <div class="section-header">
        <span class="section-title">分类目录</span>
        <el-button
          link
          type="primary"
          size="small"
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

    <section class="nav-section">
      <div class="section-header">
        <span class="section-title">标签</span>
        <el-button
          link
          type="primary"
          size="small"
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
            'is-active': notesStore.filterMode === 'tag' && notesStore.selectedTagId === tag.id,
          }"
          @click="handleSelectTag(tag.id)"
        >
          <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
          <span class="tag-name" :title="tag.name">{{ tag.name }}</span>
          <span class="tag-count">{{ tag.note_count }}</span>
        </button>
      </div>
    </section>
  </div>
</template>

<style scoped>
.sidebar-nav {
  padding: 12px 10px 20px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.nav-section {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.section-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 6px 4px;
}

.section-title {
  font-size: 12px;
  font-weight: 600;
  color: #6b7280;
}

.quick-item,
.tag-nav-item {
  width: 100%;
  border: none;
  background: transparent;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 7px 10px;
  border-radius: 6px;
  font-size: 13px;
  color: #374151;
  cursor: pointer;
  text-align: left;
  transition: background-color 0.15s, color 0.15s;
}

.quick-item:hover,
.tag-nav-item:hover {
  background-color: #f3f4f6;
}

.quick-item.is-active,
.tag-nav-item.is-active {
  background-color: #eff6ff;
  color: #1d4ed8;
  font-weight: 600;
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
  color: #6b7280;
  flex-shrink: 0;
}

.node-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: 13px;
  color: #1f2937;
}

.node-count {
  font-size: 12px;
  color: #9ca3af;
  flex-shrink: 0;
}

.tree-node-actions {
  display: flex;
  align-items: center;
  gap: 2px;
  opacity: 0;
  transition: opacity 0.15s;
  flex-shrink: 0;
}

.tree-node-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.tree-node-row:hover .tree-node-actions {
  opacity: 1;
}

.sidebar-nav :deep(.el-tree-node.is-current > .el-tree-node__content) {
  background-color: #eff6ff;
  color: #1d4ed8;
  border-radius: 6px;
}

.sidebar-nav :deep(.el-tree-node__content) {
  height: 30px;
  border-radius: 6px;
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
  font-size: 12px;
  color: #9ca3af;
  flex-shrink: 0;
}

.empty-tip {
  padding: 8px 10px;
  font-size: 12px;
  color: #9ca3af;
}

@media (hover: none), (max-width: 767px) {
  .tree-node-actions {
    opacity: 1;
  }
}
</style>
