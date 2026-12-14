<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import axios from "axios";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  Check,
  Clock,
  Delete,
  Download,
  Expand,
  Files,
  Fold,
  Folder,
  Loading,
  MagicStick,
  Menu,
  MoreFilled,
  Paperclip,
  Picture,
  Plus,
  PriceTag,
  Printer,
  RefreshRight,
  Share,
  Star,
  StarFilled,
  WarningFilled,
} from "@element-plus/icons-vue";
import {
  MdEditor,
  NormalToolbar,
  type ExposeParam,
  type ToolbarNames,
  type UploadImgCallBack,
} from "md-editor-v3";
import {
  AiApiError,
  getNoteOcrInfo,
  reindexNote,
  reocrNoteWithVision,
  suggestNoteTags,
  type NoteOcrInfoResponse,
  type RelatedNoteItem,
  type TagSuggestionItem,
} from "@/api/ai";
import {
  ALLOWED_IMAGE_ACCEPT,
  buildAttachmentMarkdown,
  isImageFile,
  uploadAttachmentApi,
  validateAttachmentSize,
  type AttachmentItem,
} from "@/api/attachments";
import {
  extractApiError,
  fetchNoteDetailApi,
  fetchNoteTitlesApi,
  formatDateTime,
  getIndexStatusMeta,
  type IndexStatus,
  type NoteDetail,
  type NoteTitleItem,
} from "@/api/notes";
import { exportNoteMarkdownApi } from "@/api/exportImport";
import { useAppStore } from "@/stores/app";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";
import AttachmentDrawer from "./AttachmentDrawer.vue";
import BacklinksPanel from "./BacklinksPanel.vue";
import RelatedNotesPanel from "./RelatedNotesPanel.vue";
import ShareNoteDialog from "./ShareNoteDialog.vue";
import VersionHistoryDrawer from "./VersionHistoryDrawer.vue";
import WikiLinkSuggestPopover from "./WikiLinkSuggestPopover.vue";
import { sanitizeWikiLinks } from "./wikiLinkSanitizer";

const props = withDefaults(
  defineProps<{
    showAiStatus: boolean;
    isMobile: boolean;
    sidebarCollapsed: boolean;
    breadcrumb: string;
    listCollapsed?: boolean;
    hasListPane?: boolean;
  }>(),
  {
    listCollapsed: false,
    hasListPane: false,
  },
);

const emit = defineEmits<{
  toggleSidebar: [];
  toggleListPane: [];
  openMobileDrawer: [];
  backToList: [];
  createNote: [];
}>();

const router = useRouter();
const appStore = useAppStore();
const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();
const titleRef = ref<HTMLTextAreaElement | null>(null);
const mdEditorRef = ref<ExposeParam | null>(null);
const toolbarImageInputRef = ref<HTMLInputElement | null>(null);
const attachmentDrawerVisible = ref(false);
const attachmentRefreshKey = ref(0);
const versionDrawerVisible = ref(false);
const shareDialogVisible = ref(false);
const exportingMd = ref(false);
const activeUploadCount = ref(0);
const uploadingEditorImage = computed(() => activeUploadCount.value > 0);
const editorPreview = ref(!props.isMobile);
let titleResizeObserver: ResizeObserver | null = null;

// ==================== 源码 [[ 双链联想状态 ====================
type CmEditorView = NonNullable<ReturnType<ExposeParam["getEditorView"]>>;

const wikiSuggestVisible = ref(false);
const wikiSuggestLoading = ref(false);
const wikiSuggestItems = ref<NoteTitleItem[]>([]);
const wikiSuggestQuery = ref("");
const wikiSuggestActiveIndex = ref(0);
const wikiSuggestPosition = ref({ top: 0, left: 0, width: 296 });
const backlinksRefreshKey = ref(0);

let activeEditorView: CmEditorView | null = null;
let wikiTriggerFrom: number | null = null;
let wikiDismissedTriggerFrom: number | null = null;
let wikiIsComposing = false;
let wikiSuggestSeq = 0;
let wikiLastRequestedQuery: string | null = null;
let wikiDebounceTimer: ReturnType<typeof setTimeout> | null = null;
let wikiBlurTimer: ReturnType<typeof setTimeout> | null = null;
let openingWikiTitle = false;
let savingStartNoteId: number | null = null;
let savingStartUpdatedAt: string | null = null;

function clearWikiTimers() {
  if (wikiDebounceTimer !== null) {
    clearTimeout(wikiDebounceTimer);
    wikiDebounceTimer = null;
  }
  if (wikiBlurTimer !== null) {
    clearTimeout(wikiBlurTimer);
    wikiBlurTimer = null;
  }
}

function closeWikiSuggest(markDismissed = false) {
  if (wikiDebounceTimer !== null) {
    clearTimeout(wikiDebounceTimer);
    wikiDebounceTimer = null;
  }
  if (markDismissed && wikiTriggerFrom !== null) {
    wikiDismissedTriggerFrom = wikiTriggerFrom;
  }
  wikiSuggestVisible.value = false;
  wikiSuggestLoading.value = false;
  wikiTriggerFrom = null;
  wikiLastRequestedQuery = null;
  wikiSuggestSeq += 1;
}

/**
 * 检测当前光标是否处于 fenced code block（``` / ~~~）或行内反引号（`...`）内。
 */
