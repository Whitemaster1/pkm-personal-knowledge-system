import axios from "axios";
import http, { ACCESS_TOKEN_KEY, REFRESH_TOKEN_KEY } from "./http";
import type { IndexStatus, PaginatedResponse, PaginationQueryParams } from "./notes";

export type AiFeedbackValue = -1 | 0 | 1;
export type AiScopeCategory = number | "unclassified" | null;

export interface AiIndexStats {
  total: number;
  completed: number;
  pending: number;
  processing: number;
  failed: number;
}

export interface AiStatusResponse {
  configured: boolean;
  llm_model: string;
  embedding_model: string;
  base_url_configured: boolean;
  message: string;
  index_stats: AiIndexStats;
}

export interface ReindexNoteResponse {
  note_id: number;
  index_status: IndexStatus;
  index_error: string;
}

export interface AiChatHistoryMessage {
  role: "user" | "assistant";
  content: string;
}

export interface AiAskPayload {
  question: string;
  history?: AiChatHistoryMessage[];
  category?: AiScopeCategory;
  include_children?: boolean;
  tags?: number[];
  top_k?: number;
  stream?: boolean;
}

export interface AiScope {
  category: AiScopeCategory;
  include_children: boolean;
  tags: number[];
  top_k: number;
}

export interface AiRetrievedChunk {
  citation_index: number;
  note_id: number;
  note_title: string;
  section_path: string;
  snippet: string;
  vector_rank: number | null;
  bm25_rank: number | null;
  rrf_score: number;
}

export interface AiCitationItem {
  index: number;
  note_id: number;
  note_title: string;
  section_path: string;
}

export interface AiTraceEvent {
  retrieval_ms: number;
  scope: AiScope;
  chunks: AiRetrievedChunk[];
}

export interface AiDeltaEvent {
  content: string;
}

export interface AiDoneEvent {
  log_id: number;
  answer: string;
  citations: AiCitationItem[];
  latency_ms: number;
  retrieval_ms: number;
  model_name: string;
}

export interface AiStreamErrorEvent {
  detail: string;
  code?: string;
}

export interface AiAskResponse {
  log_id: number;
  answer: string;
  citations: AiCitationItem[];
  trace: AiTraceEvent;
  latency_ms: number;
  retrieval_ms?: number;
  model_name: string;
}

export interface AiQueryLogItem {
  id: number;
  question: string;
  answer: string;
  scope_json: AiScope;
  retrieved_chunks: AiRetrievedChunk[];
  citations: AiCitationItem[];
  model_name: string;
  latency_ms: number;
  retrieval_ms: number;
  feedback: AiFeedbackValue;
  created_at: string;
}

export interface AiFeedbackResponse {
  id: number;
  feedback: AiFeedbackValue;
}

export interface AiStreamCallbacks {
  onTrace?: (payload: AiTraceEvent) => void;
  onDelta?: (payload: AiDeltaEvent) => void;
  onDone?: (payload: AiDoneEvent) => void;
  onError?: (payload: AiStreamErrorEvent) => void;
}

export class AiApiError extends Error {
  status?: number;
  code?: string;

  constructor(message: string, status?: number, code?: string) {
    super(message);
    this.name = "AiApiError";
    this.status = status;
    this.code = code;
  }
}

export function isAbortError(err: unknown): boolean {
  if (axios.isCancel(err)) {
    return true;
  }
  if (err instanceof DOMException && err.name === "AbortError") {
    return true;
  }
  if (typeof err === "object" && err !== null && "name" in err) {
    return (err as { name?: unknown }).name === "AbortError";
  }
  return false;
}

function createAbortError(): DOMException {
  return new DOMException("已中止当前请求", "AbortError");
}

function extractMessageFromParsed(value: unknown, depth = 0): string | null {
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
      const msg = extractMessageFromParsed(item, depth + 1);
      if (msg) return msg;
    }
    return null;
  }

  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    if ("detail" in record) {
      const detailMsg = extractMessageFromParsed(record.detail, depth + 1);
      if (detailMsg) return detailMsg;
    }
    for (const val of Object.values(record)) {
      const msg = extractMessageFromParsed(val, depth + 1);
      if (msg) return msg;
    }
  }

  return null;
}

