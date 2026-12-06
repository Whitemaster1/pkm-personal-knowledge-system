import axios, { type AxiosError } from "axios";
import http from "./http";

export type IndexStatus = "pending" | "processing" | "completed" | "failed";
export type StatusTagType = "primary" | "success" | "info" | "warning" | "danger";

export interface IndexStatusMetaItem {
  label: string;
  tagType: StatusTagType;
}

/**
 * AI 索引状态展示映射（仅在 /api/health/ 返回 ai_configured === true 时展示）。
 */
export const INDEX_STATUS_META: Record<IndexStatus, IndexStatusMetaItem> = {
  pending: { label: "后台处理中", tagType: "warning" },
  processing: { label: "后台处理中", tagType: "warning" },
  completed: { label: "处理完成", tagType: "success" },
  failed: { label: "处理失败", tagType: "danger" },
};

/**
 * 安全获取索引状态展示元信息，未知状态回退到 pending。
 */
export function getIndexStatusMeta(status: string): IndexStatusMetaItem {
  if (Object.prototype.hasOwnProperty.call(INDEX_STATUS_META, status)) {
    return INDEX_STATUS_META[status as IndexStatus];
  }
  return INDEX_STATUS_META.pending;
}

export type NoteOrdering =
  | "-updated_at"
  | "updated_at"
  | "-created_at"
  | "created_at"
  | "title"
  | "-title";

/**
 * 笔记排序下拉选项（与后端 OrderingFilter 白名单严格一致）。
 */
export const NOTE_ORDERING_OPTIONS: ReadonlyArray<{ value: NoteOrdering; label: string }> = [
  { value: "-updated_at", label: "最近更新" },
  { value: "updated_at", label: "最早更新" },
  { value: "-created_at", label: "最新创建" },
  { value: "created_at", label: "最早创建" },
  { value: "title", label: "标题 A-Z" },
  { value: "-title", label: "标题 Z-A" },
];

export interface NoteCategoryBrief {
  id: number;
  name: string;
}

export interface NoteTagBrief {
  id: number;
  name: string;
  color: string;
}

export interface NoteListItem {
  id: number;
  title: string;
  excerpt: string;
  category: number | null;
  category_detail: NoteCategoryBrief | null;
  tags: number[];
  tags_detail: NoteTagBrief[];
  is_favorite: boolean;
  index_status: IndexStatus;
  created_at: string;
  updated_at: string;
}

export interface NoteDetail {
  id: number;
  title: string;
  content: string;
  category: number | null;
  category_detail: NoteCategoryBrief | null;
  tags: number[];
  tags_detail: NoteTagBrief[];
  is_favorite: boolean;
  is_deleted: boolean;
  deleted_at: string | null;
  index_status: IndexStatus;
  index_error: string;
  content_hash: string;
  created_at: string;
  updated_at: string;
}

export interface PaginatedResponse<T> {
  count: number;
  next: string | null;
  previous: string | null;
  results: T[];
}

export interface PaginationQueryParams {
  page?: number;
  page_size?: number;
}

export interface NoteQueryParams {
  category?: number | "unclassified" | "null" | "0";
  include_children?: boolean;
  tag?: number;
  is_favorite?: boolean;
  ordering?: NoteOrdering;
  page?: number;
  page_size?: number;
}

export interface NoteCreatePayload {
  title?: string;
  content?: string;
  category?: number | null;
  tags?: number[];
  is_favorite?: boolean;
}

export interface NoteUpdatePayload {
  title?: string;
  content?: string;
  category?: number | null;
  tags?: number[];
  is_favorite?: boolean;
  expected_updated_at?: string;
}

export interface NoteConflictPayload {
  detail: string;
  code: "note_version_conflict";
  server_updated_at: string;
  server_note: NoteDetail;
}

export interface NoteFavoriteResponse {
  id: number;
  is_favorite: boolean;
  updated_at: string;
}

export interface NoteTitleItem {
  id: number;
  title: string;
}

export interface NoteBacklinkItem {
  id: number;
  title: string;
  excerpt: string;
  updated_at: string;
}

export interface NoteOutlinkItem {
  target_id: number | null;
  target_title: string;
  exists: boolean;
}

export interface NoteBacklinksResponse {
  note_id: number;
  backlinks: NoteBacklinkItem[];
  outlinks: NoteOutlinkItem[];
}