function isInsideCodeContext(view: CmEditorView, pos: number, openIdxInLine: number): boolean {
  const doc = view.state.doc;
  const curLine = doc.lineAt(pos);

  let fenceChar: "`" | "~" | null = null;
  let fenceLen = 0;
  for (let lineNo = 1; lineNo < curLine.number; lineNo += 1) {
    const text = doc.line(lineNo).text;
    const match = text.match(/^\s*(`{3,}|~{3,})(.*)$/);
    if (!match) continue;
    const marker = match[1];
    const ch = marker[0] as "`" | "~";
    const len = marker.length;
    if (!fenceChar) {
      // 反引号围栏若 info string 内仍包含反引号（如 ```[[fake]]```），实为行内代码而非围栏
      if (ch === "`" && match[2].includes("`")) {
        continue;
      }
      fenceChar = ch;
      fenceLen = len;
    } else if (ch === fenceChar && len >= fenceLen && match[2].trim() === "") {
      fenceChar = null;
      fenceLen = 0;
    }
  }

  if (fenceChar !== null) {
    return true;
  }

  // 若当前行本身为围栏起始行（如 ```ts [[），视为代码块语境；单行三反引号行内代码交由下方扫描处理
  const curFenceMatch = curLine.text.match(/^\s*(`{3,}|~{3,})(.*)$/);
  if (curFenceMatch) {
    const curMarker = curFenceMatch[1];
    if (!(curMarker[0] === "`" && curFenceMatch[2].includes("`"))) {
      return true;
    }
  }

  // 扫描当前行 openIdx 之前的行内反引号段
  const prefix = curLine.text.slice(0, openIdxInLine);
  let inlineTickLen = 0;
  let i = 0;
  while (i < prefix.length) {
    if (inlineTickLen === 0 && prefix[i] === "\\") {
      i += 2;
      continue;
    }
    if (prefix[i] === "`") {
      let count = 0;
      while (i < prefix.length && prefix[i] === "`") {
        count += 1;
        i += 1;
      }
      if (inlineTickLen === 0) {
        inlineTickLen = count;
      } else if (inlineTickLen === count) {
        inlineTickLen = 0;
      }
      continue;
    }
    i += 1;
  }

  return inlineTickLen > 0;
}

function updateWikiPopoverCoords(
  view: CmEditorView,
  pos: number,
  triggerFrom: number,
): boolean {
  const rect = view.coordsAtPos(pos) ?? view.coordsAtPos(triggerFrom);
  if (!rect) return false;
  if (rect.bottom < 0 || rect.top > window.innerHeight) return false;

  const width = Math.min(300, Math.max(220, window.innerWidth - 16));
  const left = Math.max(8, Math.min(rect.left, window.innerWidth - width - 8));
  const estimatedHeight = 256;

  let top: number;
  if (rect.bottom + 6 + estimatedHeight <= window.innerHeight - 8) {
    top = rect.bottom + 6;
  } else if (rect.top - 6 - estimatedHeight >= 8) {
    top = rect.top - estimatedHeight - 6;
  } else {
    top =
      window.innerHeight - rect.bottom >= rect.top
        ? Math.min(window.innerHeight - estimatedHeight - 8, rect.bottom + 6)
        : 8;
  }

  wikiSuggestPosition.value = { top, left, width };
  return true;
}

function requestWikiSuggestions(query: string, resetIndex: boolean) {
  if (wikiDebounceTimer !== null) {
    clearTimeout(wikiDebounceTimer);
  }
  wikiDebounceTimer = setTimeout(async () => {
    wikiDebounceTimer = null;
    const seq = ++wikiSuggestSeq;
    wikiSuggestLoading.value = true;
    try {
      const list = await fetchNoteTitlesApi(query);
      if (seq !== wikiSuggestSeq || !wikiSuggestVisible.value) return;
      const currentId = notesStore.activeNote?.id;
      const filtered =
        currentId !== undefined ? list.filter((item) => item.id !== currentId) : list;
      wikiSuggestItems.value = filtered;
      if (resetIndex) {
        wikiSuggestActiveIndex.value = 0;
      } else if (wikiSuggestActiveIndex.value >= filtered.length) {
        wikiSuggestActiveIndex.value = Math.max(0, filtered.length - 1);
      }
    } catch {
      if (seq !== wikiSuggestSeq) return;
      wikiSuggestItems.value = [];
    } finally {
      if (seq === wikiSuggestSeq) {
        wikiSuggestLoading.value = false;
      }
    }
  }, 150);
}

function syncWikiTrigger(view: CmEditorView, resetActiveIndex = true) {
  if (wikiIsComposing || view.compositionStarted) return;
  if (!view.hasFocus && !wikiSuggestVisible.value) return;

  const sel = view.state.selection.main;
  if (!sel.empty) {
    closeWikiSuggest();
    return;
  }

  const pos = sel.head;
  const line = view.state.doc.lineAt(pos);
  const beforeCursor = line.text.slice(0, pos - line.from);
  const openIdx = beforeCursor.lastIndexOf("[[");
  if (openIdx === -1) {
    wikiDismissedTriggerFrom = null;
    closeWikiSuggest();
    return;
  }

  const afterOpen = beforeCursor.slice(openIdx + 2);
  if (afterOpen.includes("]]") || afterOpen.includes("[")) {
    wikiDismissedTriggerFrom = null;
    closeWikiSuggest();
    return;
  }

  const triggerFrom = line.from + openIdx;
  if (triggerFrom === wikiDismissedTriggerFrom) {
    return;
  }
  wikiDismissedTriggerFrom = null;

  if (isInsideCodeContext(view, pos, openIdx)) {
    closeWikiSuggest();
    return;
  }

  if (!updateWikiPopoverCoords(view, pos, triggerFrom)) {
    closeWikiSuggest();
    return;
  }

  const trimmedQuery = afterOpen.trim();
  const queryChanged = trimmedQuery !== wikiLastRequestedQuery;
  const wasHidden = !wikiSuggestVisible.value;

  wikiTriggerFrom = triggerFrom;
  wikiSuggestQuery.value = trimmedQuery;
  wikiSuggestVisible.value = true;

  if (wasHidden || queryChanged) {
    wikiLastRequestedQuery = trimmedQuery;
    requestWikiSuggestions(trimmedQuery, resetActiveIndex || queryChanged);
  }
}

function insertWikiSuggestion(item: NoteTitleItem) {
  const view = activeEditorView;
  if (!view) return;

  const sel = view.state.selection.main;
  const pos = sel.head;
  const line = view.state.doc.lineAt(pos);
  const beforeCursor = line.text.slice(0, pos - line.from);
  const openIdx = beforeCursor.lastIndexOf("[[");
  if (openIdx === -1) {
    closeWikiSuggest();
    return;
  }

  const triggerFrom = line.from + openIdx;
  const afterCursor = line.text.slice(pos - line.from);
  const hasRightBrackets = afterCursor.startsWith("]]");
  const replaceTo = hasRightBrackets ? pos + 2 : pos;
  const inserted = `[[${item.title}]]`;

  view.dispatch({
    changes: { from: triggerFrom, to: replaceTo, insert: inserted },
    selection: { anchor: triggerFrom + inserted.length },
    scrollIntoView: true,
  });

  wikiDismissedTriggerFrom = null;
  closeWikiSuggest();
  view.focus();
}

function handleEditorKeydownCapture(e: KeyboardEvent) {
  if (!wikiSuggestVisible.value) return;
  if (e.isComposing || e.keyCode === 229 || wikiIsComposing || activeEditorView?.compositionStarted) {
    return;
  }

  const total = wikiSuggestItems.value.length;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    e.stopPropagation();
    if (total > 0) {
      wikiSuggestActiveIndex.value = (wikiSuggestActiveIndex.value + 1) % total;
    }
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    e.stopPropagation();
    if (total > 0) {
      wikiSuggestActiveIndex.value = (wikiSuggestActiveIndex.value - 1 + total) % total;
    }
  } else if (e.key === "Enter" || e.key === "Tab") {
    if (total > 0) {
      e.preventDefault();
      e.stopPropagation();
      const chosen = wikiSuggestItems.value[wikiSuggestActiveIndex.value];
      if (chosen) {
        insertWikiSuggestion(chosen);
      }
    } else if (e.key === "Enter") {
      closeWikiSuggest();
    }
  } else if (e.key === "Escape") {
    // 不阻断 Escape 传递，以便 CodeMirror 同步关闭可能隐藏着的原生补全菜单（避免后续 Enter 误插入 []()）
    closeWikiSuggest(true);
  }
}

// 工具栏显式排除 prettier / mermaid / github 等可能引入复杂外链或冗余按钮的项；索引 0 对应 #defToolbars 图片上传按钮
// 移动端 (<900px) 使用 previewOnly 全宽单栏切换预览，避免左右 50%/50% 分屏挤压；PC 端保留分屏预览与纯预览按钮
const editorToolbars = computed<ToolbarNames[]>(() => [
  "bold",
  "underline",
  "italic",
  "strikeThrough",
  "-",
  "title",
  "quote",
  "unorderedList",
  "orderedList",
  "task",
  "-",
  "codeRow",
  "code",
  "katex",
  "link",
  0,
  "table",
  "-",
  "revoke",
  "next",
  "=",
  "pageFullscreen",
  "fullscreen",
  ...(props.isMobile
    ? (["previewOnly"] as ToolbarNames[])
    : (["preview", "previewOnly"] as ToolbarNames[])),
  "catalog",
]);

function adjustTitleHeight() {
  const el = titleRef.value;
  if (!el) return;
  el.style.height = "auto";
  el.style.height = `${el.scrollHeight}px`;
}

function handleTitleInput(e: Event) {
  const el = e.target as HTMLTextAreaElement;
  if (/[\r\n]/.test(el.value)) {
    // 标题不允许换行，清理粘贴带入的换行符
    const sanitized = el.value.replace(/[\r\n]+/g, " ");
    notesStore.draft.title = sanitized;
    el.value = sanitized;
  }
  adjustTitleHeight();
}

function handleTitleEnter(e: KeyboardEvent) {
  // 中文输入法（IME）拼字选词按 Enter 时不拦截，避免打断输入并误跳转焦点
  if (e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  mdEditorRef.value?.focus();
}

watch(
  () => notesStore.draft.title,
  async () => {
    await nextTick();
    adjustTitleHeight();
  },
  { flush: "post" },
);

watch(
  titleRef,
  (el, _prev, onCleanup) => {
    if (!el) return;
    adjustTitleHeight();
    if (typeof ResizeObserver !== "undefined") {
      titleResizeObserver = new ResizeObserver(() => {
        adjustTitleHeight();
      });
      titleResizeObserver.observe(el);
      onCleanup(() => {
        titleResizeObserver?.disconnect();
        titleResizeObserver = null;
      });
    }
  },
  { flush: "post" },
);

watch(
  () => props.isMobile,
  (mobile) => {
    const nextPreview = !mobile;
    editorPreview.value = nextPreview;
    mdEditorRef.value?.togglePreview(nextPreview);
  },
);

watch(
  mdEditorRef,
  (editor, _prev, onCleanup) => {
    if (!editor) {
      activeEditorView = null;
      closeWikiSuggest();
      return;
    }
    const nextPreview = !props.isMobile && editorPreview.value;
    editor.togglePreview(nextPreview);
    editor.on("preview", (status) => {
      editorPreview.value = status;
    });

    const view = editor.getEditorView();
    if (!view) return;
    activeEditorView = view;

    const onCompositionStart = () => {
      wikiIsComposing = true;
    };
    const onCompositionEnd = () => {
      wikiIsComposing = false;
      requestAnimationFrame(() => {
        if (activeEditorView === view) {
          syncWikiTrigger(view, true);
        }
      });
    };
    const onInputOrPointer = () => {
      if (wikiBlurTimer !== null) {
        clearTimeout(wikiBlurTimer);
        wikiBlurTimer = null;
      }
      syncWikiTrigger(view, true);
    };
    const onKeyup = (e: KeyboardEvent) => {
      if (
        wikiSuggestVisible.value &&
        (e.key === "ArrowUp" ||
          e.key === "ArrowDown" ||
          e.key === "Enter" ||
          e.key === "Tab" ||
          e.key === "Escape")
      ) {
        return;
      }
      syncWikiTrigger(view, true);
    };
    const onBlur = () => {
      if (wikiBlurTimer !== null) {
        clearTimeout(wikiBlurTimer);
      }
      wikiBlurTimer = setTimeout(() => {
        wikiBlurTimer = null;
        if (!view.hasFocus) {
          closeWikiSuggest();
        }
      }, 120);
    };
    const onScrollOrResize = () => {
      if (!wikiSuggestVisible.value || wikiTriggerFrom === null) return;
      const pos = view.state.selection.main.head;
      if (!updateWikiPopoverCoords(view, pos, wikiTriggerFrom)) {
        closeWikiSuggest();
      }
    };

    const contentDOM = view.contentDOM;
    const scrollDOM = view.scrollDOM;
    const canvasScroll = contentDOM.closest(".doc-canvas-scroll");

    contentDOM.addEventListener("keydown", handleEditorKeydownCapture, { capture: true });
    contentDOM.addEventListener("compositionstart", onCompositionStart);
    contentDOM.addEventListener("compositionend", onCompositionEnd);
    contentDOM.addEventListener("input", onInputOrPointer);
    contentDOM.addEventListener("keyup", onKeyup);
    contentDOM.addEventListener("mouseup", onInputOrPointer);
    contentDOM.addEventListener("blur", onBlur);
    scrollDOM.addEventListener("scroll", onScrollOrResize, { passive: true });
    canvasScroll?.addEventListener("scroll", onScrollOrResize, { passive: true });
    window.addEventListener("resize", onScrollOrResize, { passive: true });

    onCleanup(() => {
      contentDOM.removeEventListener("keydown", handleEditorKeydownCapture, { capture: true });
      contentDOM.removeEventListener("compositionstart", onCompositionStart);
      contentDOM.removeEventListener("compositionend", onCompositionEnd);
      contentDOM.removeEventListener("input", onInputOrPointer);
      contentDOM.removeEventListener("keyup", onKeyup);
      contentDOM.removeEventListener("mouseup", onInputOrPointer);
      contentDOM.removeEventListener("blur", onBlur);
      scrollDOM.removeEventListener("scroll", onScrollOrResize);
      canvasScroll?.removeEventListener("scroll", onScrollOrResize);
      window.removeEventListener("resize", onScrollOrResize);
      if (activeEditorView === view) {
        activeEditorView = null;
      }
      clearWikiTimers();
      closeWikiSuggest();
    });
  },
  { flush: "post" },
);

watch(
  () => notesStore.activeNote?.id,
  () => {
    wikiDismissedTriggerFrom = null;
    closeWikiSuggest();
    versionDrawerVisible.value = false;
    shareDialogVisible.value = false;
    tagSuggestDialogVisible.value = false;
    tagSuggestSeq += 1;
    tagSuggestLoading.value = false;
    tagSuggestApplying.value = false;
    tagSuggestError.value = "";
    tagSuggestions.value = [];
    selectedTagNames.value = [];
    reocrSeq += 1;
    reocrLoading.value = false;
  },
);

const isSplitPreview = computed(() => !props.isMobile && editorPreview.value);

const showRecoveryBanner = computed(() => {
  const active = notesStore.activeNote;
  const recovery = notesStore.pendingRecoveryDraft;
  return Boolean(active && recovery && recovery.noteId === active.id);
});

const saveStatusText = computed(() => {
  if (notesStore.autoSaving) return "自动保存中...";
  if (notesStore.saving) return "正在保存...";
  if (notesStore.autoSaveError) return "草稿已暂存本地";
  if (notesStore.isDirty) return "有未保存修改";
  return "已保存";
});

const activeIndexMeta = computed(() => {
  const status = notesStore.activeNote?.index_status ?? "pending";
  return getIndexStatusMeta(status);
});

const reindexingIds = ref<Set<number>>(new Set());
const isReindexingActive = computed(() =>
  notesStore.activeNote ? reindexingIds.value.has(notesStore.activeNote.id) : false,
);
let reindexPollTimer: ReturnType<typeof setTimeout> | null = null;
let reindexPollNoteId: number | null = null;
let reindexPollToken = 0;
let isUnmounted = false;

function clearReindexPollTimer() {
  reindexPollToken += 1;
  reindexPollNoteId = null;
  if (reindexPollTimer !== null) {
    clearTimeout(reindexPollTimer);
    reindexPollTimer = null;
  }
}

function syncNoteIndexState(noteId: number, status: IndexStatus, indexError: string) {
  // 仅原地同步索引状态与错误信息，绝不触碰 draft 或 updated_at，避免干扰自动保存与乐观锁
  const listItem = notesStore.notes.find((item) => item.id === noteId);
  if (listItem) {
    listItem.index_status = status;
  }
  if (notesStore.activeNote && notesStore.activeNote.id === noteId) {
    notesStore.activeNote.index_status = status;
    notesStore.activeNote.index_error = indexError;
  }
}

function scheduleReindexPoll(noteId: number, attempt = 1) {
  if (isUnmounted || !props.showAiStatus || notesStore.activeNote?.id !== noteId) {
    return;
  }
  if (attempt > 10) {
    if (reindexPollNoteId === noteId || reindexPollNoteId === null) {
      clearReindexPollTimer();
    }
    return;
  }

  clearReindexPollTimer();

  const token = reindexPollToken;
  reindexPollNoteId = noteId;
  reindexPollTimer = setTimeout(async () => {
    reindexPollTimer = null;
    if (
      isUnmounted ||
      token !== reindexPollToken ||
      !props.showAiStatus ||
      notesStore.activeNote?.id !== noteId
    ) {
      return;
    }
    try {
      const detail = await fetchNoteDetailApi(noteId);
      if (
        isUnmounted ||
        token !== reindexPollToken ||
        !props.showAiStatus ||
        notesStore.activeNote?.id !== noteId
      ) {
        return;
      }
      syncNoteIndexState(noteId, detail.index_status, detail.index_error);
      if (detail.index_status === "pending" || detail.index_status === "processing") {
        scheduleReindexPoll(noteId, attempt + 1);
      } else {
        reindexPollNoteId = null;
      }
    } catch {
      // 轮询期间静默退出，不弹出额外错误窗打扰编辑
      if (token === reindexPollToken) {
        reindexPollNoteId = null;
      }
    }
  }, 1500);
}

async function handleReindexActiveNote() {
  const targetNote = notesStore.activeNote;
  if (!targetNote || !props.showAiStatus || isUnmounted) return;
  const targetNoteId = targetNote.id;
  if (reindexingIds.value.has(targetNoteId)) return;

  clearReindexPollTimer();
  reindexingIds.value = new Set([...reindexingIds.value, targetNoteId]);
  try {
    const res = await reindexNote(targetNoteId);
    syncNoteIndexState(targetNoteId, res.index_status, res.index_error);
    if (isUnmounted || !props.showAiStatus || notesStore.activeNote?.id !== targetNoteId) {
      return;
    }

    if (res.index_status === "completed") {
      ElMessage.success("索引重建完成");
    } else if (res.index_status === "failed") {
      ElMessage.error(res.index_error || "索引处理失败");
    } else {
      ElMessage.info("已提交重新索引，后台处理中");
      scheduleReindexPoll(targetNoteId, 1);
    }
  } catch (err: unknown) {
    if (isUnmounted || notesStore.activeNote?.id !== targetNoteId) {
      return;
    }
    if (axios.isAxiosError(err) && err.response?.status === 404) {
      ElMessage.warning("该笔记不存在或已被删除");
      void notesStore.loadNotes();
    } else if (
      axios.isAxiosError(err) &&
      err.response?.status === 503 &&
      (err.response.data as { code?: unknown } | undefined)?.code === "ai_not_configured"
    ) {
      void appStore.loadAiStatus();
      ElMessage.warning("当前未配置 AI 服务，请先在「个人中心」或「AI 问答」配置 API 密钥后重试");
    } else {
      ElMessage.error(extractApiError(err, "重新索引失败"));
    }
  } finally {
    const next = new Set(reindexingIds.value);
    next.delete(targetNoteId);
    reindexingIds.value = next;
  }
}

watch(
  [
    () => props.showAiStatus,
    () => notesStore.activeNote?.id ?? null,
    () => notesStore.activeNote?.index_status ?? null,
    () => notesStore.activeNote?.updated_at ?? null,
  ],
  ([showAi, noteId, status, updatedAt], prev) => {
    if (isUnmounted) return;
    if (!showAi || noteId === null || (status !== "pending" && status !== "processing")) {
      clearReindexPollTimer();
      return;
    }

    const prevNoteId = prev?.[1] ?? null;
    const prevUpdatedAt = prev?.[3] ?? null;
    const noteOrSaveChanged = prevNoteId !== noteId || prevUpdatedAt !== updatedAt;

    if (noteOrSaveChanged || reindexPollNoteId !== noteId) {
      scheduleReindexPoll(noteId, 1);
    }
  },
  { immediate: true },
);

const activeNoteTitle = computed(() => {
  if (!notesStore.activeNote) return "";
  return notesStore.draft.title.trim() || "无标题笔记";
});

const sidebarToggleTitle = computed(() => {
  if (props.isMobile) return "打开导航";
  return props.sidebarCollapsed ? "展开导航栏" : "收起导航栏";
});

const listToggleTitle = computed(() =>
  props.listCollapsed ? "展开笔记目录" : "收起笔记目录",
);

watch(
  () => notesStore.saving,
  (isSaving, wasSaving) => {
    if (isSaving && !wasSaving) {
      savingStartNoteId = notesStore.activeNote?.id ?? null;
      savingStartUpdatedAt = notesStore.activeNote?.updated_at ?? null;
    } else if (!isSaving && wasSaving) {
      const current = notesStore.activeNote;
      if (
        current &&
        current.id === savingStartNoteId &&
        current.updated_at === savingStartUpdatedAt &&
        !notesStore.autoSaveError &&
        !notesStore.conflictDialogVisible &&
        !notesStore.isDirty
      ) {
        backlinksRefreshKey.value += 1;
      }
      savingStartNoteId = null;
      savingStartUpdatedAt = null;
    }
  },
);

async function handleManualSave() {
  if (notesStore.conflictDialogVisible || !notesStore.activeNote) return;
  if (!notesStore.isDirty && !notesStore.saving) return;
  const targetId = notesStore.activeNote.id;
  const prevUpdatedAt = notesStore.activeNote.updated_at;
  const saved = await notesStore.saveActiveNote();
  if (
    saved &&
    notesStore.activeNote?.id === targetId &&
    notesStore.activeNote.updated_at === prevUpdatedAt
  ) {
    backlinksRefreshKey.value += 1;
  }
}

function insertMarkdownIntoEditor(markdown: string) {
  if (!markdown) return;
  if (mdEditorRef.value) {
    mdEditorRef.value.insert((selectedText) => {
      const prefix = selectedText ? `${selectedText}\n` : "";
      return {
        targetValue: `${prefix}${markdown}`,
        select: false,
      };
    });
    return;
  }
  const sep = notesStore.draft.content && !notesStore.draft.content.endsWith("\n") ? "\n" : "";
  notesStore.draft.content += `${sep}${markdown}`;
}

async function uploadImageFiles(
  files: File[],
  targetNoteId: number | null,
): Promise<AttachmentItem[]> {
  if (files.length === 0) return [];
  const uploaded: AttachmentItem[] = [];

  activeUploadCount.value += 1;
  try {
    for (const file of files) {
      const sizeErr = validateAttachmentSize(file);
      if (sizeErr) {
        ElMessage.error(sizeErr);
        continue;
      }

      try {
        const item = await uploadAttachmentApi(file, targetNoteId);
        uploaded.push(item);
      } catch (err: unknown) {
        ElMessage.error(extractApiError(err, `图片「${file.name || "image"}」上传失败`));
      }
    }

    if (uploaded.length > 0) {
      attachmentRefreshKey.value += 1;
    }
  } finally {
    activeUploadCount.value = Math.max(0, activeUploadCount.value - 1);
  }

  return uploaded;
}

function isUploadTargetStillActive(sourceNoteId: number | null): boolean {
  return !notesStore.detailLoading && (notesStore.activeNote?.id ?? null) === sourceNoteId;
}

async function handleEditorUploadImg(files: File[], callback: UploadImgCallBack) {
  const sourceNoteId = notesStore.activeNote?.id ?? null;
  const uploaded = await uploadImageFiles(files, sourceNoteId);
  if (uploaded.length === 0) return;

  // 若请求飞行期间已切换笔记或正在加载其他笔记，绝不调用 callback 往当前编辑器插入原笔记图片
  if (!isUploadTargetStillActive(sourceNoteId)) {
    ElMessage.info("图片已上传至原笔记附件列表");
    return;
  }

  callback(
    uploaded.map((item) => ({
      url: item.url,
      alt: item.original_name,
      title: item.original_name,
    })),
  );
}

async function handleDroppedFiles(e: DragEvent) {
  const rawFiles = e.dataTransfer?.files ? Array.from(e.dataTransfer.files) : [];
  if (rawFiles.length === 0) return;

  e.preventDefault();
  e.stopPropagation();

  const imageFiles = rawFiles.filter(isImageFile);
  if (imageFiles.length === 0) {
    ElMessage.warning("编辑器内请拖拽图片文件，其他格式请在右上角「附件」中上传");
    return;
  }

  if (imageFiles.length < rawFiles.length) {
    ElMessage.warning("已跳过非图片文件，文档请通过「附件」抽屉上传");
  }

  const sourceNoteId = notesStore.activeNote?.id ?? null;
  const uploaded = await uploadImageFiles(imageFiles, sourceNoteId);
  if (uploaded.length === 0) return;

  if (!isUploadTargetStillActive(sourceNoteId)) {
    ElMessage.info("图片已上传至原笔记附件列表");
    return;
  }

  const markdown = uploaded.map((item) => buildAttachmentMarkdown(item)).join("\n");
  insertMarkdownIntoEditor(markdown);
}

function handleEditorDrop(e: DragEvent) {
  void handleDroppedFiles(e);
}

function triggerToolbarImageSelect() {
  if (uploadingEditorImage.value) return;
  toolbarImageInputRef.value?.click();
}

async function handleToolbarImageChange(e: Event) {
  const input = e.target as HTMLInputElement;
  const files = input.files ? Array.from(input.files) : [];
  input.value = "";
  if (files.length === 0) return;

  const sourceNoteId = notesStore.activeNote?.id ?? null;
  const uploaded = await uploadImageFiles(files, sourceNoteId);
  if (uploaded.length === 0) return;

  if (!isUploadTargetStillActive(sourceNoteId)) {
    ElMessage.info("图片已上传至原笔记附件列表");
    return;
  }

  const markdown = uploaded.map((item) => buildAttachmentMarkdown(item)).join("\n");
  insertMarkdownIntoEditor(markdown);
}

function handleKeydown(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") {
    // 若 CodeMirror 已拦截 Ctrl/Cmd+S 并触发 @on-save，则跳过 window 兜底避免重复提交
    if (e.defaultPrevented) return;
    e.preventDefault();
    void handleManualSave();
  }
}

onMounted(() => {
  window.addEventListener("keydown", handleKeydown);
});

onUnmounted(() => {
  isUnmounted = true;
  titleResizeObserver?.disconnect();
  titleResizeObserver = null;
  clearWikiTimers();
  clearReindexPollTimer();
  closeWikiSuggest();
  window.removeEventListener("keydown", handleKeydown);
});

async function handleSelectRelatedNote(id: number) {
  await notesStore.selectNote(id);
}

async function openOrCreateWikiTitle(rawTitle: string) {
  const title = rawTitle.trim();
  if (!title || openingWikiTitle) return;

  if (
    notesStore.activeNote &&
    notesStore.draft.title.trim().toLowerCase() === title.toLowerCase()
  ) {
    ElMessage.info("当前正在编辑该笔记");
    return;
  }

  openingWikiTitle = true;
  try {
    try {
      const candidates = await fetchNoteTitlesApi(title);
      const currentId = notesStore.activeNote?.id;
      const matched = candidates.find(
        (item) =>
          item.id !== currentId && item.title.trim().toLowerCase() === title.toLowerCase(),
      );

      if (matched) {
        await notesStore.selectNote(matched.id);
        return;
      }
    } catch (err: unknown) {
      ElMessage.error(extractApiError(err, "查询关联笔记失败"));
      return;
    }

    try {
      await ElMessageBox.confirm(
        `笔记「${title}」尚未创建，是否立即新建并打开？`,
        "创建关联笔记",
        {
          type: "info",
          confirmButtonText: "新建并打开",
          cancelButtonText: "取消",
        },
      );
    } catch {
      return;
    }

    const created = await notesStore.createNote({ title });
    if (created) {
      backlinksRefreshKey.value += 1;
    }
  } finally {
    openingWikiTitle = false;
  }
}

function handlePreviewAreaClick(e: MouseEvent) {
  const target = (e.target as HTMLElement | null)?.closest<HTMLButtonElement>(
    "button.pkm-wiki-link",
  );
  if (!target || !target.closest(".md-editor-preview")) return;
  const title = target.dataset.wikiTitle?.trim();
  if (!title) return;
  e.preventDefault();
  e.stopPropagation();
  void openOrCreateWikiTitle(title);
}

async function handleSoftDelete() {
  const note = notesStore.activeNote;
  if (!note) return;

  try {
    await ElMessageBox.confirm(
      `确定将笔记「${note.title || "无标题笔记"}」移入回收站吗？`,
      "移入回收站",
      {
        type: "warning",
        confirmButtonText: "移入回收站",
        cancelButtonText: "取消",
      },
    );
  } catch {
    return;
  }

  await notesStore.softDeleteNote(note.id);
}

async function ensureSyncedBeforeAction(): Promise<boolean> {
  if (!notesStore.activeNote) return false;
  if (!notesStore.isDirty) return true;
  return await notesStore.confirmDiscardOrSave();
}

async function handleOpenShareDialog() {
  const ok = await ensureSyncedBeforeAction();
  if (!ok || !notesStore.activeNote) return;
  shareDialogVisible.value = true;
}

async function handleExportMarkdown() {
  if (exportingMd.value) return;
  const ok = await ensureSyncedBeforeAction();
  const note = notesStore.activeNote;
  if (!ok || !note) return;

  exportingMd.value = true;
  try {
    const filename = await exportNoteMarkdownApi(note.id, note.title);
    ElMessage.success(`已导出 ${filename}`);
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "导出 Markdown 失败"));
  } finally {
    exportingMd.value = false;
  }
}

