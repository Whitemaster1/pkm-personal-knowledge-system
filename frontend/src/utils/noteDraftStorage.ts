import type { NoteDetail } from "@/api/notes";

export const NOTE_DRAFT_KEY_PREFIX = "pkm_note_draft_v1:";

export interface DraftComparableFields {
  title: string;
  content: string;
  category: number | null;
  tags: number[];
}

export interface StoredNoteDraft extends DraftComparableFields {
  userId: number;
  noteId: number;
  baseUpdatedAt: string;
  savedAt: string;
}

/**
 * 生成按用户与笔记严格隔离的 localStorage 存储键。
 */
export function buildNoteDraftKey(userId: number, noteId: number): string {
  return `${NOTE_DRAFT_KEY_PREFIX}${userId}:${noteId}`;
}

/**
 * 对比两份草稿的四字段内容（title、content、category、排序后的 tags）是否完全一致。
 */
export function areDraftFieldsEqual(
  a: DraftComparableFields,
  b: DraftComparableFields,
): boolean {
  if (a.title !== b.title) return false;
  if (a.content !== b.content) return false;
  if (a.category !== b.category) return false;

  const tagsA = [...a.tags].sort((x, y) => x - y);
  const tagsB = [...b.tags].sort((x, y) => x - y);
  if (tagsA.length !== tagsB.length) return false;

  for (let i = 0; i < tagsA.length; i += 1) {
    if (tagsA[i] !== tagsB[i]) return false;
  }
  return true;
}

/**
 * 判断本地缓存草稿是否与服务端加载的笔记详情存在差异。
 */
export function isDraftDifferentFromNote(
  draft: DraftComparableFields,
  note: NoteDetail,
): boolean {
  return !areDraftFieldsEqual(draft, {
    title: note.title,
    content: note.content,
    category: note.category,
    tags: note.tags,
  });
}

function isValidStoredDraft(
  raw: unknown,
  expectedUserId: number,
  expectedNoteId: number,
): raw is StoredNoteDraft {
  if (!raw || typeof raw !== "object") return false;
  const record = raw as Record<string, unknown>;

  if (record.userId !== expectedUserId || record.noteId !== expectedNoteId) {
    return false;
  }
  if (typeof record.title !== "string" || typeof record.content !== "string") {
    return false;
  }
  if (record.category !== null && typeof record.category !== "number") {
    return false;
  }
  if (
    !Array.isArray(record.tags) ||
    record.tags.some((item) => typeof item !== "number" || !Number.isInteger(item))
  ) {
    return false;
  }
  if (typeof record.baseUpdatedAt !== "string" || typeof record.savedAt !== "string") {
    return false;
  }
  return true;
}

/**
 * 读取指定用户和笔记的本地草稿缓存；解析失败或结构不合法时清理残余键并返回 null。
 */
export function readNoteDraft(userId: number, noteId: number): StoredNoteDraft | null {
  const key = buildNoteDraftKey(userId, noteId);
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return null;

    const parsed: unknown = JSON.parse(raw);
    if (!isValidStoredDraft(parsed, userId, noteId)) {
      localStorage.removeItem(key);
      return null;
    }
    return {
      ...parsed,
      tags: [...parsed.tags],
    };
  } catch {
    try {
      localStorage.removeItem(key);
    } catch {
      // 忽略存储访问异常
    }
    return null;
  }
}

/**
 * 将当前笔记草稿写入 localStorage（异常如容量上限时静默降级）。
 */
export function writeNoteDraft(
  payload: Omit<StoredNoteDraft, "savedAt"> & { savedAt?: string },
): void {
  try {
    const key = buildNoteDraftKey(payload.userId, payload.noteId);
    const data: StoredNoteDraft = {
      userId: payload.userId,
      noteId: payload.noteId,
      title: payload.title,
      content: payload.content,
      category: payload.category,
      tags: [...payload.tags],
      baseUpdatedAt: payload.baseUpdatedAt,
      savedAt: payload.savedAt ?? new Date().toISOString(),
    };
    localStorage.setItem(key, JSON.stringify(data));
  } catch {
    // 忽略存储空间满或隐私模式禁止写入等异常
  }
}

/**
 * 清理指定用户和笔记的本地草稿缓存。
 */
export function removeNoteDraft(userId: number, noteId: number): void {
  try {
    localStorage.removeItem(buildNoteDraftKey(userId, noteId));
  } catch {
    // 忽略存储访问异常
  }
}

/**
 * 登出或切换账号时清空全部用户的本地笔记草稿缓存。
 */
export function clearAllNoteDrafts(): void {
  try {
    const keysToRemove: string[] = [];
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i);
      if (key && key.startsWith(NOTE_DRAFT_KEY_PREFIX)) {
        keysToRemove.push(key);
      }
    }
    keysToRemove.forEach((key) => {
      localStorage.removeItem(key);
    });
  } catch {
    // 忽略存储访问异常
  }
}