function extractMessageFromValue(value: unknown, depth = 0): string | null {
  if (depth > 8 || value === null || value === undefined) {
    return null;
  }

  if (typeof value === "string") {
    const trimmed = value.trim();
    if (trimmed && !trimmed.startsWith("<")) {
      return trimmed;
    }
    return null;
  }

  if (Array.isArray(value)) {
    for (const item of value) {
      const msg = extractMessageFromValue(item, depth + 1);
      if (msg) return msg;
    }
    return null;
  }

  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    if ("detail" in record) {
      const detailMsg = extractMessageFromValue(record.detail, depth + 1);
      if (detailMsg) return detailMsg;
    }
    for (const val of Object.values(record)) {
      const msg = extractMessageFromValue(val, depth + 1);
      if (msg) return msg;
    }
  }

  return null;
}

/**
 * 统一从 Axios / DRF 错误响应中提取可读中文错误提示。
 */
export function extractApiError(err: unknown, fallback = "操作失败，请稍后重试"): string {
  if (!axios.isAxiosError(err)) {
    if (err instanceof Error && err.message.trim()) {
      return err.message;
    }
    return fallback;
  }

  const extracted = extractMessageFromValue(err.response?.data);
  if (extracted) {
    return extracted;
  }

  if (!err.response) {
    return "网络连接异常，请检查后端服务是否正常";
  }

  return fallback;
}

/**
 * 判断异常是否为乐观锁 409 版本冲突响应。
 */
export function isNoteConflictError(err: unknown): err is AxiosError<NoteConflictPayload> {
  if (!axios.isAxiosError(err) || err.response?.status !== 409) {
    return false;
  }
  const data = err.response.data as Partial<NoteConflictPayload> | undefined;
  return Boolean(data && data.code === "note_version_conflict" && data.server_note);
}

/**
 * 将 ISO 8601 时间字符串格式化为紧凑的本地时间文本（同年省略年份）。
 */
export function formatDateTime(isoString?: string | null): string {
  if (!isoString) return "-";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  const pad = (n: number) => String(n).padStart(2, "0");
  const now = new Date();
  const monthDay = `${pad(date.getMonth() + 1)}-${pad(date.getDate())}`;
  const time = `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  return date.getFullYear() === now.getFullYear()
    ? `${monthDay} ${time}`
    : `${date.getFullYear()}-${monthDay} ${time}`;
}

/**
 * 分页查询当前用户未软删除的笔记列表。
 */
export async function fetchNotesApi(
  params?: NoteQueryParams,
): Promise<PaginatedResponse<NoteListItem>> {
  const { data } = await http.get<PaginatedResponse<NoteListItem>>("/notes/", { params });
  return data;
}

/**
 * 获取单篇笔记详情（含正文与最新 updated_at）。
 */
export async function fetchNoteDetailApi(id: number): Promise<NoteDetail> {
  const { data } = await http.get<NoteDetail>(`/notes/${id}/`);
  return data;
}

/**
 * 新建笔记（支持传 {} 快速创建空白草稿）。
 */
export async function createNoteApi(payload: NoteCreatePayload = {}): Promise<NoteDetail> {
  const { data } = await http.post<NoteDetail>("/notes/", payload);
  return data;
}

/**
 * 局部更新笔记（工作台保存时必传 expected_updated_at）。
 */
export async function updateNoteApi(id: number, payload: NoteUpdatePayload): Promise<NoteDetail> {
  const { data } = await http.patch<NoteDetail>(`/notes/${id}/`, payload);
  return data;
}

/**
 * 软删除笔记。
 */
export async function deleteNoteApi(id: number): Promise<void> {
  await http.delete(`/notes/${id}/`);
}

/**
 * 收藏切换或显式设置；不传 isFavorite 时发送 {} 由服务端取反。
 */
export async function toggleNoteFavoriteApi(
  id: number,
  isFavorite?: boolean,
): Promise<NoteFavoriteResponse> {
  const body = isFavorite === undefined ? {} : { is_favorite: isFavorite };
  const { data } = await http.post<NoteFavoriteResponse>(`/notes/${id}/favorite/`, body);
  return data;
}

/**
 * 轻量查询当前用户未删除笔记的标题候选列表（供 [[双链]] 联想与标题定位使用）。
 */
export async function fetchNoteTitlesApi(q?: string): Promise<NoteTitleItem[]> {
  const trimmed = q?.trim();
  const { data } = await http.get<NoteTitleItem[]>("/notes/titles/", {
    params: trimmed ? { q: trimmed } : undefined,
  });
  return data;
}

/**
 * 查询指定笔记的反向链接与出链列表。
 */
export async function fetchNoteBacklinksApi(id: number): Promise<NoteBacklinksResponse> {
  const { data } = await http.get<NoteBacklinksResponse>(`/notes/${id}/backlinks/`);
  return data;
}
