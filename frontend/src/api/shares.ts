import axios from "axios";
import http from "./http";

/**
 * 公开分享访问专用独立 Axios 实例（不挂载鉴权请求头与 401 跳转拦截器），
 * 防止本地残留过期 JWT 时访问匿名分享被误重定向至 /login。
 */
const publicHttp = axios.create({
  baseURL: "/api",
  timeout: 15000,
});

export interface ShareRecord {
  id: number;
  note_id: number;
  note_title: string;
  token: string;
  share_path: string;
  has_password: boolean;
  expires_at: string | null;
  is_active: boolean;
  is_expired: boolean;
  view_count: number;
  created_at: string;
  updated_at: string;
}

export interface UpsertSharePayload {
  is_active?: boolean;
  expires_at?: string | null;
  password?: string | null;
}

export interface PublicShareTag {
  name: string;
  color: string;
}

export interface PublicSharePasswordRequiredResponse {
  requires_password: true;
  title: string;
  expires_at: string | null;
  author_name: string;
}

export interface PublicShareContentResponse {
  requires_password: false;
  title: string;
  content: string;
  rendered_html: string;
  author_name: string;
  category_name: string | null;
  tags: PublicShareTag[];
  updated_at: string;
  expires_at: string | null;
  view_count: number;
}

export type PublicShareResponse =
  | PublicSharePasswordRequiredResponse
  | PublicShareContentResponse;

/**
 * 为指定笔记创建或更新公开分享配置。
 */
export async function upsertNoteShareApi(
  noteId: number,
  payload: UpsertSharePayload = {},
): Promise<ShareRecord> {
  const { data } = await http.post<ShareRecord>(`/notes/${noteId}/share/`, payload);
  return data;
}

/**
 * 查询当前用户的全部有效公开分享列表（不分页）。
 */
export async function fetchSharesApi(): Promise<ShareRecord[]> {
  const { data } = await http.get<ShareRecord[]>("/shares/");
  return data;
}

/**
 * 局部更新单条分享配置（启停开关、过期时间、三态密码）。
 */
export async function updateShareApi(
  shareId: number,
  payload: UpsertSharePayload,
): Promise<ShareRecord> {
  const { data } = await http.patch<ShareRecord>(`/shares/${shareId}/`, payload);
  return data;
}

/**
 * 永久撤销并删除指定公开分享链接。
 */
export async function deleteShareApi(shareId: number): Promise<void> {
  await http.delete(`/shares/${shareId}/`);
}

/**
 * 匿名获取公开分享状态或正文内容（无密码或免密时直接返回正文）。
 */
export async function fetchPublicShareApi(token: string): Promise<PublicShareResponse> {
  const { data } = await publicHttp.get<PublicShareResponse>(
    `/share/${encodeURIComponent(token)}/`,
  );
  return data;
}

/**
 * 匿名提交访问密码以解锁受保护的公开分享内容。
 */
export async function verifyPublicSharePasswordApi(
  token: string,
  password: string,
): Promise<PublicShareContentResponse> {
  const { data } = await publicHttp.post<PublicShareContentResponse>(
    `/share/${encodeURIComponent(token)}/`,
    { password },
  );
  return data;
}

/**
 * 基于服务端返回的相对 share_path 拼接完整的公开访问 URL。
 */
export function buildPublicShareUrl(sharePath: string): string {
  const normalized = sharePath.startsWith("/") ? sharePath : `/${sharePath}`;
  if (typeof window === "undefined") {
    return normalized;
  }
  return `${window.location.origin}${normalized}`;
}

function fallbackCopyText(text: string): boolean {
  if (typeof document === "undefined") return false;
  const textarea = document.createElement("textarea");
  textarea.value = text;
  textarea.setAttribute("readonly", "");
  textarea.style.position = "fixed";
  textarea.style.top = "-9999px";
  textarea.style.left = "-9999px";
  textarea.style.opacity = "0";
  document.body.appendChild(textarea);
  textarea.select();
  textarea.setSelectionRange(0, text.length);

  let copied = false;
  try {
    copied = document.execCommand("copy");
  } catch {
    copied = false;
  } finally {
    document.body.removeChild(textarea);
  }
  return copied;
}

/**
 * 复制文本至剪贴板：优先使用 navigator.clipboard，非 HTTPS/权限受限时降级 textarea execCommand。
 */
export async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // 权限受限或非安全上下文时降级 execCommand
  }
  return fallbackCopyText(text);
}
