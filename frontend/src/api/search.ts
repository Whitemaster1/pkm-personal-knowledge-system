import http from "./http";
import type { NoteCategoryBrief, NoteTagBrief, PaginatedResponse } from "./notes";

export interface SearchQueryParams {
  q?: string;
  category?: number | "unclassified" | "null" | "0";
  include_children?: boolean;
  tag?: number;
  is_favorite?: boolean;
  page?: number;
  page_size?: number;
}

export interface SearchResultItem {
  id: number;
  title: string;
  title_highlighted: string;
  snippet: string;
  match_count: number;
  category_detail: NoteCategoryBrief | null;
  tags_detail: NoteTagBrief[];
  is_favorite: boolean;
  updated_at: string;
}

export interface HighlightSegment {
  text: string;
  highlighted: boolean;
}

/**
 * 将后端 HTML 转义并插入 <mark>...</mark> 的字符串安全解码为纯文本片段数组，
 * 避免在模板中使用 v-html，同时保留真实字面量展示。
 */
function decodeEscapedEntities(input: string): string {
  return input
    .replace(/&lt;/g, "<")
    .replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"')
    .replace(/&#0*39;|&#x0*27;/gi, "'")
    .replace(/&amp;/g, "&");
}

/**
 * 按 <mark>...</mark> 切分高亮文本并解码 HTML 实体为纯文本分段。
 */
export function parseHighlightSegments(raw: string): HighlightSegment[] {
  if (!raw) return [];

  const segments: HighlightSegment[] = [];
  const markPattern = /<mark>([\s\S]*?)<\/mark>/gi;
  let lastIndex = 0;
  let match: RegExpExecArray | null;

  while ((match = markPattern.exec(raw)) !== null) {
    if (match.index > lastIndex) {
      const plainText = decodeEscapedEntities(raw.slice(lastIndex, match.index));
      if (plainText) {
        segments.push({ text: plainText, highlighted: false });
      }
    }
    const markedText = decodeEscapedEntities(match[1] ?? "");
    if (markedText) {
      segments.push({ text: markedText, highlighted: true });
    }
    lastIndex = match.index + match[0].length;
  }

  if (lastIndex < raw.length) {
    const tailText = decodeEscapedEntities(raw.slice(lastIndex));
    if (tailText) {
      segments.push({ text: tailText, highlighted: false });
    }
  }

  return segments;
}

/**
 * 分页全文搜索笔记（标题权重优先，支持分类/含子分类/标签/收藏筛选）。
 */
export async function searchNotesApi(
  params?: SearchQueryParams,
): Promise<PaginatedResponse<SearchResultItem>> {
  const { data } = await http.get<PaginatedResponse<SearchResultItem>>("/search/", { params });
  return data;
}
