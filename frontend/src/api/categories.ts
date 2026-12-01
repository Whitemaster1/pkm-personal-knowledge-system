import http from "./http";

/**
 * 分类基础信息（对应 /api/categories/ 扁平结构）。
 */
export interface CategoryItem {
  id: number;
  name: string;
  parent: number | null;
  order: number;
  created_at: string;
  updated_at: string;
}

/**
 * 分类树节点（对应 /api/categories/tree/ 树形结构，含有效笔记统计与子节点）。
 */
export interface CategoryTreeNode extends CategoryItem {
  note_count: number;
  children: CategoryTreeNode[];
}

export interface CategoryPayload {
  name: string;
  parent?: number | null;
  order?: number;
}

export type CategoryUpdatePayload = Partial<CategoryPayload>;

export type CategoryDeleteStrategy = "promote";

/**
 * 获取当前用户分类扁平列表（后端禁用分页，直接返回数组）。
 */
export async function fetchCategoriesApi(
  parent?: number | "null" | "none" | "0",
): Promise<CategoryItem[]> {
  const { data } = await http.get<CategoryItem[]>("/categories/", {
    params: parent !== undefined ? { parent } : undefined,
  });
  return data;
}

/**
 * 获取当前用户的完整分类树（单次查询内存建树，节点含 note_count 与 children）。
 */
export async function fetchCategoryTreeApi(): Promise<CategoryTreeNode[]> {
  const { data } = await http.get<CategoryTreeNode[]>("/categories/tree/");
  return data;
}

/**
 * 新建分类。
 */
export async function createCategoryApi(payload: CategoryPayload): Promise<CategoryItem> {
  const { data } = await http.post<CategoryItem>("/categories/", payload);
  return data;
}

/**
 * 更新分类（改名、调整父级或排序权重）。
 */
export async function updateCategoryApi(
  id: number,
  payload: CategoryUpdatePayload,
): Promise<CategoryItem> {
  const { data } = await http.patch<CategoryItem>(`/categories/${id}/`, payload);
  return data;
}

/**
 * 删除分类；存在子分类时可传 strategy="promote" 将直属子分类上移至原父级。
 */
export async function deleteCategoryApi(
  id: number,
  strategy?: CategoryDeleteStrategy,
): Promise<void> {
  await http.delete(`/categories/${id}/`, {
    params: strategy ? { strategy } : undefined,
  });
}