async function parseFetchError(response: Response): Promise<AiApiError> {
  const fallback = `请求失败（HTTP ${response.status}）`;
  let rawText = "";
  try {
    rawText = await response.text();
  } catch {
    return new AiApiError(fallback, response.status);
  }

  const trimmed = rawText.trim();
  if (!trimmed || trimmed.startsWith("<")) {
    return new AiApiError(fallback, response.status);
  }

  try {
    const parsed = JSON.parse(trimmed) as Record<string, unknown>;
    const message = extractMessageFromParsed(parsed) ?? fallback;
    const code = typeof parsed?.code === "string" ? parsed.code : undefined;
    return new AiApiError(message, response.status, code);
  } catch {
    return new AiApiError(trimmed, response.status);
  }
}

function clearTokensAndRedirect(): void {
  localStorage.removeItem(ACCESS_TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
  if (window.location.pathname !== "/login" && window.location.pathname !== "/register") {
    window.location.href = `/login?redirect=${encodeURIComponent(window.location.pathname + window.location.search)}`;
  }
}

// 流式请求专用单飞刷新锁，避免并发 401 重复调用 refresh
let activeRefreshPromise: Promise<string> | null = null;

async function refreshAccessTokenForStream(): Promise<string> {
  if (activeRefreshPromise) {
    return activeRefreshPromise;
  }

  const refreshToken = localStorage.getItem(REFRESH_TOKEN_KEY);
  if (!refreshToken) {
    clearTokensAndRedirect();
    throw new AiApiError("登录状态已过期，请重新登录", 401);
  }

  activeRefreshPromise = (async () => {
    try {
      const { data } = await axios.post<{ access: string; refresh?: string }>(
        "/api/auth/refresh/",
        { refresh: refreshToken },
      );
      localStorage.setItem(ACCESS_TOKEN_KEY, data.access);
      if (data.refresh) {
        localStorage.setItem(REFRESH_TOKEN_KEY, data.refresh);
      }
      return data.access;
    } catch (err: unknown) {
      clearTokensAndRedirect();
      if (axios.isAxiosError(err) && err.response?.status === 401) {
        throw new AiApiError("登录状态已过期，请重新登录", 401);
      }
      throw new AiApiError("刷新登录凭证失败，请重新登录", 401);
    } finally {
      activeRefreshPromise = null;
    }
  })();

  return activeRefreshPromise;
}

function buildAskHeaders(accessToken: string | null): Record<string, string> {
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Accept: "text/event-stream",
  };
  if (accessToken) {
    headers.Authorization = `Bearer ${accessToken}`;
  }
  return headers;
}

function dispatchSseEvent(
  eventName: string,
  dataStr: string,
  callbacks: AiStreamCallbacks,
): boolean {
  const trimmed = dataStr.trim();
  if (!trimmed || trimmed === "[DONE]") {
    return false;
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(trimmed);
  } catch {
    return false;
  }

  switch (eventName) {
    case "trace":
      callbacks.onTrace?.(parsed as AiTraceEvent);
      return false;
    case "delta":
      callbacks.onDelta?.(parsed as AiDeltaEvent);
      return false;
    case "done":
      callbacks.onDone?.(parsed as AiDoneEvent);
      return false;
    case "error":
      callbacks.onError?.(parsed as AiStreamErrorEvent);
      return true;
    default:
      return false;
  }
}

/**
 * 获取当前 AI 服务配置状态与用户活跃笔记索引统计（登录用户始终返回 200）。
 */
export async function getAiStatus(): Promise<AiStatusResponse> {
  const { data } = await http.get<AiStatusResponse>("/ai/status/");
  return data;
}

/**
 * 触发指定笔记的向量索引重建。
 */
export async function reindexNote(noteId: number): Promise<ReindexNoteResponse> {
  const { data } = await http.post<ReindexNoteResponse>(`/notes/${noteId}/reindex/`);
  return data;
}

/**
 * 分页查询当前用户的历史 AI 问答记录。
 */
export async function getAiLogs(
  params?: PaginationQueryParams,
): Promise<PaginatedResponse<AiQueryLogItem>> {
  const { data } = await http.get<PaginatedResponse<AiQueryLogItem>>("/ai/logs/", { params });
  return data;
}

/**
 * 提交单条历史问答的赞/踩反馈（1: 赞，-1: 踩，0: 取消）。
 */