async function handlePrintNote() {
  const ok = await ensureSyncedBeforeAction();
  const note = notesStore.activeNote;
  if (!ok || !note) return;
  await router.push({ name: "note-print", params: { id: note.id } });
}

function handleMoreCommand(command: string) {
  if (command === "export-md") {
    void handleExportMarkdown();
  } else if (command === "print") {
    void handlePrintNote();
  } else if (command === "trash") {
    void handleSoftDelete();
  }
}

function handleConflictVisibleChange(visible: boolean) {
  if (!visible) {
    notesStore.dismissConflict();
  }
}

async function handleVersionRestored(restored: NoteDetail) {
  closeWikiSuggest();
  await notesStore.applyRestoredVersion(restored);
  backlinksRefreshKey.value += 1;
  relatedRefreshKey.value += 1;
  await nextTick();
  adjustTitleHeight();
}

// ==================== M8：AI 建议标签 / 对照原图 / 高精度重识 / 关联推荐 ====================
const OCR_UPGRADE_REASON_LABELS: Record<string, string> = {
  manual_reocr: "已完成 AI 高精度重识",
  prefer_vision: "创建时指定优先高精度识图",
  manual_prefer_vision: "创建时指定优先高精度识图",
  low_confidence: "原识别置信度较低，已自动升级 Vision LLM",
  short_text: "原识别有效文本较少，已自动升级 Vision LLM",
  formula_detected: "检测到公式或复杂排版特征，已自动升级 Vision LLM",
  formula_or_handwriting: "检测到公式或手写特征，已自动升级 Vision LLM",
  rapidocr_unavailable: "本地 RapidOCR 不可用，已自动使用 Vision LLM",
};

