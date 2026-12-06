import http from "./http";
import type {
  NoteCategoryBrief,
  NoteDetail,
  NoteTagBrief,
  PaginatedResponse,
  PaginationQueryParams,
} from "./notes";

export type TrashQueryParams = PaginationQueryParams;

export interface TrashNoteItem {
  id: number;
  title: string;
  excerpt: string;
  category_detail: NoteCategoryBrief | null;
  tags_detail: NoteTagBrief[];
  is_favorite: boolean;
  deleted_at: string;
  days_remaining: number;
  updated_at: string;
}

export interface EmptyTrashResponse {
  deleted_count: number;
}

/**
 * 分页查询当前用户回收站中的已软删除笔记（按 -deleted_at, -id 倒序）。
 */
export async function fetchTrashApi(
  params?: TrashQueryParams,
): Promise<PaginatedResponse<TrashNoteItem>> {
  const { data } = await http.get<PaginatedResponse<TrashNoteItem>>("/trash/", { params });
  return data;
}

/**
 * 从回收站恢复指定笔记；后端自动处理失效分类置空与双链重建，返回最新完整详情。
 */
export async function restoreTrashNoteApi(id: number): Promise<NoteDetail> {
  const { data } = await http.post<NoteDetail>(`/trash/${id}/restore/`, {});
  return data;
}

/**
 * 彻底物理删除单篇回收站笔记（级联清理版本历史与双链，附件保留关联置空）。
 */
export async function permanentDeleteTrashNoteApi(id: number): Promise<void> {
  await http.delete(`/trash/${id}/`);
}

/**
 * 一键清空当前用户回收站内的全部已软删除笔记。
 */
export async function emptyTrashApi(): Promise<EmptyTrashResponse> {
  const { data } = await http.delete<EmptyTrashResponse>("/trash/empty/");
  return data;
}
