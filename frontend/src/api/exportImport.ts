import axios from "axios";
import http from "./http";
import { extractApiError } from "./notes";

export const MAX_IMPORT_FILE_SIZE = 10 * 1024 * 1024;

export const ALLOWED_IMPORT_EXTENSIONS = [".md", ".zip", ".pdf"] as const;

export const ALLOWED_IMPORT_ACCEPT = ALLOWED_IMPORT_EXTENSIONS.join(",");

export interface ExportZipParams {
  category?: number;
  include_children?: boolean;
}

export interface ImportedNoteItem {
  id: number;
  title: string;
  category_id: number | null;
  source_file: string;
}

export interface ImportErrorItem {
  file: string;
  reason: string;
}

export interface ImportNotesResult {
  imported_count: number;
  skipped_count: number;
  notes: ImportedNoteItem[];
  errors: ImportErrorItem[];
}

function sanitizeFilename(name: string, fallback: string): string {
  const cleaned = name
    .replace(/[\r\n\u0000-\u001f]+/g, "")
    .replace(/^["']|["']$/g, "")
    .replace(/[/\\]+/g, "_")
    .trim();
  const safeName = cleaned === "." || cleaned === ".." ? "" : cleaned;
  return safeName || fallback;
}

/**
 * 从响应头 Content-Disposition 解析下载文件名：
 * 优先解析 RFC 5987 `filename*=UTF-8''...`，兼容 `filename="..."`。
 */
export function extractFilenameFromDisposition(
  headerValue: string | undefined,
  fallback: string,
): string {
  if (!headerValue) return fallback;

  const rfc5987Match = headerValue.match(/filename\*\s*=\s*(?:UTF-8|utf-8)'[^']*'([^;]+)/i);
  if (rfc5987Match?.[1]) {
    const rawEncoded = rfc5987Match[1].trim().replace(/^["']|["']$/g, "");
    try {
      const decoded = decodeURIComponent(rawEncoded);
      return sanitizeFilename(decoded, fallback);
    } catch {
      return sanitizeFilename(rawEncoded, fallback);
    }
  }

  const quotedMatch = headerValue.match(/filename\s*=\s*"([^"]+)"/i);
  if (quotedMatch?.[1]) {
    return sanitizeFilename(quotedMatch[1], fallback);
  }

  const plainMatch = headerValue.match(/filename\s*=\s*([^;]+)/i);
  if (plainMatch?.[1]) {
    return sanitizeFilename(plainMatch[1], fallback);
  }

  return fallback;
}

function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.style.display = "none";
  document.body.appendChild(link);
  try {
    link.click();
  } finally {
    document.body.removeChild(link);
    setTimeout(() => {
      URL.revokeObjectURL(url);
    }, 1000);
  }
}

function extractDetailFromParsed(value: unknown, depth = 0): string | null {
  if (depth > 8 || value === null || value === undefined) return null;
  if (typeof value === "string") {
    const trimmed = value.trim();
    return trimmed && !trimmed.startsWith("<") ? trimmed : null;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      const found = extractDetailFromParsed(item, depth + 1);
      if (found) return found;
    }
    return null;
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    if ("detail" in record) {
      const detailMsg = extractDetailFromParsed(record.detail, depth + 1);
      if (detailMsg) return detailMsg;
    }
    for (const val of Object.values(record)) {
      const found = extractDetailFromParsed(val, depth + 1);
      if (found) return found;
    }
  }
  return null;
}

/**
 * 解析 Blob 响应类型请求抛出的错误详情（responseType: "blob" 下后端 JSON 错误会封装在 Blob 中）。
 */
export async function parseBlobError(
  err: unknown,
  fallback = "操作失败，请稍后重试",
): Promise<string> {
  if (axios.isAxiosError(err) && err.response?.data instanceof Blob) {
    try {
      const text = (await err.response.data.text()).trim();
      if (text) {
        try {
          const parsed: unknown = JSON.parse(text);
          const msg = extractDetailFromParsed(parsed);
          if (msg) return msg;
        } catch {
          if (!text.startsWith("<")) {
            return text;
          }
        }
      }
    } catch {
      // 读取 Blob 文本失败时回退标准错误解析
    }
  }

  return extractApiError(err, fallback);
}

/**
 * 导出单篇笔记为 UTF-8 Markdown 文件（含 YAML Frontmatter）。
 */
export async function exportNoteMarkdownApi(
  noteId: number,
  fallbackTitle?: string,
): Promise<string> {
  try {
    const response = await http.get<Blob>(`/notes/${noteId}/export/md/`, {
      responseType: "blob",
      timeout: 60000,
    });
    const baseName = sanitizeFilename(fallbackTitle || "", `note-${noteId}`);
    const fallbackName = baseName.toLowerCase().endsWith(".md") ? baseName : `${baseName}.md`;
    const disposition = response.headers["content-disposition"] as string | undefined;
    const filename = extractFilenameFromDisposition(disposition, fallbackName);
    triggerBlobDownload(response.data, filename);
    return filename;
  } catch (err: unknown) {
    throw new Error(await parseBlobError(err, "导出 Markdown 失败"));
  }
}

/**
 * 导出全部或指定分类笔记为按目录树结构的 ZIP 归档。
 */
export async function exportNotesZipApi(params?: ExportZipParams): Promise<string> {
  try {
    const response = await http.get<Blob>("/export/zip/", {
      params,
      responseType: "blob",
      timeout: 60000,
    });
    const disposition = response.headers["content-disposition"] as string | undefined;
    const filename = extractFilenameFromDisposition(disposition, "pkm-notes-export.zip");
    triggerBlobDownload(response.data, filename);
    return filename;
  } catch (err: unknown) {
    throw new Error(await parseBlobError(err, "导出 ZIP 归档失败"));
  }
}

/**
 * 前端预检批量导入文件扩展名与单文件大小上限（<= 10MB）。
 */
export function validateImportFile(file: File): string | null {
  const displayName = file.name || "未命名文件";
  const name = (file.name || "").trim().toLowerCase();
  const dotIdx = name.lastIndexOf(".");
  const ext = dotIdx >= 0 ? name.slice(dotIdx) : "";
  if (
    !ext ||
    !ALLOWED_IMPORT_EXTENSIONS.includes(ext as (typeof ALLOWED_IMPORT_EXTENSIONS)[number])
  ) {
    return `不支持的文件格式「${displayName}」，仅支持 .md、.zip、.pdf`;
  }
  if (file.size <= 0) {
    return `文件「${displayName}」为空，无法导入`;
  }
  if (file.size > MAX_IMPORT_FILE_SIZE) {
    return `文件「${displayName}」超过 10MB 大小限制`;
  }
  return null;
}

/**
 * 批量上传 .md / .zip / .pdf 文件并导入为知识库笔记。
 */
export async function importNotesApi(
  files: File[],
  categoryId?: number | null,
): Promise<ImportNotesResult> {
  const formData = new FormData();
  for (const file of files) {
    formData.append("files", file);
  }
  if (typeof categoryId === "number" && Number.isInteger(categoryId) && categoryId > 0) {
    formData.append("category", String(categoryId));
  }
  const { data } = await http.post<ImportNotesResult>("/notes/import/", formData, {
    timeout: 60000,
  });
  return data;
}