const tagSuggestDialogVisible = ref(false);
const tagSuggestLoading = ref(false);
const tagSuggestApplying = ref(false);
const tagSuggestError = ref("");
const tagSuggestions = ref<TagSuggestionItem[]>([]);
const selectedTagNames = ref<string[]>([]);
let tagSuggestSeq = 0;

const ocrInfo = ref<NoteOcrInfoResponse | null>(null);
const ocrCardCollapsed = ref(true);
const reocrLoading = ref(false);
const relatedRefreshKey = ref(0);
let ocrInfoSeq = 0;
let reocrSeq = 0;

const isAllTagsSelected = computed(
  () =>
    tagSuggestions.value.length > 0 &&
    selectedTagNames.value.length === tagSuggestions.value.length,
);

const isTagIndeterminate = computed(
  () =>
    selectedTagNames.value.length > 0 &&
    selectedTagNames.value.length < tagSuggestions.value.length,
);

function toggleSelectAllTags(checked: boolean | string | number) {
  if (checked) {
    selectedTagNames.value = tagSuggestions.value.map((item) => item.name);
  } else {
    selectedTagNames.value = [];
  }
}

function isSuggestionAlreadyBound(item: TagSuggestionItem): boolean {
  return item.tag_id !== null && notesStore.draft.tags.includes(item.tag_id);
}

function waitForOngoingSave(
  targetNoteId: number,
  seq: number,
  timeoutMs = 3000,
): Promise<boolean> {
  if (!notesStore.saving) return Promise.resolve(true);
  return new Promise((resolve) => {
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopWatch: (() => void) | null = null;

    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      stopWatch?.();
      stopWatch = null;
      resolve(ok);
    };

    timer = setTimeout(() => {
      finish(!notesStore.saving);
    }, timeoutMs);

    stopWatch = watch(
      [() => notesStore.saving, () => notesStore.activeNote?.id],
      ([saving, activeId]) => {
        if (isUnmounted || seq !== tagSuggestSeq || activeId !== targetNoteId) {
          finish(false);
          return;
        }
        if (!saving) {
          finish(true);
        }
      },
      { immediate: true },
    );
  });
}

async function fetchTagSuggestions() {
  const active = notesStore.activeNote;
  if (!active || !props.showAiStatus) return;
  const targetNoteId = active.id;
  const seq = ++tagSuggestSeq;

  tagSuggestLoading.value = true;
  tagSuggestError.value = "";
  tagSuggestions.value = [];
  selectedTagNames.value = [];

  try {
    if (notesStore.conflictDialogVisible) {
      tagSuggestError.value = "当前笔记存在版本冲突，请先处理冲突后再获取标签建议";
      return;
    }

    if (notesStore.saving) {
      const saveFinished = await waitForOngoingSave(targetNoteId, seq);
      if (
        isUnmounted ||
        seq !== tagSuggestSeq ||
        notesStore.activeNote?.id !== targetNoteId
      ) {
        return;
      }
      if (!saveFinished || notesStore.saving) {
        tagSuggestError.value =
          "当前笔记尚有未同步改动或正在保存，请先保存成功后再获取标签建议";
        return;
      }
      if (notesStore.conflictDialogVisible) {
        tagSuggestError.value = "当前笔记存在版本冲突，请先处理冲突后再获取标签建议";
        return;
      }
    }

    if (notesStore.isDirty) {
      const saved = await notesStore.saveActiveNote(undefined, { silent: true });
      if (
        isUnmounted ||
        seq !== tagSuggestSeq ||
        notesStore.activeNote?.id !== targetNoteId
      ) {
        return;
      }
      if (!saved || notesStore.isDirty || notesStore.conflictDialogVisible) {
        tagSuggestError.value =
          "当前笔记尚有未同步改动或正在保存，请先保存成功后再获取标签建议";
        return;
      }
    }

    const res = await suggestNoteTags(targetNoteId, { apply: false });
    if (
      isUnmounted ||
      seq !== tagSuggestSeq ||
      notesStore.activeNote?.id !== targetNoteId
    ) {
      return;
    }

    tagSuggestions.value = res.suggestions;
    selectedTagNames.value = res.suggestions.map((item) => item.name);
  } catch (err: unknown) {
    if (
      isUnmounted ||
      seq !== tagSuggestSeq ||
      notesStore.activeNote?.id !== targetNoteId
    ) {
      return;
    }
    if (err instanceof AiApiError && err.code === "ai_not_configured") {
      void appStore.loadAiStatus();
    }
    tagSuggestError.value =
      err instanceof AiApiError ? err.message : extractApiError(err, "获取 AI 标签建议失败");
  } finally {
    if (seq === tagSuggestSeq) {
      tagSuggestLoading.value = false;
    }
  }
}

watch(
  () => props.showAiStatus,
  (ok) => {
    if (!ok && tagSuggestDialogVisible.value && !tagSuggestApplying.value) {
      tagSuggestDialogVisible.value = false;
    }
  },
);

function openTagSuggestDialog() {
  if (!notesStore.activeNote || !props.showAiStatus || tagSuggestApplying.value) return;
  tagSuggestDialogVisible.value = true;
  void fetchTagSuggestions();
}

async function applyTagSuggestions(selectedNames?: string[]) {
  const active = notesStore.activeNote;
  if (!active || tagSuggestLoading.value || tagSuggestApplying.value) return;
  if (selectedNames && selectedNames.length === 0) return;

  const targetNoteId = active.id;
  const seq = ++tagSuggestSeq;
  tagSuggestApplying.value = true;
  tagSuggestError.value = "";

  try {
    await suggestNoteTags(
      targetNoteId,
      selectedNames ? { apply: true, selected_names: selectedNames } : { apply: true },
    );

    const [, latestDetail] = await Promise.all([
      taxonomyStore.loadTaxonomy(),
      fetchNoteDetailApi(targetNoteId),
    ]);

    if (
      isUnmounted ||
      seq !== tagSuggestSeq ||
      notesStore.activeNote?.id !== targetNoteId
    ) {
      return;
    }

    const prevServerTagSet = new Set(notesStore.activeNote.tags);
    const addedTagIds = latestDetail.tags.filter((id) => !prevServerTagSet.has(id));
    const mergedDraftTags = new Set(notesStore.draft.tags);
    for (const tid of addedTagIds) {
      mergedDraftTags.add(tid);
    }

    // 在同一同步周期合并更新 activeNote 与 draft.tags，绝不覆写未保存正文或标题
    notesStore.activeNote.tags = [...latestDetail.tags];
    notesStore.activeNote.tags_detail = [...latestDetail.tags_detail];
    notesStore.draft.tags = [...mergedDraftTags];

    const listItem = notesStore.notes.find((item) => item.id === targetNoteId);
    if (listItem) {
      listItem.tags = [...latestDetail.tags];
      listItem.tags_detail = [...latestDetail.tags_detail];
    }

    tagSuggestDialogVisible.value = false;
    ElMessage.success("已应用 AI 推荐标签");
  } catch (err: unknown) {
    if (
      isUnmounted ||
      seq !== tagSuggestSeq ||
      notesStore.activeNote?.id !== targetNoteId
    ) {
      return;
    }
    if (err instanceof AiApiError && err.code === "ai_not_configured") {
      void appStore.loadAiStatus();
    }
    tagSuggestError.value =
      err instanceof AiApiError ? err.message : extractApiError(err, "应用 AI 标签建议失败");
  } finally {
    if (seq === tagSuggestSeq) {
      tagSuggestApplying.value = false;
    }
  }
}

function getOcrReasonLabel(reason?: string): string {
  const key = reason?.trim() ?? "";
  if (!key) return "";
  return OCR_UPGRADE_REASON_LABELS[key] ?? key;
}

watch(
  () => notesStore.activeNote?.id ?? null,
  async (noteId) => {
    const seq = ++ocrInfoSeq;
    ocrInfo.value = null;
    ocrCardCollapsed.value = true;

    if (!noteId) return;
    try {
      const res = await getNoteOcrInfo(noteId);
      if (isUnmounted || seq !== ocrInfoSeq || notesStore.activeNote?.id !== noteId) {
        return;
      }
      ocrInfo.value = res;
    } catch {
      if (isUnmounted || seq !== ocrInfoSeq || notesStore.activeNote?.id !== noteId) {
        return;
      }
      ocrInfo.value = null;
    }
  },
  { immediate: true },
);

async function handleReocrWithVision() {
  if (!props.showAiStatus) {
    ElMessage.warning("当前未配置 AI 服务，请先在「个人中心」或「AI 问答」配置 API 密钥后重试");
    return;
  }
  const active = notesStore.activeNote;
  if (!active || reocrLoading.value || notesStore.saving) return;

  const targetNoteId = active.id;
  const confirmSeq = reocrSeq;
  const confirmDesc = notesStore.isDirty
    ? "将使用 Vision LLM 重新识别原图并更新当前正文。当前有未保存修改将被重识结果替换，系统会自动留存重识前的服务端版本快照，是否继续？"
    : "将使用 Vision LLM 重新识别原图并更新笔记正文，系统会自动将当前版本保存为历史快照，是否继续？";

  try {
    await ElMessageBox.confirm(confirmDesc, "AI 高精度重识原图", {
      type: "info",
      confirmButtonText: "开始重识",
      cancelButtonText: "取消",
    });
  } catch {
    return;
  }

  if (
    isUnmounted ||
    confirmSeq !== reocrSeq ||
    notesStore.activeNote?.id !== targetNoteId ||
    reocrLoading.value ||
    notesStore.saving
  ) {
    return;
  }

  const seq = ++reocrSeq;
  reocrLoading.value = true;
  try {
    const res = await reocrNoteWithVision(targetNoteId);
    if (isUnmounted || seq !== reocrSeq || notesStore.activeNote?.id !== targetNoteId) {
      if (!isUnmounted && notesStore.activeNote?.id !== targetNoteId) {
        void notesStore.loadNotes();
      }
      return;
    }

    await notesStore.applyRestoredVersion(res.note);
    if (isUnmounted || seq !== reocrSeq || notesStore.activeNote?.id !== targetNoteId) {
      return;
    }

    ocrInfoSeq += 1;
    ocrInfo.value = { has_source_image: true, ocr: res.ocr };
    backlinksRefreshKey.value += 1;
    relatedRefreshKey.value += 1;
    await nextTick();
    adjustTitleHeight();
    ElMessage.success("AI 高精度重识完成，原稿已自动存为历史版本");
  } catch (err: unknown) {
    if (isUnmounted || seq !== reocrSeq || notesStore.activeNote?.id !== targetNoteId) {
      return;
    }
    if (err instanceof AiApiError && err.code === "ai_not_configured") {
      void appStore.loadAiStatus();
    }
    ElMessage.error(
      err instanceof AiApiError ? err.message : extractApiError(err, "AI 高精度重识失败"),
    );
  } finally {
    if (!isUnmounted && seq === reocrSeq && notesStore.activeNote?.id === targetNoteId) {
      reocrLoading.value = false;
    }
  }
}

