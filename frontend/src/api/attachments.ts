import http from "./http";
import type { PaginatedResponse } from "./notes";

export const MAX_ATTACHMENT_SIZE = 10 * 1024 * 1024;

export const ALLOWED_IMAGE_EXTENSIONS = [".png", ".jpg", ".jpeg", ".gif", ".webp"] as const;
export const ALLOWED_FILE_EXTENSIONS = [
  ".pdf",
  ".md",
  ".txt",
  ".csv",
  ".doc",
  ".docx",
  ".xls",
  ".xlsx",
  ".ppt",
  ".pptx",
  ".zip",
] as const;

export const ALLOWED_ATTACHMENT_EXTENSIONS = [
  ...ALLOWED_IMAGE_EXTENSIONS,
  ...ALLOWED_FILE_EXTENSIONS,
] as const;

export const ALLOWED_ATTACHMENT_ACCEPT = ALLOWED_ATTACHMENT_EXTENSIONS.join(",");

export const ALLOWED_IMAGE_ACCEPT = ALLOWED_IMAGE_EXTENSIONS.join(",");

export interface AttachmentItem {
  id: number;
  note: number | null;
  url: string;
  original_name: string;
  size: number;
  mime_type: string;
  is_image: boolean;
  created_at: string;
}

export interface AttachmentQueryParams {
  note?: number | "null" | "unclassified";
  is_image?: boolean;
  page?: number;
  page_size?: number;
}

/**
 * 分页获取当前用户的附件列表。
 */
export async function fetchAttachmentsApi(
  params?: AttachmentQueryParams,
): Promise<PaginatedResponse<AttachmentItem>> {
  const { data } = await http.get<PaginatedResponse<AttachmentItem>>("/attachments/", { params });
  return data;
}

/**
 * 上传单个图片或文件附件；传入有效 noteId 时自动绑定到对应笔记。
 */
export async function uploadAttachmentApi(
  file: File,
  noteId?: number | null,
): Promise<AttachmentItem> {
  const formData = new FormData();
  formData.append("file", file);
  if (typeof noteId === "number" && Number.isInteger(noteId) && noteId > 0) {
    formData.append("note", String(noteId));
  }
  const { data } = await http.post<AttachmentItem>("/attachments/", formData);
  return data;
}

/**
 * 删除指定附件（后端在事务提交后同步清理磁盘物理文件）。
 */
export async function deleteAttachmentApi(id: number): Promise<void> {
  await http.delete(`/attachments/${id}/`);
}

/**
 * 校验附件扩展名是否在允许的白名单内（与后端 ALLOWED_EXTENSIONS 对齐）；不支持时返回中文提示文案。
 */
export function validateAttachmentExtension(file: File): string | null {
  const name = (file.name || "").trim().toLowerCase();
  const dotIdx = name.lastIndexOf(".");
  const ext = dotIdx >= 0 ? name.slice(dotIdx) : "";
  if (
    !ext ||
    !ALLOWED_ATTACHMENT_EXTENSIONS.includes(ext as (typeof ALLOWED_ATTACHMENT_EXTENSIONS)[number])
  ) {
    return `不支持的文件格式「${file.name || "未命名文件"}」，仅支持图片、PDF、Office、Markdown/文本与 ZIP`;
  }
  return null;
}

/**
 * 校验附件大小是否在 10MB 上限内；超限返回中文提示文案。
 */
export function validateAttachmentSize(file: File): string | null {
  if (file.size > MAX_ATTACHMENT_SIZE) {
    return `文件「${file.name || "未命名文件"}」超过 10MB 大小限制`;
  }
  return null;
}

/**
 * 判断文件是否为受支持的图片文件（用于编辑器拖拽/粘贴上传）。
 */
export function isImageFile(file: File): boolean {
  const name = (file.name || "").toLowerCase();
  const extMatch = ALLOWED_IMAGE_EXTENSIONS.some((ext) => name.endsWith(ext));
  if (extMatch) return true;
  // 剪贴板截图可能无扩展名或名为 image.png，按 MIME 判断但排除 svg
  return (
    file.type.startsWith("image/") &&
    !file.type.toLowerCase().includes("svg")
  );
}

/**
 * 格式化文件字节数为易读文本。
 */
export function formatFileSize(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes <= 0) return "0 B";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

/**
 * 获取附件扩展名大写徽章文本。
 */
export function getAttachmentExtension(filename: string): string {
  const parts = filename.trim().split(".");
  if (parts.length <= 1) return "FILE";
  const ext = parts[parts.length - 1].toUpperCase();
  return ext.slice(0, 6) || "FILE";
}

/**
 * 构造插入到 Markdown 正文中的图片或文件链接语法。
 */
export function buildAttachmentMarkdown(
  item: Pick<AttachmentItem, "original_name" | "url" | "is_image">,
): string {
  const safeName = (item.original_name || "attachment")
    .replace(/[\r\n]+/g, " ")
    .replace(/([[\]])/g, "\\$1");
  return item.is_image ? `![${safeName}](${item.url})` : `[${safeName}](${item.url})`;
}
