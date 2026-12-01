import http from "./http";

/**
 * 标签颜色校验正则（#RRGGBB 十六进制格式）。
 */
export const TAG_COLOR_REGEX = /^#[0-9A-Fa-f]{6}$/;

/**
 * 预设 8 色色板（兼顾浅色背景可读性）。
 */
export const TAG_PRESET_COLORS = [
  "#3B82F6", // 蓝
  "#10B981", // 绿
  "#8B5CF6", // 紫
  "#F59E0B", // 琥珀
  "#EF4444", // 红
  "#EC4899", // 粉
  "#06B6D4", // 青
  "#6B7280", // 灰
] as const;

export interface TagItem {
  id: number;
  name: string;
  color: string;
  note_count: number;
  created_at: string;
  updated_at: string;
}

export interface TagPayload {
  name: string;
  color?: string;
}

export type TagUpdatePayload = Partial<TagPayload>;

/**
 * 获取当前用户的全部标签（后端禁用分页，支持可选 search 模糊过滤）。
 */
export async function fetchTagsApi(search?: string): Promise<TagItem[]> {
  const trimmed = search?.trim();
  const { data } = await http.get<TagItem[]>("/tags/", {
    params: trimmed ? { search: trimmed } : undefined,
  });
  return data;
}

/**
 * 新建标签。
 */
export async function createTagApi(payload: TagPayload): Promise<TagItem> {
  const { data } = await http.post<TagItem>("/tags/", payload);
  return data;
}

/**
 * 更新标签名称或颜色。
 */
export async function updateTagApi(id: number, payload: TagUpdatePayload): Promise<TagItem> {
  const { data } = await http.patch<TagItem>(`/tags/${id}/`, payload);
  return data;
}

/**
 * 删除标签（仅解绑笔记关联，不删除笔记）。
 */
export async function deleteTagApi(id: number): Promise<void> {
  await http.delete(`/tags/${id}/`);
}