function stripFencedCodeBlocks(text: string): string {
  const lines = text.split("\n");
  const result: string[] = [];
  let inFence = false;
  let fenceChar = "";
  let fenceLen = 0;

  for (const line of lines) {
    if (!inFence) {
      const match = line.match(/^[ \t]*(`{3,}|~{3,})(.*)$/);
      if (match) {
        const seq = match[1];
        const info = match[2];
        if (!(seq[0] === "`" && info.includes("`"))) {
          inFence = true;
          fenceChar = seq[0];
          fenceLen = seq.length;
          result.push(" ".repeat(line.length));
          continue;
        }
      }
      result.push(line);
    } else {
      const trimmed = line.replace(/^[ \t]+|[ \t]+$/g, "");
      if (
        trimmed.length >= fenceLen &&
        trimmed.split("").every((ch) => ch === fenceChar)
      ) {
        inFence = false;
      }
      result.push(" ".repeat(line.length));
    }
  }
  return result.join("\n");
}

function stripInlineCodeSpans(text: string): string {
  const chunks = text.split(/(\n[ \t]*\n)/);
  const output: string[] = [];

  for (let idx = 0; idx < chunks.length; idx += 1) {
    const chunk = chunks[idx];
    if (idx % 2 === 1) {
      output.push(chunk);
      continue;
    }

    const n = chunk.length;
    let i = 0;
    let buf = "";

    while (i < n) {
      const ch = chunk[i];
      if (ch === "\\" && i + 1 < n) {
        const nxt = chunk[i + 1];
        if (nxt === "\\" || nxt === "`") {
          buf += "  ";
          i += 2;
          continue;
        }
        if (nxt === "[") {
          buf += "\n\n";
          i += 2;
          continue;
        }
      }

      if (ch === "`") {
        let tickLen = 1;
        while (i + tickLen < n && chunk[i + tickLen] === "`") {
          tickLen += 1;
        }

        let j = i + tickLen;
        let closeEnd = -1;
        while (j < n) {
          if (chunk[j] === "`") {
            let runLen = 1;
            while (j + runLen < n && chunk[j + runLen] === "`") {
              runLen += 1;
            }
            if (runLen === tickLen) {
              closeEnd = j + runLen;
              break;
            }
            j += runLen;
          } else {
            j += 1;
          }
        }

        if (closeEnd !== -1) {
          buf += "\n".repeat(closeEnd - i);
          i = closeEnd;
        } else {
          buf += chunk.slice(i, i + tickLen);
          i += tickLen;
        }
        continue;
      }

      buf += ch;
      i += 1;
    }

    output.push(buf);
  }

  return output.join("");
}

function hasWikiLinkInText(content: string, rawTitle: string): boolean {
  const target = rawTitle.trim().toLowerCase();
  if (!target || !content) return false;
  const normalized = content.replace(/\r\n/g, "\n").replace(/\r/g, "\n");
  const masked = stripInlineCodeSpans(stripFencedCodeBlocks(normalized));
  const regex = /\[\[((?:(?!\[\[|\]\]|\r|\n).)+)\]\]/g;
  let match: RegExpExecArray | null = regex.exec(masked);
  while (match !== null) {
    if (match[1].trim().toLowerCase() === target) {
      return true;
    }
    match = regex.exec(masked);
  }
  return false;
}

function waitForDraftWikiLink(
  targetTitle: string,
  targetNoteId: number,
  timeoutMs = 600,
): Promise<boolean> {
  if (isUnmounted || notesStore.activeNote?.id !== targetNoteId) {
    return Promise.resolve(false);
  }
  if (hasWikiLinkInText(notesStore.draft.content, targetTitle)) {
    return Promise.resolve(true);
  }

  return new Promise((resolve) => {
    let settled = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    let stopWatch: (() => void) | null = null;

    const finish = (ok: boolean) => {
      if (settled) return;
      settled = true;
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
      stopWatch?.();
      stopWatch = null;
      resolve(ok);
    };

    timer = setTimeout(() => {
      const matched =
        !isUnmounted &&
        notesStore.activeNote?.id === targetNoteId &&
        hasWikiLinkInText(notesStore.draft.content, targetTitle);
      finish(matched);
    }, timeoutMs);

    stopWatch = watch(
      [() => notesStore.draft.content, () => notesStore.activeNote?.id],
      ([content, activeId]) => {
        if (isUnmounted || activeId !== targetNoteId) {
          finish(false);
          return;
        }
        if (hasWikiLinkInText(content, targetTitle)) {
          finish(true);
        }
      },
      { flush: "sync" },
    );
  });
}

async function handleInsertRelatedWikiLink(item: RelatedNoteItem) {
  const targetTitle = item.title.trim();
  const active = notesStore.activeNote;
  if (!targetTitle || !active) return;

  if (hasWikiLinkInText(notesStore.draft.content, targetTitle)) {
    ElMessage.info(`正文中已包含 [[${targetTitle}]]`);
    return;
  }

  const targetNoteId = active.id;
  const wikiLinkText = `[[${targetTitle}]]`;
  insertMarkdownIntoEditor(wikiLinkText);

  const syncedToDraft = await waitForDraftWikiLink(targetTitle, targetNoteId);
  if (isUnmounted || notesStore.activeNote?.id !== targetNoteId) {
    return;
  }

  let saved = false;
  if (syncedToDraft && !notesStore.saving && !notesStore.conflictDialogVisible) {
    saved = await notesStore.saveActiveNote(undefined, { silent: true });
    if (isUnmounted || notesStore.activeNote?.id !== targetNoteId) {
      return;
    }
  }

  if (
    saved &&
    !notesStore.isDirty &&
    !notesStore.conflictDialogVisible &&
    notesStore.activeNote?.id === targetNoteId &&
    hasWikiLinkInText(notesStore.activeNote.content, targetTitle)
  ) {
    backlinksRefreshKey.value += 1;
    ElMessage.success(`已插入 [[${targetTitle}]] 并同步双链`);
  } else {
    ElMessage.info(`已插入 [[${targetTitle}]] 到正文，请稍后手动或自动保存以同步双链`);
  }
}
</script>

