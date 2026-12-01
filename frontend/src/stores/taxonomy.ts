import { computed, ref } from "vue";
import { defineStore } from "pinia";
import {
  createCategoryApi,
  deleteCategoryApi,
  fetchCategoriesApi,
  fetchCategoryTreeApi,
  updateCategoryApi,
  type CategoryDeleteStrategy,
  type CategoryItem,
  type CategoryPayload,
  type CategoryTreeNode,
  type CategoryUpdatePayload,
} from "@/api/categories";
import {
  createTagApi,
  deleteTagApi,
  fetchTagsApi,
  updateTagApi,
  type TagItem,
  type TagPayload,
  type TagUpdatePayload,
} from "@/api/tags";

/**
 * 供 el-tree-select 使用的带禁用标记分类节点。
 */
export interface SelectableCategoryOption {
  id: number;
  name: string;
  disabled: boolean;
  children: SelectableCategoryOption[];
}

/**
 * 分类与标签状态仓库（仅负责 taxonomy 数据，不反向依赖 notes store）。
 */
export const useTaxonomyStore = defineStore("taxonomy", () => {
  const categoriesFlat = ref<CategoryItem[]>([]);
  const categoryTree = ref<CategoryTreeNode[]>([]);
  const tags = ref<TagItem[]>([]);
  const loading = ref(false);

  const categoryMap = computed(() => {
    const map = new Map<number, CategoryItem>();
    for (const item of categoriesFlat.value) {
      map.set(item.id, item);
    }
    return map;
  });

  const tagMap = computed(() => {
    const map = new Map<number, TagItem>();
    for (const item of tags.value) {
      map.set(item.id, item);
    }
    return map;
  });

  /**
   * 基于扁平分类构建邻接表，使用 BFS 收集自身及全部后代节点 ID（带 visited 防环）。
   */
  function getSelfAndDescendantIds(categoryId: number): Set<number> {
    const childrenMap = new Map<number, number[]>();
    for (const cat of categoriesFlat.value) {
      if (cat.parent !== null) {
        const list = childrenMap.get(cat.parent) ?? [];
        list.push(cat.id);
        childrenMap.set(cat.parent, list);
      }
    }

    const visited = new Set<number>();
    const queue: number[] = [categoryId];

    while (queue.length > 0) {
      const current = queue.shift()!;
      if (visited.has(current)) continue;
      visited.add(current);
      const children = childrenMap.get(current) ?? [];
      for (const childId of children) {
        if (!visited.has(childId)) {
          queue.push(childId);
        }
      }
    }

    return visited;
  }

  /**
   * 生成供 el-tree-select 使用的分类树选项；传入 excludeCategoryId 时自动禁用自身及全部子孙节点。
   */
  function getSelectableCategoryTree(
    excludeCategoryId?: number | null,
  ): SelectableCategoryOption[] {
    const blocked =
      excludeCategoryId !== undefined && excludeCategoryId !== null
        ? getSelfAndDescendantIds(excludeCategoryId)
        : new Set<number>();

    const mapNodes = (nodes: CategoryTreeNode[]): SelectableCategoryOption[] =>
      nodes.map((node) => ({
        id: node.id,
        name: node.name,
        disabled: blocked.has(node.id),
        children: mapNodes(node.children),
      }));

    return mapNodes(categoryTree.value);
  }

  /**
   * 根据分类 ID 获取分类名称，缺省返回「未分类」。
   */
  function getCategoryName(categoryId: number | null): string {
    if (categoryId === null) return "未分类";
    return categoryMap.value.get(categoryId)?.name ?? "未分类";
  }

  /**
   * 并发加载分类树、扁平分类与全部标签。
   */
  async function loadTaxonomy(): Promise<void> {
    loading.value = true;
    try {
      const [treeData, flatData, tagData] = await Promise.all([
        fetchCategoryTreeApi(),
        fetchCategoriesApi(),
        fetchTagsApi(),
      ]);
      categoryTree.value = treeData;
      categoriesFlat.value = flatData;
      tags.value = tagData;
    } finally {
      loading.value = false;
    }
  }

  async function createCategory(payload: CategoryPayload): Promise<CategoryItem> {
    const created = await createCategoryApi(payload);
    await loadTaxonomy();
    return created;
  }

  async function updateCategory(
    id: number,
    payload: CategoryUpdatePayload,
  ): Promise<CategoryItem> {
    const updated = await updateCategoryApi(id, payload);
    await loadTaxonomy();
    return updated;
  }

  async function deleteCategory(
    id: number,
    strategy?: CategoryDeleteStrategy,
  ): Promise<void> {
    await deleteCategoryApi(id, strategy);
    await loadTaxonomy();
  }

  async function createTag(payload: TagPayload): Promise<TagItem> {
    const created = await createTagApi(payload);
    await loadTaxonomy();
    return created;
  }

  async function updateTag(id: number, payload: TagUpdatePayload): Promise<TagItem> {
    const updated = await updateTagApi(id, payload);
    await loadTaxonomy();
    return updated;
  }

  async function deleteTag(id: number): Promise<void> {
    await deleteTagApi(id);
    await loadTaxonomy();
  }

  /**
   * 登出或切换账号时重置本地分类与标签缓存。
   */
  function resetState(): void {
    categoriesFlat.value = [];
    categoryTree.value = [];
    tags.value = [];
    loading.value = false;
  }

  return {
    categoriesFlat,
    categoryTree,
    tags,
    loading,
    categoryMap,
    tagMap,
    getSelfAndDescendantIds,
    getSelectableCategoryTree,
    getCategoryName,
    loadTaxonomy,
    createCategory,
    updateCategory,
    deleteCategory,
    createTag,
    updateTag,
    deleteTag,
    resetState,
  };
});
