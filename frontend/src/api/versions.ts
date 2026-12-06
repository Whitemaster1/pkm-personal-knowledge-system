import http from "./http";
import type { NoteDetail } from "./notes";

export type NoteVersionDiffLineType = "equal" | "insert" | "delete";

export interface NoteVersionListItem {
  id: number;
  version_number: number;
  title: string;
  content_hash: string;
  change_summary: string;
  created_at: string;
}

export type NoteVersionItem = NoteVersionListItem;

export interface NoteVersionDiffLine {
  type: NoteVersionDiffLineType;
  text: string;
  old_line: number | null;
  new_line: number | null;
}

export interface NoteVersionDiffStats {
  added: number;
  removed: number;
}

export interface NoteVersionDetail extends NoteVersionListItem {
  note_id: number;
  content: string;
  current_title: string;
  diff_lines: NoteVersionDiffLine[];
  diff_stats: NoteVersionDiffStats;
}

/**
 * 获取指定笔记的历史版本时间线（不分页，按 -version_number 倒序）。
 */
export async function fetchNoteVersionsApi(noteId: number): Promise<NoteVersionListItem[]> {
  const { data } = await http.get<NoteVersionListItem[]>(`/notes/${noteId}/versions/`);
  return data;
}

/**
 * 获取指定版本快照详情与行级 Diff 对比（old=历史版本, new=当前最新正文）。
 */
export async function fetchNoteVersionDetailApi(
  noteId: number,
  versionId: number,
): Promise<NoteVersionDetail> {
  const { data } = await http.get<NoteVersionDetail>(
    `/notes/${noteId}/versions/${versionId}/`,
  );
  return data;
}

/**
 * 将笔记回滚到指定历史版本（事务内自动备份当前状态并联动双链），返回最新笔记详情。
 */
export async function restoreNoteVersionApi(
  noteId: number,
  versionId: number,
): Promise<NoteDetail> {
  const { data } = await http.post<NoteDetail>(
    `/notes/${noteId}/versions/${versionId}/restore/`,
    {},
  );
  return data;
}