<template>
  <div class="editor-panel">
    <!-- 右侧极简轻量文档头栏 -->
    <header class="doc-topbar">
      <div class="topbar-left">
        <template v-if="isMobile">
          <button
            v-if="hasListPane"
            type="button"
            class="back-to-list-btn"
            title="返回目录"
            aria-label="返回目录"
            @click="emit('backToList')"
          >
            <el-icon><ArrowLeft /></el-icon>
            <span>返回目录</span>
          </button>

          <button
            type="button"
            class="sidebar-toggle-btn"
            title="打开导航"
            aria-label="打开导航"
            @click="emit('openMobileDrawer')"
          >
            <el-icon><Menu /></el-icon>
          </button>
        </template>

        <template v-else>
          <button
            type="button"
            class="sidebar-toggle-btn"
            :title="sidebarToggleTitle"
            :aria-label="sidebarToggleTitle"
            @click="emit('toggleSidebar')"
          >
            <el-icon>
              <Expand v-if="sidebarCollapsed" />
              <Fold v-else />
            </el-icon>
          </button>

          <button
            v-if="hasListPane"
            type="button"
            class="sidebar-toggle-btn list-pane-toggle-btn"
            :class="{ 'is-pane-visible': !listCollapsed }"
            :title="listToggleTitle"
            :aria-label="listToggleTitle"
            @click="emit('toggleListPane')"
          >
            <el-icon><Files /></el-icon>
          </button>
        </template>

        <nav class="doc-breadcrumb" aria-label="文档路径">
          <span class="crumb-scope" :title="breadcrumb">{{ breadcrumb }}</span>
          <template v-if="notesStore.activeNote">
            <span class="crumb-sep">/</span>
            <span class="crumb-title" :title="activeNoteTitle">{{ activeNoteTitle }}</span>
          </template>
        </nav>
      </div>

      <div v-if="notesStore.activeNote" class="topbar-right">
        <span
          class="save-state"
          :class="{
            'is-dirty': notesStore.isDirty,
            'is-saving': notesStore.saving,
            'is-error': Boolean(notesStore.autoSaveError),
          }"
          :title="notesStore.autoSaveError || saveStatusText"
        >
          <span class="save-dot" />
          <span>{{ saveStatusText }}</span>
        </span>

        <!-- 仅在当前用户有效 AI 已配置（appStore.aiConfigured === true）时展示 AI 索引处理状态 -->
        <template v-if="showAiStatus">
          <span
            v-if="notesStore.activeNote.index_status === 'failed'"
            class="ai-status-group"
          >
            <el-tooltip
              :content="notesStore.activeNote.index_error || '向量索引处理失败'"
              placement="bottom"
            >
              <el-tag size="small" effect="light" :type="activeIndexMeta.tagType">
                {{ activeIndexMeta.label }}
              </el-tag>
            </el-tooltip>
            <el-button
              size="small"
              type="danger"
              plain
              class="ai-reindex-btn"
              :icon="RefreshRight"
              :loading="isReindexingActive"
              :disabled="isReindexingActive"
              @click="handleReindexActiveNote"
            >
              重试
            </el-button>
          </span>
          <el-tag v-else size="small" effect="light" :type="activeIndexMeta.tagType">
            {{ activeIndexMeta.label }}
          </el-tag>
        </template>

        <button
          type="button"
          class="topbar-action-btn"
          title="管理附件"
          aria-label="管理附件"
          @click="attachmentDrawerVisible = true"
        >
          <el-icon><Paperclip /></el-icon>
          <span class="action-btn-label">附件</span>
        </button>

        <button
          type="button"
          class="topbar-action-btn"
          title="版本历史"
          aria-label="版本历史"
          @click="versionDrawerVisible = true"
        >
          <el-icon><Clock /></el-icon>
          <span class="action-btn-label">历史</span>
        </button>

        <button
          type="button"
          class="topbar-action-btn"
          title="公开分享"
          aria-label="公开分享"
          @click="handleOpenShareDialog"
        >
          <el-icon><Share /></el-icon>
          <span class="action-btn-label">分享</span>
        </button>

        <button
          type="button"
          class="topbar-icon-btn"
          :class="{
            'is-fav': notesStore.activeNote.is_favorite,
            'is-pending': notesStore.isFavoritePending(notesStore.activeNote.id),
          }"
          :disabled="notesStore.isFavoritePending(notesStore.activeNote.id)"
          :aria-busy="notesStore.isFavoritePending(notesStore.activeNote.id)"
          :title="
            notesStore.isFavoritePending(notesStore.activeNote.id)
              ? '正在同步收藏状态...'
              : notesStore.activeNote.is_favorite
                ? '取消收藏'
                : '收藏笔记'
          "
          :aria-label="notesStore.activeNote.is_favorite ? '取消收藏' : '收藏笔记'"
          @click="notesStore.toggleFavorite(notesStore.activeNote.id)"
        >
          <el-icon
            :class="{ 'is-loading': notesStore.isFavoritePending(notesStore.activeNote.id) }"
          >
            <Loading v-if="notesStore.isFavoritePending(notesStore.activeNote.id)" />
            <StarFilled v-else-if="notesStore.activeNote.is_favorite" />
            <Star v-else />
          </el-icon>
        </button>

        <el-button
          type="primary"
          size="small"
          class="doc-save-btn"
          :icon="Check"
          :loading="notesStore.saving"
          :disabled="!notesStore.canSave"
          @click="handleManualSave"
        >
          保存
        </el-button>

        <el-dropdown trigger="click" placement="bottom-end" @command="handleMoreCommand">
          <button
            type="button"
            class="topbar-icon-btn"
            title="更多操作"
            aria-label="更多操作"
          >
            <el-icon><MoreFilled /></el-icon>
          </button>

          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item
                command="export-md"
                :icon="Download"
                :disabled="exportingMd"
              >
                导出 Markdown
              </el-dropdown-item>
              <el-dropdown-item command="print" :icon="Printer">
                打印 / 另存为 PDF
              </el-dropdown-item>
              <el-dropdown-item
                divided
                command="trash"
                :icon="Delete"
                :disabled="notesStore.deleting"
              >
                <span class="trash-item-text">移入回收站</span>
              </el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </div>
    </header>

    <!-- 加载骨架态 -->
    <div v-if="notesStore.detailLoading" class="doc-canvas-scroll">
      <div class="doc-sheet doc-loading-sheet">
        <el-skeleton :rows="8" animated />
      </div>
    </div>

    <!-- 空状态画布 -->
    <div v-else-if="!notesStore.activeNote" class="doc-empty-wrap">
      <div class="doc-empty-card">
        <p class="empty-title">开始记录你的想法</p>
        <p class="empty-desc">从左侧边栏选择一篇笔记，或直接创建新文档</p>
        <el-button
          type="primary"
          :icon="Plus"
          :loading="notesStore.creating"
          @click="emit('createNote')"
        >
          新建笔记
        </el-button>
      </div>
    </div>

    <!-- 居中超大沉浸文档画布 -->
    <div v-else class="doc-canvas-scroll">
      <div class="doc-sheet" :class="{ 'is-split-preview': isSplitPreview }">
        <!-- 本地未同步草稿恢复横幅 -->
        <Transition name="draft-banner-fade">
          <div
            v-if="showRecoveryBanner"
            class="draft-recovery-banner"
            role="status"
            aria-live="polite"
          >
            <div class="recovery-info">
              <el-icon class="recovery-icon"><WarningFilled /></el-icon>
              <span>
                检测到本地有未同步草稿（缓存于
                {{ formatDateTime(notesStore.pendingRecoveryDraft?.savedAt) }}），是否恢复？
              </span>
            </div>
            <div class="recovery-actions">
              <el-button
                size="small"
                type="warning"
                plain
                @click="notesStore.applyRecoveryDraft()"
              >
                恢复草稿
              </el-button>
              <el-button size="small" text @click="notesStore.dismissRecoveryDraft()">
                忽略
              </el-button>
            </div>
          </div>
        </Transition>

        <!-- 无框大号标题输入（支持长标题自动折行） -->
        <textarea
          ref="titleRef"
          v-model="notesStore.draft.title"
          rows="1"
          maxlength="200"
          placeholder="无标题笔记"
          aria-label="笔记标题"
          class="doc-title-input"
          @input="handleTitleInput"
          @keydown.enter="handleTitleEnter"
        />

        <!-- 弱化边框的分类与标签属性行 -->
        <div class="doc-properties">
          <div class="prop-row">
            <span class="prop-label">
              <el-icon><Folder /></el-icon>
              <span>分类</span>
            </span>
            <div class="prop-control">
              <el-tree-select
                v-model="notesStore.draft.category"
                :data="taxonomyStore.categoryTree"
                node-key="id"
                :props="{ label: 'name', children: 'children' }"
                :check-strictly="true"
                :render-after-expand="false"
                clearable
                :value-on-clear="null"
                placeholder="未分类"
                class="subtle-select category-select"
              />
            </div>
          </div>

          <div class="prop-row">
            <span class="prop-label">
              <el-icon><PriceTag /></el-icon>
              <span>标签</span>
            </span>
            <div class="prop-control tags-prop-control">
              <el-select
                v-model="notesStore.draft.tags"
                multiple
                filterable
                collapse-tags
                collapse-tags-tooltip
                placeholder="添加标签"
                class="subtle-select tags-select"
              >
                <el-option
                  v-for="tag in taxonomyStore.tags"
                  :key="tag.id"
                  :label="tag.name"
                  :value="tag.id"
                >
                  <span class="tag-option">
                    <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
                    <span>{{ tag.name }}</span>
                  </span>
                </el-option>
              </el-select>

              <el-button
                v-if="showAiStatus"
                size="small"
                plain
                type="primary"
                class="ai-tag-suggest-btn"
                :icon="MagicStick"
                :disabled="!notesStore.activeNote || tagSuggestApplying"
                @click="openTagSuggestDialog"
              >
                AI 建议标签
              </el-button>
            </div>
          </div>
        </div>

        <!-- 极简 Markdown 正文编辑器（零外网 CDN） -->
        <div
          class="doc-body"
          @click="handlePreviewAreaClick"
          @dragover.prevent
          @drop="handleDroppedFiles"
        >
          <input
            ref="toolbarImageInputRef"
            type="file"
            multiple
            :accept="ALLOWED_IMAGE_ACCEPT"
            class="hidden-editor-input"
            @change="handleToolbarImageChange"
          />
          <MdEditor
            ref="mdEditorRef"
            v-model="notesStore.draft.content"
            :class="wikiSuggestVisible ? 'doc-md-editor is-wiki-suggest-open' : 'doc-md-editor'"
            theme="light"
            preview-theme="github"
            :code-style-reverse="false"
            :preview="editorPreview"
            :scroll-auto="false"
            :no-prettier="true"
            :no-mermaid="true"
            :no-echarts="true"
            :no-upload-img="true"
            :sanitize="sanitizeWikiLinks"
            :toolbars="editorToolbars"
            :footers="[]"
            placeholder="输入正文内容（支持 Markdown、[[双链]]、$公式$、粘贴截图与拖拽图片）..."
            @on-save="handleManualSave"
            @on-upload-img="handleEditorUploadImg"
            @on-drop="handleEditorDrop"
          >
            <template #defToolbars>
              <NormalToolbar title="上传图片" @on-click="triggerToolbarImageSelect">
                <span class="md-custom-toolbar-icon" aria-label="上传图片">
                  <el-icon><Picture /></el-icon>
                </span>
              </NormalToolbar>
            </template>
          </MdEditor>
        </div>

        <div class="doc-bottom-panels">
          <!-- 折叠「对照原图」与「AI 高精度重识」卡片（仅含原图笔记展示） -->
          <section
            v-if="ocrInfo?.has_source_image && ocrInfo.ocr?.image_url"
            class="ocr-compare-panel"
            aria-label="对照原图"
          >
            <div class="ocr-card-header">
              <button
                type="button"
                class="ocr-toggle-btn"
                :aria-expanded="!ocrCardCollapsed"
                @click="ocrCardCollapsed = !ocrCardCollapsed"
              >
                <el-icon class="ocr-toggle-icon">
                  <ArrowRight v-if="ocrCardCollapsed" />
                  <ArrowDown v-else />
                </el-icon>
                <el-icon class="ocr-brand-icon"><Picture /></el-icon>
                <span class="ocr-panel-title">对照原图</span>
                <el-tag
                  size="small"
                  effect="light"
                  :type="ocrInfo.ocr.engine === 'vision_llm' ? 'primary' : 'success'"
                >
                  {{ ocrInfo.ocr.engine === "vision_llm" ? "AI Vision" : "RapidOCR" }}
                </el-tag>
                <span v-if="ocrInfo.ocr.confidence > 0" class="ocr-conf-badge">
                  置信度 {{ Math.round(ocrInfo.ocr.confidence * 100) }}%
                </span>
              </button>

              <el-tooltip
                :disabled="showAiStatus"
                content="未配置 AI 服务，请在「个人中心」或「AI 问答」配置 API 密钥后使用"
                placement="top"
              >
                <el-button
                  size="small"
                  type="primary"
                  plain
                  class="ocr-reocr-btn"
                  :class="{ 'is-ai-unconfigured': !showAiStatus }"
                  :icon="MagicStick"
                  :loading="reocrLoading"
                  :disabled="reocrLoading || notesStore.saving"
                  @click.stop="handleReocrWithVision"
                >
                  AI 高精度重识
                </el-button>
              </el-tooltip>
            </div>

            <div v-if="!ocrCardCollapsed" class="ocr-card-content">
              <div class="ocr-thumb-wrap">
                <el-image
                  :src="ocrInfo.ocr.image_url"
                  :preview-src-list="[ocrInfo.ocr.image_url]"
                  preview-teleported
                  fit="contain"
                  class="ocr-source-thumb"
                />
              </div>
              <div class="ocr-meta-info">
                <span v-if="getOcrReasonLabel(ocrInfo.ocr.upgrade_reason)" class="ocr-reason-text">
                  {{ getOcrReasonLabel(ocrInfo.ocr.upgrade_reason) }}
                </span>
                <span class="ocr-zoom-tip">点击缩略图可放大预览原图，重识前将自动保留历史版本</span>
              </div>
            </div>
          </section>

          <BacklinksPanel
            :note-id="notesStore.activeNote.id"
            :updated-at="notesStore.activeNote.updated_at"
            :refresh-key="backlinksRefreshKey"
            @select-note="handleSelectRelatedNote"
            @create-by-title="openOrCreateWikiTitle"
          />

          <RelatedNotesPanel
            :note-id="notesStore.activeNote.id"
            :refresh-key="relatedRefreshKey"
            :draft-content="notesStore.draft.content"
            @select-note="handleSelectRelatedNote"
            @insert-wiki-link="handleInsertRelatedWikiLink"
          />
        </div>

        <div class="doc-footer-meta">
          <span>{{ notesStore.wordCount }} 字符</span>
          <span>
            更新于 {{ formatDateTime(notesStore.activeNote.updated_at) }} · 自动保存已开启 ·
            Ctrl/Cmd+S 立即保存
          </span>
        </div>
      </div>
    </div>

    <AttachmentDrawer
      v-model:visible="attachmentDrawerVisible"
      :active-note-id="notesStore.activeNote?.id ?? null"
      :is-mobile="isMobile"
      :refresh-key="attachmentRefreshKey"
      @insert-markdown="insertMarkdownIntoEditor"
    />

    <VersionHistoryDrawer
      v-model:visible="versionDrawerVisible"
      :note-id="notesStore.activeNote?.id ?? null"
      :note-title="activeNoteTitle"
      :note-updated-at="notesStore.activeNote?.updated_at ?? null"
      :is-dirty="notesStore.isDirty"
      :is-mobile="isMobile"
      @restored="handleVersionRestored"
    />

    <ShareNoteDialog
      v-model:visible="shareDialogVisible"
      :note-id="notesStore.activeNote?.id ?? null"
      :note-title="activeNoteTitle"
    />

    <!-- AI 建议标签预览与勾选弹窗 -->
    <el-dialog
      v-model="tagSuggestDialogVisible"
      title="AI 建议标签"
      width="min(500px, 94vw)"
      append-to-body
      :close-on-click-modal="!tagSuggestApplying"
      :close-on-press-escape="!tagSuggestApplying"
      :show-close="!tagSuggestApplying"
    >
      <div class="tag-suggest-body">
        <p class="tag-suggest-hint">
          优先从你的已有标签库中匹配，不足时补充至多 2 个新标签。勾选后可一键绑定到当前笔记。
        </p>

        <el-alert
          v-if="tagSuggestError"
          :title="tagSuggestError"
          type="error"
          show-icon
          :closable="false"
        />

        <div v-if="tagSuggestLoading" class="tag-suggest-loading">
          <el-skeleton :rows="4" animated />
        </div>

        <div v-else-if="tagSuggestions.length === 0 && !tagSuggestError" class="tag-suggest-empty">
          暂无可推荐标签，可补充更多正文内容后重试。
        </div>

        <template v-else-if="tagSuggestions.length > 0">
          <div class="tag-suggest-toolbar">
            <el-checkbox
              :model-value="isAllTagsSelected"
              :indeterminate="isTagIndeterminate"
              :disabled="tagSuggestApplying"
              @change="toggleSelectAllTags"
            >
              全选 ({{ selectedTagNames.length }}/{{ tagSuggestions.length }})
            </el-checkbox>

            <el-button
              link
              type="primary"
              size="small"
              :icon="RefreshRight"
              :disabled="tagSuggestLoading || tagSuggestApplying"
              @click="fetchTagSuggestions"
            >
              重新生成
            </el-button>
          </div>

          <el-checkbox-group
            v-model="selectedTagNames"
            :disabled="tagSuggestApplying"
            class="tag-suggest-list"
          >
            <div
              v-for="item in tagSuggestions"
              :key="item.name"
              class="tag-suggest-item"
            >
              <el-checkbox :value="item.name" class="tag-suggest-checkbox">
                <span class="tag-suggest-label">
                  <span
                    class="suggest-tag-dot"
                    :style="{ backgroundColor: item.color || 'var(--pkm-accent, #1E5A6E)' }"
                  />
                  <span class="suggest-tag-name">{{ item.name }}</span>
                </span>
              </el-checkbox>

              <div class="tag-suggest-badges">
                <span v-if="isSuggestionAlreadyBound(item)" class="tag-bound-badge">
                  已添加
                </span>
                <span
                  class="tag-source-badge"
                  :class="item.is_existing ? 'is-existing' : 'is-new'"
                >
                  {{ item.is_existing ? "已有标签" : "新建标签" }}
                </span>
              </div>
            </div>
          </el-checkbox-group>
        </template>
      </div>

      <template #footer>
        <div class="tag-suggest-footer">
          <el-button :disabled="tagSuggestApplying" @click="tagSuggestDialogVisible = false">
            取消
          </el-button>
          <el-button
            type="primary"
            plain
            :loading="tagSuggestApplying"
            :disabled="tagSuggestLoading || tagSuggestApplying || selectedTagNames.length === 0"
            @click="applyTagSuggestions(selectedTagNames)"
          >
            应用选中 ({{ selectedTagNames.length }})
          </el-button>
          <el-button
            type="primary"
            :loading="tagSuggestApplying"
            :disabled="tagSuggestLoading || tagSuggestApplying || tagSuggestions.length === 0"
            @click="applyTagSuggestions()"
          >
            全部应用
          </el-button>
        </div>
      </template>
    </el-dialog>

    <WikiLinkSuggestPopover
      :visible="wikiSuggestVisible"
      :top="wikiSuggestPosition.top"
      :left="wikiSuggestPosition.left"
      :width="wikiSuggestPosition.width"
      :query="wikiSuggestQuery"
      :loading="wikiSuggestLoading"
      :items="wikiSuggestItems"
      :active-index="wikiSuggestActiveIndex"
      @select="insertWikiSuggestion"
      @hover="wikiSuggestActiveIndex = $event"
    />

    <!-- 409 乐观锁并发冲突弹窗 -->
    <el-dialog
      :model-value="notesStore.conflictDialogVisible"
      title="版本冲突：笔记已被其他端修改"
      width="min(780px, 94vw)"
      :close-on-click-modal="false"
      @update:model-value="handleConflictVisibleChange"
    >
      <el-alert
        type="warning"
        show-icon
        :closable="false"
        :title="
          notesStore.conflictData?.detail ||
          '检测到并发修改冲突，请比对本地草稿与云端最新版本后选择处理方式。'
        "
        class="conflict-alert"
      />

      <div v-if="notesStore.conflictData" class="conflict-diff-grid">
        <div class="conflict-col">
          <div class="conflict-col-header">
            <strong>本地草稿</strong>
            <span>基准：{{ formatDateTime(notesStore.activeNote?.updated_at) }}</span>
          </div>
          <div class="conflict-title">
            标题：{{ notesStore.draft.title || "无标题笔记" }}
          </div>
          <textarea
            readonly
            class="conflict-textarea"
            :value="notesStore.draft.content"
          />
        </div>

        <div class="conflict-col">
          <div class="conflict-col-header">
            <strong>云端最新（server_note）</strong>
            <span>更新于：{{ formatDateTime(notesStore.conflictData.server_updated_at) }}</span>
          </div>
          <div class="conflict-title">
            标题：{{ notesStore.conflictData.server_note.title || "无标题笔记" }}
          </div>
          <textarea
            readonly
            class="conflict-textarea"
            :value="notesStore.conflictData.server_note.content"
          />
        </div>
      </div>

      <template #footer>
        <div class="conflict-footer">
          <el-button @click="notesStore.dismissConflict()">
            暂不处理（继续编辑本地）
          </el-button>
          <el-button
            type="primary"
            plain
            @click="notesStore.resolveConflictUseServer()"
          >
            加载云端最新（放弃本地修改）
          </el-button>
          <el-button
            type="danger"
            :loading="notesStore.saving"
            @click="notesStore.resolveConflictOverwrite()"
          >
            以本地覆盖云端
          </el-button>
        </div>
      </template>
    </el-dialog>
  </div>