export async function submitAiFeedback(
  logId: number,
  feedback: AiFeedbackValue,
): Promise<AiFeedbackResponse> {
  const { data } = await http.post<AiFeedbackResponse>(`/ai/logs/${logId}/feedback/`, {
    feedback,
  });
  return data;
}

/**
 * 发起混合检索 RAG 流式问答（基于原生 fetch + ReadableStream，支持 401 自动刷新重试一次与 AbortController 中止）。
 */
export async function askAiStream(
  payload: AiAskPayload,
  callbacks: AiStreamCallbacks,
  signal?: AbortSignal,
): Promise<void> {
  if (signal?.aborted) {
    throw createAbortError();
  }

  const requestBody = JSON.stringify({
    ...payload,
    stream: true,
  });

  const executeFetch = (token: string | null) =>
    fetch("/api/ai/ask/", {
      method: "POST",
      headers: buildAskHeaders(token),
      body: requestBody,
      signal,
    });

  let response = await executeFetch(localStorage.getItem(ACCESS_TOKEN_KEY));

  // 遇到 401 时静默刷新 Access Token 并最多重放一次，不向用户弹窗报错
  if (response.status === 401) {
    if (signal?.aborted) {
      throw createAbortError();
    }
    const newToken = await refreshAccessTokenForStream();
    if (signal?.aborted) {
      throw createAbortError();
    }
    response = await executeFetch(newToken);
    if (response.status === 401) {
      clearTokensAndRedirect();
      throw new AiApiError("登录状态已过期，请重新登录", 401);
    }
  }

  if (!response.ok) {
    throw await parseFetchError(response);
  }

  const reader = response.body?.getReader();
  if (!reader) {
    throw new AiApiError("响应流不可用，请稍后重试", response.status);
  }

  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let currentEvent = "message";
  let dataLines: string[] = [];
  let streamEndedByError = false;

  try {
    while (true) {
      if (signal?.aborted) {
        await reader.cancel().catch(() => {});
        throw createAbortError();
      }

      const { value, done } = await reader.read();

      if (signal?.aborted) {
        await reader.cancel().catch(() => {});
        throw createAbortError();
      }

      if (value) {
        buffer += decoder.decode(value, { stream: true });
      }
      if (done) {
        buffer += decoder.decode();
      }

      // 保护跨包拆分的 \r\n：若当前非结束状态且末尾为孤立 \r，暂留至下一包拼接
      buffer = buffer.replace(/\r\n/g, "\n");
      let hasTrailingCr = false;
      if (!done && buffer.endsWith("\r")) {
        hasTrailingCr = true;
        buffer = buffer.slice(0, -1);
      }
      buffer = buffer.replace(/\r/g, "\n");

      // 流结束时确保最后一帧有空行触发 flush
      if (done && (buffer.length > 0 || dataLines.length > 0)) {
        if (!buffer.endsWith("\n")) {
          buffer += "\n";
        }
        buffer += "\n";
      }

      let nlIdx = buffer.indexOf("\n");
      while (nlIdx !== -1) {
        const line = buffer.slice(0, nlIdx);
        buffer = buffer.slice(nlIdx + 1);

        if (line === "") {
          if (dataLines.length > 0) {
            const dataStr = dataLines.join("\n");
            const shouldStop = dispatchSseEvent(currentEvent, dataStr, callbacks);
            currentEvent = "message";
            dataLines = [];
            if (shouldStop) {
              streamEndedByError = true;
              await reader.cancel().catch(() => {});
              break;
            }
          } else {
            currentEvent = "message";
          }
        } else if (!line.startsWith(":")) {
          const colonIdx = line.indexOf(":");
          const field = colonIdx === -1 ? line : line.slice(0, colonIdx);
          let val = colonIdx === -1 ? "" : line.slice(colonIdx + 1);
          if (val.startsWith(" ")) {
            val = val.slice(1);
          }
          if (field === "event") {
            currentEvent = val || "message";
          } else if (field === "data") {
            dataLines.push(val);
          }
        }

        nlIdx = buffer.indexOf("\n");
      }

      if (hasTrailingCr && !done && !streamEndedByError) {
        buffer += "\r";
      }

      if (done || streamEndedByError) {
        break;
      }
    }
  } finally {
    try {
      reader.releaseLock();
    } catch {
      // ignore release errors
    }
  }
}