</template>

<style scoped>
.editor-panel {
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: var(--pkm-bg-paper, #FDFDFC);
  color: var(--pkm-ink-primary, #18222F);
}

/* 极简轻量文档头栏 */
.doc-topbar {
  flex-shrink: 0;
  height: 46px;
  padding: 0 18px 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background-color: var(--pkm-bg-paper, #FDFDFC);
  border-bottom: 1px solid var(--pkm-border);
}

.topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
  overflow: hidden;
}

.back-to-list-btn {
  height: 28px;
  padding: 0 9px;
  border: 1px solid var(--pkm-accent-border);
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  border-radius: var(--pkm-radius-md);
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  flex-shrink: 0;
}

.back-to-list-btn:hover {
  background-color: var(--pkm-accent);
  color: var(--pkm-bg-elevated);
}

.sidebar-toggle-btn,
.topbar-icon-btn {
  width: 28px;
  height: 28px;
  border: none;
  background: transparent;
  border-radius: var(--pkm-radius-md);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--pkm-ink-secondary);
  cursor: pointer;
  flex-shrink: 0;
  padding: 0;
}

.sidebar-toggle-btn:hover:not(:disabled),
.topbar-icon-btn:hover:not(:disabled) {
  background-color: var(--pkm-hover-bg);
  color: var(--pkm-ink-primary);
}

.list-pane-toggle-btn {
  flex-shrink: 0;
}

.list-pane-toggle-btn.is-pane-visible {
  color: var(--pkm-accent);
}

.topbar-icon-btn.is-fav {
  color: var(--pkm-amber, #B4691E);
}

.topbar-icon-btn:disabled {
  opacity: 0.55;
  cursor: wait;
}

.topbar-action-btn {
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  border-radius: var(--pkm-radius-md);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 500;
  color: var(--pkm-ink-regular);
  cursor: pointer;
  flex-shrink: 0;
}

.topbar-action-btn:hover {
  background-color: var(--pkm-hover-bg);
  border-color: var(--pkm-border-strong);
  color: var(--pkm-ink-primary);
}

.doc-breadcrumb {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  font-size: 13px;
  color: var(--pkm-ink-secondary);
}

.crumb-scope {
  flex-shrink: 0;
  max-width: 150px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.crumb-sep {
  color: var(--pkm-ink-disabled);
  flex-shrink: 0;
}

.crumb-title {
  color: var(--pkm-ink-primary);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.topbar-right :deep(.el-button + .el-button) {
  margin-left: 0;
}

.ai-status-group {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.ai-reindex-btn {
  height: 24px;
  padding: 0 8px;
  border-radius: var(--pkm-radius-md);
  font-size: 12px;
}

.save-state {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  color: var(--pkm-ink-muted);
}

.save-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  background-color: var(--pkm-ink-disabled);
}

.save-state.is-dirty {
  color: var(--pkm-amber);
  font-weight: 500;
}

.save-state.is-dirty .save-dot {
  background-color: var(--pkm-amber);
}

.save-state.is-saving .save-dot {
  background-color: var(--pkm-accent);
}

.save-state.is-error {
  color: var(--pkm-danger);
}

.save-state.is-error .save-dot {
  background-color: var(--pkm-danger);
}

.doc-save-btn {
  border-radius: var(--pkm-radius-md);
}

.trash-item-text {
  color: var(--pkm-danger);
}

/* 空状态画布 */
.doc-empty-wrap {
  flex: 1;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
  background-color: var(--pkm-bg-paper, #FDFDFC);
}

.doc-empty-card {
  text-align: center;
  max-width: 380px;
  padding: 32px 28px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
}

.empty-title {
  margin: 0 0 8px;
  font-family: var(--pkm-font-serif);
  font-size: 20px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.empty-desc {
  margin: 0 0 20px;
  font-size: 13px;
  color: var(--pkm-ink-secondary);
}

/* 居中超大沉浸文档画布：桌面端外层锁定不滚动，将滚动严格隔离到正文与预览各自区块内 */
.doc-canvas-scroll {
  flex: 1;
  min-height: 0;
  overflow: hidden;
  overscroll-behavior: contain;
  display: flex;
  flex-direction: column;
  background-color: var(--pkm-bg-paper, #FDFDFC);
}

.doc-sheet {
  width: 100%;
  max-width: calc(var(--pkm-measure, 72ch) + 64px);
  margin: 0 auto;
  padding: 24px 32px 16px;
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  display: flex;
  flex-direction: column;
  transition: max-width 0.24s ease, padding 0.24s ease;
}

.doc-sheet.is-split-preview {
  max-width: 1160px;
  padding: 20px 36px 14px;
}

.doc-loading-sheet {
  padding-top: 48px;
}

/* 温和本地草稿恢复提示横幅 */
.draft-recovery-banner {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  padding: 10px 14px;
  margin-bottom: 14px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-amber-soft);
  border: 1px solid rgba(180, 105, 30, 0.28);
  color: var(--el-color-warning-dark-2);
  font-size: 13px;
}

.recovery-info {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.recovery-icon {
  font-size: 16px;
  color: var(--pkm-amber);
  flex-shrink: 0;
}

.recovery-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.recovery-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.draft-banner-fade-enter-active,
.draft-banner-fade-leave-active {
  transition: opacity 0.2s ease, transform 0.2s ease;
}

.draft-banner-fade-enter-from,
.draft-banner-fade-leave-to {
  opacity: 0;
  transform: translateY(-4px);
}

/* 无框大号衬线标题输入 */
.doc-title-input {
  flex-shrink: 0;
  display: block;
  width: 100%;
  border: none;
  outline: none;
  background: transparent;
  padding: 0;
  margin: 0 0 12px;
  resize: none;
  overflow: hidden;
  overflow-wrap: break-word;
  font-size: 30px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.015em;
  color: var(--pkm-ink-primary);
  font-family: var(--pkm-font-serif);
}

.doc-title-input::placeholder {
  color: var(--pkm-ink-disabled);
}

/* 弱化边框的分类与标签属性行 */
.doc-properties {
  flex-shrink: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-bottom: 12px;
  margin-bottom: 14px;
  border-bottom: 1px solid var(--pkm-border);
}

.prop-row {
  display: flex;
  align-items: center;
  gap: 12px;
  min-height: 32px;
}

.prop-label {
  width: 68px;
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  color: var(--pkm-ink-muted);
}

.prop-control {
  flex: 1;
  min-width: 0;
}

.subtle-select {
  width: 100%;
}

.subtle-select :deep(.el-select__wrapper) {
  background-color: transparent;
  box-shadow: 0 0 0 1px transparent inset;
  border-radius: var(--pkm-radius-md);
  padding: 2px 10px;
  transition: background-color 0.16s ease, box-shadow 0.16s ease;
}

.subtle-select :deep(.el-select__wrapper:hover) {
  background-color: var(--pkm-hover-bg);
}

.subtle-select :deep(.el-select__wrapper.is-focused) {
  background-color: var(--pkm-hover-bg);
  box-shadow: 0 0 0 1px var(--pkm-accent-border) inset;
}

.tag-option {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tag-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
}

/* 极简文档正文编辑器区 */
.doc-body {
  flex: 1;
  min-height: 150px;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}

.hidden-editor-input {
  display: none;
}

.md-custom-toolbar-icon {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 15px;
  line-height: 1;
}

.doc-md-editor {
  position: relative;
  z-index: 0;
  isolation: isolate;
  flex: 1;
  width: 100%;
  min-height: 0;
  height: 100%;
  border-radius: var(--pkm-radius-lg);
  overflow: hidden;
  border: 1px solid var(--pkm-border);
  --md-bk-color: var(--pkm-bg-paper, #FDFDFC);
  --md-bk-color-outstand: var(--pkm-bg-list, #F7F8FA);
  --md-bk-hover-color: var(--pkm-hover-bg);
  --md-border-color: var(--pkm-border);
  --md-border-hover-color: var(--pkm-border-strong);
  --md-border-active-color: var(--pkm-accent-border);
  --md-color: var(--pkm-ink-primary, #18222F);
}

.doc-md-editor :deep(.md-editor-code-head) {
  z-index: 1;
}

.doc-md-editor :deep(.md-editor-code) {
  border-radius: var(--pkm-radius-lg);
}

.doc-md-editor :deep(.md-editor-toolbar-wrapper) {
  padding: 4px 8px;
  border-bottom: 1px solid var(--pkm-border);
}

.doc-md-editor :deep(.md-editor-toolbar-item) {
  border-radius: var(--pkm-radius-md);
}

.doc-md-editor :deep(.cm-editor) {
  font-size: 15px;
  line-height: 1.75;
}

.doc-md-editor :deep(.cm-scroller) {
  padding: 10px 8px 24px;
  overscroll-behavior: contain;
}

.doc-md-editor :deep(.md-editor-preview-wrapper) {
  padding: 14px 22px 24px;
  overscroll-behavior: contain;
}

.doc-md-editor :deep(.md-editor-preview) {
  font-size: 15px;
  line-height: 1.8;
  color: var(--pkm-ink-primary);
}

.doc-md-editor.is-wiki-suggest-open :deep(.cm-tooltip-autocomplete) {
  display: none !important;
}

.doc-md-editor :deep(.pkm-wiki-link) {
  display: inline;
  padding: 1px 6px;
  margin: 0 1px;
  border: none;
  border-radius: var(--pkm-radius-sm);
  font: inherit;
  line-height: inherit;
  color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
  cursor: pointer;
  text-decoration: none;
}

.doc-md-editor :deep(.pkm-wiki-link:hover) {
  background-color: rgba(30, 90, 110, 0.16);
  color: var(--pkm-accent-hover);
}

.doc-bottom-panels {
  flex-shrink: 0;
  max-height: min(26vh, 210px);
  overflow-y: auto;
  overscroll-behavior: contain;
}

.doc-bottom-panels :deep(.backlinks-content),
.doc-bottom-panels :deep(.related-content) {
  max-height: none;
  overflow-y: visible;
  overscroll-behavior: auto;
}

.doc-footer-meta {
  flex-shrink: 0;
  padding-top: 12px;
  border-top: 1px solid var(--pkm-border);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 8px;
}

/* 409 冲突弹窗样式 */
.conflict-alert {
  margin-bottom: 12px;
}

.conflict-diff-grid {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 12px;
}

.conflict-col {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
}

.conflict-col-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  font-variant-numeric: tabular-nums;
}

.conflict-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  padding: 6px 8px;
  border-radius: var(--pkm-radius-md);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.conflict-textarea {
  width: 100%;
  height: 240px;
  padding: 10px;
  border-radius: var(--pkm-radius-md);
  border: 1px solid var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  resize: vertical;
  font-size: 12px;
  line-height: 1.6;
  color: var(--pkm-ink-primary);
  font-family: var(--pkm-font-mono);
}

.conflict-footer {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.conflict-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (min-width: 900px) and (max-width: 1180px) {
  .doc-topbar {
    height: auto;
    min-height: 46px;
    padding: 6px 10px;
    flex-wrap: wrap;
    row-gap: 4px;
    column-gap: 8px;
  }

  .topbar-left {
    flex: 1 1 68px;
    min-width: 68px;
  }

  .save-state span:last-child {
    display: none;
  }

  .topbar-right {
    gap: 4px;
    flex-wrap: wrap;
    max-width: 100%;
    margin-left: auto;
    justify-content: flex-end;
  }

  .topbar-action-btn {
    width: 28px;
    padding: 0;
  }

  .action-btn-label {
    display: none;
  }
}

@media (max-width: 899px) {
  .doc-topbar {
    height: auto;
    min-height: 46px;
    padding: 6px 8px;
    flex-wrap: wrap;
    row-gap: 4px;
    column-gap: 6px;
  }

  .topbar-left {
    flex: 1 1 112px;
    min-width: 112px;
    gap: 4px;
  }

  .topbar-right {
    gap: 2px;
    flex-wrap: wrap;
    min-width: 0;
    max-width: 100%;
    margin-left: auto;
    justify-content: flex-end;
  }

  .back-to-list-btn {
    height: 26px;
    padding: 0 6px;
    gap: 3px;
    font-size: 12px;
  }

  .crumb-scope,
  .crumb-sep {
    display: none;
  }

  .save-state span:last-child {
    display: none;
  }

  .sidebar-toggle-btn,
  .topbar-icon-btn,
  .topbar-action-btn {
    width: 24px;
    height: 26px;
    padding: 0;
  }

  .topbar-action-btn {
    border-color: transparent;
    background-color: transparent;
  }

  .action-btn-label {
    display: none;
  }

  .ai-status-group {
    gap: 3px;
  }

  .ai-status-group :deep(.el-tag),
  .topbar-right > :deep(.el-tag) {
    height: 22px;
    padding: 0 5px;
    font-size: 11px;
  }

  .ai-reindex-btn {
    height: 22px;
    padding: 0 6px;
    font-size: 11px;
  }

  .ai-reindex-btn :deep(.el-icon) {
    display: none;
  }

  .doc-save-btn {
    height: 26px;
    padding: 0 7px;
    font-size: 12px;
  }

  .doc-canvas-scroll {
    overflow-y: auto;
    overscroll-behavior: contain;
  }

  .doc-sheet,
  .doc-sheet.is-split-preview {
    height: auto;
    min-height: 100%;
    overflow: visible;
    max-width: 100%;
    padding: 16px 14px 20px;
  }

  .doc-title-input {
    font-size: 24px;
    margin-bottom: 12px;
  }

  .prop-label {
    width: 56px;
  }

  .doc-body {
    flex: 1 0 auto;
    min-height: 360px;
  }

  .doc-md-editor {
    min-height: 360px;
    height: clamp(360px, 58vh, 680px);
    border-radius: var(--pkm-radius-lg);
  }

  /* 移动端样式兜底：即使短暂处于分屏态也转为纵向适配，严禁左右 50%/50% 挤压 */
  .doc-md-editor :deep(.md-editor-content-wrapper) {
    flex-direction: column;
  }

  .doc-md-editor :deep(.md-editor-content-wrapper > .md-editor-custom-scrollbar) {
    width: 100% !important;
    min-height: 0;
    flex: 1 1 0% !important;
  }

  .doc-md-editor
    :deep(.md-editor-content-wrapper > .md-editor-custom-scrollbar:first-child[style*="width: 0%"]),
  .doc-md-editor
    :deep(.md-editor-content-wrapper > .md-editor-custom-scrollbar:first-child[style*="width:0%"]) {
    display: none;
  }

  .doc-md-editor
    :deep(
      .md-editor-content-wrapper
        > .md-editor-custom-scrollbar:first-child[style*="width: 100%"]
        ~ .md-editor-custom-scrollbar
    ),
  .doc-md-editor
    :deep(
      .md-editor-content-wrapper
        > .md-editor-custom-scrollbar:first-child[style*="width:100%"]
        ~ .md-editor-custom-scrollbar
    ) {
    display: none;
  }

  .doc-md-editor :deep(.md-editor-resize-operate) {
    display: none !important;
  }

  .doc-md-editor :deep(.md-editor-preview-wrapper) {
    padding: 10px 6px 20px;
  }

  .doc-bottom-panels {
    max-height: none;
    overflow-y: visible;
    overscroll-behavior: auto;
  }

  .conflict-diff-grid {
    grid-template-columns: 1fr;
  }
}

@media (max-width: 440px) {
  .topbar-left {
    flex: 1 1 auto;
    min-width: max-content;
  }

  .doc-breadcrumb {
    display: none;
  }
}

/* ==================== M8：AI 建议标签 / 对照原图卡片 ==================== */
.tags-prop-control {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

.tags-select {
  flex: 1;
  min-width: 180px;
}

.ai-tag-suggest-btn {
  flex-shrink: 0;
  border-radius: var(--pkm-radius-md);
}

.ocr-compare-panel {
  flex-shrink: 0;
  margin-top: 10px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  overflow: hidden;
}

.ocr-card-header {
  min-height: 36px;
  padding: 0 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.ocr-card-header:hover {
  background-color: var(--pkm-hover-bg);
}

.ocr-toggle-btn {
  flex: 1;
  min-width: 0;
  min-height: 36px;
  height: auto;
  border: none;
  background: transparent;
  padding: 0;
  padding-block: 6px;
  display: flex;
  align-items: center;
  gap: 6px;
  cursor: pointer;
  color: var(--pkm-ink-primary);
  text-align: left;
  flex-wrap: wrap;
}

.ocr-toggle-icon {
  font-size: 12px;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.ocr-brand-icon {
  font-size: 14px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.ocr-panel-title {
  font-size: 12px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
  flex-shrink: 0;
}

.ocr-conf-badge {
  padding: 1px 7px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.ocr-reocr-btn {
  flex-shrink: 0;
  border-radius: var(--pkm-radius-md);
}

.ocr-reocr-btn.is-ai-unconfigured {
  opacity: 0.6;
  filter: grayscale(0.45);
}

.ocr-card-content {
  max-height: none;
  overflow-y: visible;
  overscroll-behavior: auto;
  padding: 10px 12px;
  border-top: 1px solid var(--pkm-border);
  display: flex;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}

.ocr-thumb-wrap {
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  padding: 4px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.ocr-source-thumb {
  width: 120px;
  height: 120px;
  border-radius: var(--pkm-radius-md);
  cursor: zoom-in;
}

.ocr-meta-info {
  flex: 1;
  min-width: 180px;
  display: flex;
  flex-direction: column;
  gap: 6px;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  line-height: 1.5;
}

.ocr-reason-text {
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.ocr-zoom-tip {
  color: var(--pkm-ink-muted);
}

.tag-suggest-body {
  max-height: min(64dvh, 460px);
  overflow-y: auto;
  overscroll-behavior: contain;
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding-right: 2px;
}

.tag-suggest-hint {
  margin: 0;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  line-height: 1.5;
}

.tag-suggest-empty {
  padding: 16px 8px;
  text-align: center;
  font-size: 13px;
  color: var(--pkm-ink-muted);
}

.tag-suggest-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 0 4px;
}

.tag-suggest-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
}

.tag-suggest-item {
  width: 100%;
  box-sizing: border-box;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-list);
  padding: 8px 12px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.tag-suggest-item:hover {
  border-color: var(--pkm-accent-border);
  background-color: var(--pkm-bg-paper);
}

.tag-suggest-checkbox {
  min-width: 0;
  flex: 1 1 160px;
  width: 100%;
  height: auto;
  margin-right: 0;
  white-space: normal;
  align-items: flex-start;
}

.tag-suggest-checkbox :deep(.el-checkbox),
.tag-suggest-item :deep(.el-checkbox) {
  width: 100%;
  height: auto;
  margin-right: 0;
  white-space: normal;
  align-items: flex-start;
}

.tag-suggest-checkbox :deep(.el-checkbox__label),
.tag-suggest-item :deep(.el-checkbox__label) {
  flex: 1;
  min-width: 0;
  white-space: normal;
  word-break: break-word;
  line-height: 1.45;
}

.tag-suggest-label {
  display: inline-flex;
  align-items: flex-start;
  gap: 7px;
  max-width: 100%;
  min-width: 0;
  font-size: 13px;
  color: var(--pkm-ink-primary);
}

.suggest-tag-dot {
  width: 9px;
  height: 9px;
  margin-top: 5px;
  border-radius: 50%;
  flex-shrink: 0;
}

.suggest-tag-name {
  min-width: 0;
  font-weight: 500;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.tag-suggest-badges {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}

.tag-bound-badge {
  padding: 1px 7px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 11px;
}

.tag-source-badge {
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 500;
}

.tag-source-badge.is-existing {
  background-color: var(--pkm-success-soft);
  color: var(--pkm-success);
}

.tag-source-badge.is-new {
  background-color: var(--pkm-amber-soft);
  color: var(--pkm-amber);
}

.tag-suggest-footer {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 8px;
  flex-wrap: wrap;
}

.tag-suggest-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 899px) {
  .ocr-card-content,
  .doc-bottom-panels :deep(.backlinks-content),
  .doc-bottom-panels :deep(.related-content) {
    max-height: clamp(140px, 22vh, 200px);
    overflow-y: auto;
    overscroll-behavior: contain;
  }

  .ocr-card-header {
    flex-wrap: wrap;
    padding: 6px 10px;
  }

  .ocr-reocr-btn {
    width: 100%;
  }

  .tag-suggest-footer {
    justify-content: stretch;
  }

  .tag-suggest-footer :deep(.el-button) {
    flex: 1 1 auto;
  }
}
</style>
