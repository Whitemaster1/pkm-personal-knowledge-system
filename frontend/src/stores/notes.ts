import axios from "axios";
import { computed, ref, watch } from "vue";
import { defineStore } from "pinia";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  createNoteApi,
  deleteNoteApi,
  extractApiError,
  fetchNoteDetailApi,
  fetchNotesApi,
  isNoteConflictError,
  toggleNoteFavoriteApi,
  updateNoteApi,
  type NoteConflictPayload,
  type NoteCreatePayload,
  type NoteDetail,
  type NoteListItem,
  type NoteOrdering,
  type NoteQueryParams,
} from "@/api/notes";
import {
  areDraftFieldsEqual,
  isDraftDifferentFromNote,
  readNoteDraft,
  removeNoteDraft,
  writeNoteDraft,
  type StoredNoteDraft,
} from "@/utils/noteDraftStorage";
import { useAuthStore } from "./auth";
import { useTaxonomyStore } from "./taxonomy";

const AUTO_SAVE_DELAY_MS = 2200;
const LOCAL_DRAFT_DEBOUNCE_MS = 250;

export type NoteFilterMode = "all" | "favorite" | "unclassified" | "category" | "tag";
export type MobileTab = "nav" | "list" | "editor";

export interface NoteDraft {
  title: string;
  content: string;
  category: number | null;
  tags: number[];
}

export interface CreateNoteOptions extends NoteCreatePayload {
  inheritFilter?: boolean;
}

function createEmptyDraft(): NoteDraft {
  return {
    title: "",
    content: "",
    category: null,
    tags: [],
  };
}

/**
 * 笔记列表、筛选分页、编辑器草稿、乐观锁冲突及双端状态管理仓库。
 */
export const useNotesStore = defineStore("notes", () => {
  const authStore = useAuthStore();
  const taxonomyStore = useTaxonomyStore();

  // 列表、筛选与分页状态
  const notes = ref<NoteListItem[]>([]);
  const total = ref(0);
  const listLoading = ref(false);
  const filterMode = ref<NoteFilterMode>("all");
  const selectedCategoryId = ref<number | null>(null);
  const selectedTagId = ref<number | null>(null);
  const includeChildren = ref(false);
  const ordering = ref<NoteOrdering>("-updated_at");
  const page = ref(1);
  const pageSize = ref(20);

  // 当前编辑笔记与草稿状态
  const activeNote = ref<NoteDetail | null>(null);
  const detailLoading = ref(false);
  const draft = ref<NoteDraft>(createEmptyDraft());
  const saving = ref(false);
  const autoSaving = ref(false);
  const autoSavePaused = ref(false);
  const autoSaveError = ref<string | null>(null);
  const pendingRecoveryDraft = ref<StoredNoteDraft | null>(null);
  const creating = ref(false);
  const deleting = ref(false);
  const lastSavedAt = ref<string | null>(null);

  // 409 乐观锁并发冲突弹窗状态
  const conflictDialogVisible = ref(false);
  const conflictData = ref<NoteConflictPayload | null>(null);

  // 手机端单栏激活视图
  const mobileTab = ref<MobileTab>("list");

  // 并发竞态与定时器控制状态（非响应式内部变量）
  let listRequestSeq = 0;
  let detailRequestSeq = 0;
  let selectIntentSeq = 0;
  const pendingFavorites = new Map<number, Promise<void>>();
  const pendingFavoriteIds = ref<Set<number>>(new Set());
  let activeSavePromise: Promise<boolean> | null = null;
  let autoSaveTimer: ReturnType<typeof setTimeout> | null = null;
  let localDraftTimer: ReturnType<typeof setTimeout> | null = null;

  function isFavoritePending(id: number): boolean {
    return pendingFavoriteIds.value.has(id);
  }

  function setFavoritePending(id: number, pending: boolean): void {
    const next = new Set(pendingFavoriteIds.value);
    if (pending) {
      next.add(id);
    } else {
      next.delete(id);
    }
    pendingFavoriteIds.value = next;
  }

  /**
   * 深度对比草稿四字段（title、content、category、排序后的 tags）与已加载服务端快照。
   */
  const isDirty = computed(() => {
    const current = activeNote.value;
    if (!current) return false;

    if (draft.value.title !== current.title) return true;
    if (draft.value.content !== current.content) return true;
    if (draft.value.category !== current.category) return true;

    const draftTags = [...draft.value.tags].sort((a, b) => a - b);
    const serverTags = [...current.tags].sort((a, b) => a - b);
    if (draftTags.length !== serverTags.length) return true;

    for (let i = 0; i < draftTags.length; i += 1) {
      if (draftTags[i] !== serverTags[i]) return true;
    }
    return false;
  });

  const canSave = computed(() => Boolean(activeNote.value) && !saving.value && isDirty.value);
  const wordCount = computed(() => draft.value.content.length);

  /**
   * 获取当前已登录用户 ID（用于 localStorage 草稿按账号隔离）。
   */
  function getCurrentUserId(): number | null {
    return authStore.user?.id ?? null;
  }

  /**
   * 清理指定笔记在 localStorage 中的本地草稿。
   */
  function removeCurrentNoteDraft(noteId: number): void {
    const userId = getCurrentUserId();
    if (userId === null) return;
    removeNoteDraft(userId, noteId);
  }

  function cancelAutoSave(): void {
    if (autoSaveTimer !== null) {
      clearTimeout(autoSaveTimer);
      autoSaveTimer = null;
    }
  }

  function cancelLocalDraftTimer(): void {
    if (localDraftTimer !== null) {
      clearTimeout(localDraftTimer);
      localDraftTimer = null;
    }
  }

  /**
   * 同步将当前草稿刷盘至 localStorage（或无脏改时清理旧草稿）；
   * 供 beforeunload 事件与异步保存降级兜底直接调用。
   */
  function flushLocalDraft(): void {
    cancelLocalDraftTimer();
    const userId = getCurrentUserId();
    const current = activeNote.value;
    if (userId === null || !current || detailLoading.value) return;

    if (isDirty.value) {
      writeNoteDraft({
        userId,
        noteId: current.id,
        title: draft.value.title,
        content: draft.value.content,
        category: draft.value.category,
        tags: [...draft.value.tags],
        baseUpdatedAt: current.updated_at,
      });
    } else if (pendingRecoveryDraft.value?.noteId !== current.id) {
      removeNoteDraft(userId, current.id);
    }
  }

  function scheduleLocalDraftWrite(): void {
    cancelLocalDraftTimer();
    if (!activeNote.value || detailLoading.value) return;
    localDraftTimer = setTimeout(() => {
      localDraftTimer = null;
      flushLocalDraft();
    }, LOCAL_DRAFT_DEBOUNCE_MS);
  }

  async function triggerAutoSave(): Promise<void> {
    if (
      !activeNote.value ||
      detailLoading.value ||
      conflictDialogVisible.value ||
      autoSavePaused.value ||
      !isDirty.value ||
      saving.value ||
      creating.value ||
      deleting.value
    ) {
      return;
    }
    await saveActiveNote(undefined, { silent: true });
  }

  function scheduleAutoSave(): void {
    cancelAutoSave();
    if (
      !activeNote.value ||
      detailLoading.value ||
      conflictDialogVisible.value ||
      autoSavePaused.value ||
      !isDirty.value
    ) {
      return;
    }
    autoSaveTimer = setTimeout(() => {
      autoSaveTimer = null;
      void triggerAutoSave();
    }, AUTO_SAVE_DELAY_MS);
  }

  /**
   * 监听草稿四字段变更：防抖写入 localStorage 兜底，并调度 ~2.2s 静默自动保存。
   */
  watch(
    () => draft.value,
    () => {
      const current = activeNote.value;
      if (!current || detailLoading.value) return;

      if (!isDirty.value) {
        cancelAutoSave();
        return;
      }

      // 用户已主动修改内容时，以实时编辑内容为准，自动收起旧的恢复草稿提示横幅
      if (pendingRecoveryDraft.value?.noteId === current.id) {
        pendingRecoveryDraft.value = null;
      }

      scheduleLocalDraftWrite();
      scheduleAutoSave();
    },
    { deep: true },
  );

  /**
   * 应用检测到的本地恢复草稿到编辑器。
   */
  function applyRecoveryDraft(): void {
    const recovery = pendingRecoveryDraft.value;
    const current = activeNote.value;
    if (!recovery || !current || recovery.noteId !== current.id) return;

    draft.value = {
      title: recovery.title,
      content: recovery.content,
      category: recovery.category,
      tags: [...recovery.tags],
    };
    pendingRecoveryDraft.value = null;
    autoSaveError.value = null;
    if (!autoSavePaused.value && !conflictDialogVisible.value) {
      scheduleAutoSave();
    }
    ElMessage.success("已恢复本地草稿");
  }

  /**
   * 忽略并清理当前笔记的本地恢复草稿。
   */
  function dismissRecoveryDraft(): void {
    const current = activeNote.value;
    if (current) {
      removeCurrentNoteDraft(current.id);
    }
    pendingRecoveryDraft.value = null;
  }

  /**
   * 将服务端笔记快照同步到本地草稿；传 null 时清空草稿。
   */
  function syncDraft(note: NoteDetail | null): void {
    if (!note) {
      draft.value = createEmptyDraft();
      return;
    }
    draft.value = {
      title: note.title,
      content: note.content,
      category: note.category,
      tags: [...note.tags],
    };
  }

  /**
   * 按当前筛选条件、排序与分页参数组装查询参数。
   */
  function buildQueryParams(): NoteQueryParams {
    const params: NoteQueryParams = {
      ordering: ordering.value,
      page: page.value,
      page_size: pageSize.value,
    };

    if (filterMode.value === "favorite") {
      params.is_favorite = true;
    } else if (filterMode.value === "unclassified") {
      params.category = "unclassified";
    } else if (filterMode.value === "category" && selectedCategoryId.value !== null) {
      params.category = selectedCategoryId.value;
      params.include_children = includeChildren.value;
    } else if (filterMode.value === "tag" && selectedTagId.value !== null) {
      params.tag = selectedTagId.value;
    }

    return params;
  }

  /**
   * 加载笔记分页列表，并在非首页结果为空时按总数一步回退到有效页（防乱序覆盖与跨多页空页死胡同）。
   */
  async function loadNotes(): Promise<void> {
    const seq = ++listRequestSeq;
    listLoading.value = true;
    try {
      const data = await fetchNotesApi(buildQueryParams());
      if (seq !== listRequestSeq) return;

      if (data.results.length === 0 && page.value > 1) {
        const maxPage = Math.max(1, Math.ceil(data.count / pageSize.value));
        page.value = Math.min(page.value - 1, maxPage);
        await loadNotes();
        return;
      }

      notes.value = data.results;
      total.value = data.count;
    } catch (err: unknown) {
      if (seq !== listRequestSeq) return;
      ElMessage.error(extractApiError(err, "加载笔记列表失败"));
    } finally {
      if (seq === listRequestSeq) {
        listLoading.value = false;
      }
    }
  }

  async function applyFilter(
    mode: NoteFilterMode,
    targetId: number | null = null,
  ): Promise<void> {
    filterMode.value = mode;
    selectedCategoryId.value = mode === "category" ? targetId : null;
    selectedTagId.value = mode === "tag" ? targetId : null;
    page.value = 1;
    await loadNotes();
  }

  async function resetFilter(): Promise<void> {
    await applyFilter("all");
  }

  async function setOrdering(nextOrdering: NoteOrdering): Promise<void> {
    ordering.value = nextOrdering;
    page.value = 1;
    await loadNotes();
  }

  async function setIncludeChildren(enabled: boolean): Promise<void> {
    includeChildren.value = enabled;
    page.value = 1;
    await loadNotes();
  }

  async function setPage(nextPage: number): Promise<void> {
    page.value = Math.max(1, nextPage);
    await loadNotes();
  }

  async function setPageSize(nextSize: number): Promise<void> {
    pageSize.value = nextSize;
    page.value = 1;
    await loadNotes();
  }

  /**
   * 全路径草稿保护三态弹窗：
   * - 点击「保存并继续」-> 尝试保存，成功返回 true，失败或 409 返回 false；
   * - 点击「放弃修改」（action === "cancel"）-> 丢弃本地草稿返回 true；
   * - 点击关闭图标 / ESC（action === "close"）-> 保留草稿并返回 false 中止操作。
   */
  async function confirmDiscardOrSave(): Promise<boolean> {
    if (!isDirty.value) return true;
    cancelAutoSave();

    try {
      await ElMessageBox.confirm(
        "当前笔记有未保存的修改，是否保存后再继续？",
        "未保存提醒",
        {
          type: "warning",
          confirmButtonText: "保存并继续",
          cancelButtonText: "放弃修改",
          distinguishCancelAndClose: true,
          closeOnClickModal: false,
        },
      );
      if (saving.value && activeSavePromise) {
        const prevOk = await activeSavePromise;
        if (!prevOk || conflictDialogVisible.value) {
          return false;
        }
      }
      if (conflictDialogVisible.value) {
        return false;
      }
      if (!isDirty.value) {
        return true;
      }
      return await saveActiveNote();
    } catch (action: unknown) {
      if (action === "cancel") {
        cancelAutoSave();
        cancelLocalDraftTimer();
        if (activeNote.value) {
          removeCurrentNoteDraft(activeNote.value.id);
        }
        pendingRecoveryDraft.value = null;
        autoSavePaused.value = false;
        autoSaveError.value = null;
        syncDraft(activeNote.value);
        return true;
      }
      scheduleAutoSave();
      return false;
    }
  }

  /**
   * 选中并加载单篇笔记详情（同篇非加载态直接保留当前草稿；切篇前触发草稿保护，确认后再递增详情序号避免取消弹窗污染飞行中保存）。
   */
  async function selectNote(id: number): Promise<boolean> {
    if (activeNote.value?.id === id && !detailLoading.value) {
      selectIntentSeq += 1;
      return true;
    }

    const intentSeq = ++selectIntentSeq;

    if (activeNote.value?.id !== id) {
      const canProceed = await confirmDiscardOrSave();
      if (!canProceed || intentSeq !== selectIntentSeq) {
        return false;
      }
    }

    const seq = ++detailRequestSeq;
    detailLoading.value = true;
    cancelAutoSave();
    cancelLocalDraftTimer();
    try {
      const detail = await fetchNoteDetailApi(id);
      if (seq !== detailRequestSeq) return false;

      activeNote.value = detail;
      syncDraft(detail);
      lastSavedAt.value = detail.updated_at;
      conflictDialogVisible.value = false;
      conflictData.value = null;
      autoSavePaused.value = false;
      autoSaveError.value = null;

      const userId = getCurrentUserId();
      if (userId !== null) {
        const stored = readNoteDraft(userId, detail.id);
        if (stored && isDraftDifferentFromNote(stored, detail)) {
          pendingRecoveryDraft.value = stored;
        } else {
          pendingRecoveryDraft.value = null;
          if (stored) {
            removeNoteDraft(userId, detail.id);
          }
        }
      } else {
        pendingRecoveryDraft.value = null;
      }

      // 同步列表缓存中对应卡片的展示元数据
      const listItem = notes.value.find((item) => item.id === detail.id);
      if (listItem) {
        listItem.title = detail.title;
        listItem.category = detail.category;
        listItem.category_detail = detail.category_detail;
        listItem.tags = [...detail.tags];
        listItem.tags_detail = [...detail.tags_detail];
        listItem.is_favorite = detail.is_favorite;
        listItem.index_status = detail.index_status;
        listItem.updated_at = detail.updated_at;
      }
      return true;
    } catch (err: unknown) {
      if (seq !== detailRequestSeq) return false;

      if (axios.isAxiosError(err) && err.response?.status === 404) {
        ElMessage.warning("该笔记不存在或已被删除");
        removeCurrentNoteDraft(id);
        if (activeNote.value?.id === id) {
          activeNote.value = null;
          syncDraft(null);
          pendingRecoveryDraft.value = null;
        }
        await loadNotes();
      } else {
        ElMessage.error(extractApiError(err, "加载笔记详情失败"));
      }
      return false;
    } finally {
      if (seq === detailRequestSeq) {
        detailLoading.value = false;
      }
    }
  }

  /**
   * 创建新笔记并选中打开（支持显式指定 title/content/category/tags/is_favorite；
   * 默认不继承当前侧栏筛选上下文，避免双链一键新建误带入收藏或无关标签）。
   */
  async function createNote(options: CreateNoteOptions = {}): Promise<NoteDetail | null> {
    if (creating.value || (saving.value && !autoSaving.value)) return null;

    creating.value = true;
    cancelAutoSave();
    try {
      const intentSeq = ++selectIntentSeq;
      const canProceed = await confirmDiscardOrSave();
      if (!canProceed || intentSeq !== selectIntentSeq) return null;

      const createSeq = ++detailRequestSeq;
      // 新建请求接管详情态时立即终止前序详情骨架屏，避免创建失败后永久卡死 loading
      detailLoading.value = false;

      const { inheritFilter = false, ...explicitPayload } = options;
      const payload: NoteCreatePayload = { ...explicitPayload };

      if (inheritFilter) {
        if (
          payload.category === undefined &&
          filterMode.value === "category" &&
          selectedCategoryId.value !== null
        ) {
          payload.category = selectedCategoryId.value;
        } else if (
          payload.tags === undefined &&
          filterMode.value === "tag" &&
          selectedTagId.value !== null
        ) {
          payload.tags = [selectedTagId.value];
        } else if (payload.is_favorite === undefined && filterMode.value === "favorite") {
          payload.is_favorite = true;
        }
      }

      const created = await createNoteApi(payload);
      if (createSeq !== detailRequestSeq) {
        // 请求飞行期间用户已切换其他笔记或重置状态，仅刷新列表与统计，绝不覆盖当前编辑区
        await Promise.all([loadNotes(), taxonomyStore.loadTaxonomy()]);
        return null;
      }

      cancelLocalDraftTimer();
      activeNote.value = created;
      syncDraft(created);
      lastSavedAt.value = created.updated_at;
      conflictDialogVisible.value = false;
      conflictData.value = null;
      pendingRecoveryDraft.value = null;
      autoSavePaused.value = false;
      autoSaveError.value = null;
      page.value = 1;

      await Promise.all([loadNotes(), taxonomyStore.loadTaxonomy()]);
      return created;
    } catch (err: unknown) {
      ElMessage.error(extractApiError(err, "新建笔记失败"));
      return null;
    } finally {
      creating.value = false;
    }
  }

  /**
   * 侧栏/工作台快捷新建笔记（保持向后兼容，默认继承当前侧栏筛选条件）。
   */
  async function createNewNote(): Promise<boolean> {
    return Boolean(await createNote({ inheritFilter: true }));
  }

  /**
   * 保存当前编辑笔记（等待同笔记飞行中的收藏请求以避免假 409；必传 expected_updated_at；捕获 409 与 404）。
   * 支持 silent 静默自动保存模式与「飞行前快照比对」防吞字机制。
   */
  async function saveActiveNote(
    overrideUpdatedAt?: string,
    options?: { silent?: boolean },
  ): Promise<boolean> {
    const silent = options?.silent ?? false;
    if (!silent) {
      cancelAutoSave();
    }

    if (saving.value) {
      if (silent) return false;
      if (activeSavePromise) {
        const prevOk = await activeSavePromise;
        if (!prevOk || conflictDialogVisible.value) {
          return false;
        }
        if (!isDirty.value) {
          ElMessage.success("已保存");
          return true;
        }
      } else {
        return false;
      }
    }

    const initialNote = activeNote.value;
    if (!initialNote || saving.value) return false;

    const saveSeq = detailRequestSeq;
    saving.value = true;
    autoSaving.value = silent;
    autoSaveError.value = null;
    let shouldRescheduleAfterSave = false;

    const executeSave = async (): Promise<boolean> => {
      try {
        const pendingFavorite = pendingFavorites.get(initialNote.id);
        if (pendingFavorite) {
          await pendingFavorite;
        }

        const current = activeNote.value;
        if (!current || current.id !== initialNote.id || detailRequestSeq !== saveSeq) {
          return false;
        }

        // 记录发包前快照，防止请求飞行期间用户继续输入被返回结果覆盖吞字
        const sentSnapshot: NoteDraft = {
          title: draft.value.title,
          content: draft.value.content,
          category: draft.value.category,
          tags: [...draft.value.tags],
        };

        const updated = await updateNoteApi(current.id, {
          title: sentSnapshot.title,
          content: sentSnapshot.content,
          category: sentSnapshot.category,
          tags: [...sentSnapshot.tags],
          expected_updated_at: overrideUpdatedAt ?? current.updated_at,
        });

        const stillSameContext =
          activeNote.value?.id === current.id && detailRequestSeq === saveSeq;

        if (stillSameContext) {
          // 无论期间是否继续编辑，都先更新服务端元数据与 updated_at 防止下次假 409
          activeNote.value = updated;
          lastSavedAt.value = updated.updated_at;
          conflictDialogVisible.value = false;
          conflictData.value = null;
          autoSavePaused.value = false;
          autoSaveError.value = null;

          if (areDraftFieldsEqual(draft.value, sentSnapshot)) {
            syncDraft(updated);
            if (pendingRecoveryDraft.value?.noteId === updated.id) {
              pendingRecoveryDraft.value = null;
            }
            cancelLocalDraftTimer();
            removeCurrentNoteDraft(updated.id);
          } else {
            // 飞行期间用户继续编辑：严禁覆盖当前 draft，立即刷盘本地草稿并在结束后续传增量
            flushLocalDraft();
            shouldRescheduleAfterSave = true;
          }
        }

        await Promise.all([loadNotes(), taxonomyStore.loadTaxonomy()]);
        if (stillSameContext && !silent) {
          ElMessage.success("已保存");
        }
        return stillSameContext;
      } catch (err: unknown) {
        const stillSameContext =
          activeNote.value?.id === initialNote.id && detailRequestSeq === saveSeq;

        if (isNoteConflictError(err)) {
          if (stillSameContext) {
            conflictData.value = err.response!.data;
            conflictDialogVisible.value = true;
            autoSavePaused.value = true;
            cancelAutoSave();
            autoSaveError.value = "检测到版本冲突，已暂停自动保存";
            flushLocalDraft();
          }
          return false;
        }
        if (axios.isAxiosError(err) && err.response?.status === 404) {
          if (stillSameContext) {
            cancelAutoSave();
            cancelLocalDraftTimer();
            conflictDialogVisible.value = false;
            conflictData.value = null;
            pendingRecoveryDraft.value = null;
            autoSavePaused.value = false;
            autoSaveError.value = null;
            activeNote.value = null;
            syncDraft(null);
            lastSavedAt.value = null;
            if (mobileTab.value === "editor") {
              mobileTab.value = "list";
            }
            ElMessage.warning("该笔记不存在或已被删除");
          }
          removeCurrentNoteDraft(initialNote.id);
          await Promise.all([loadNotes(), taxonomyStore.loadTaxonomy()]);
          return false;
        }

        const errMessage = extractApiError(
          err,
          silent ? "自动保存失败，已暂存本地草稿" : "保存笔记失败",
        );
        if (silent) {
          if (stillSameContext) {
            autoSaveError.value = errMessage;
            flushLocalDraft();
          }
        } else {
          ElMessage.error(errMessage);
        }
        return false;
      } finally {
        saving.value = false;
        autoSaving.value = false;
        activeSavePromise = null;
        if (shouldRescheduleAfterSave && !autoSavePaused.value && !conflictDialogVisible.value) {
          scheduleAutoSave();
        }
      }
    };

    const run = executeSave();
    activeSavePromise = run;
    return run;
  }

  /**
   * 暂不处理版本冲突，关闭弹窗并保留本地草稿继续编辑。
   */
  function dismissConflict(): void {
    conflictDialogVisible.value = false;
  }

  /**
   * 冲突解决分支 1：加载云端最新版本，放弃本地冲突修改并恢复自动保存。
   */
  async function resolveConflictUseServer(): Promise<void> {
    if (!conflictData.value) return;
    const serverNote = conflictData.value.server_note;
    cancelAutoSave();
    cancelLocalDraftTimer();
    activeNote.value = serverNote;
    syncDraft(serverNote);
    lastSavedAt.value = serverNote.updated_at;
    conflictDialogVisible.value = false;
    conflictData.value = null;
    pendingRecoveryDraft.value = null;
    autoSavePaused.value = false;
    autoSaveError.value = null;
    removeCurrentNoteDraft(serverNote.id);
    await Promise.all([loadNotes(), taxonomyStore.loadTaxonomy()]);
    ElMessage.info("已加载云端最新版本");
  }

  /**
   * 冲突解决分支 2：携带服务端最新版本号强制以本地草稿覆盖云端。
   */
  async function resolveConflictOverwrite(): Promise<boolean> {
    if (!conflictData.value) return false;
    return await saveActiveNote(conflictData.value.server_updated_at);
  }

  /**
   * 切换收藏状态：按笔记 ID 互斥防重入并等待同笔记保存完成；
   * 仅更新列表中对应项及 activeNote 的 is_favorite / updated_at，
   * 不调用 syncDraft，绝不污染当前未保存的编辑器草稿，同时防止后续保存误撞 409。
   */
  async function toggleFavorite(id: number): Promise<void> {
    const existing = pendingFavorites.get(id);
    if (existing) {
      return existing;
    }

    let task!: Promise<void>;
    const run = async (): Promise<void> => {
      setFavoritePending(id, true);
      try {
        if (activeNote.value?.id === id && activeSavePromise) {
          await activeSavePromise;
        }
        if (!authStore.isAuthenticated) {
          return;
        }

        const res = await toggleNoteFavoriteApi(id);

        const listItem = notes.value.find((item) => item.id === id);
        if (listItem) {
          listItem.is_favorite = res.is_favorite;
          listItem.updated_at = res.updated_at;
        }

        if (activeNote.value?.id === id) {
          activeNote.value.is_favorite = res.is_favorite;
          activeNote.value.updated_at = res.updated_at;
          lastSavedAt.value = res.updated_at;
        }

        ElMessage.success(res.is_favorite ? "已添加到我的收藏" : "已取消收藏");

        if (filterMode.value === "favorite" && !res.is_favorite) {
          const prevLen = notes.value.length;
          notes.value = notes.value.filter((item) => item.id !== id);
          if (notes.value.length < prevLen) {
            total.value = Math.max(0, total.value - 1);
          }
          if (notes.value.length === 0 && page.value > 1) {
            page.value -= 1;
          }
          await loadNotes();
        } else if (
          filterMode.value === "favorite" &&
          res.is_favorite &&
          !notes.value.some((item) => item.id === id)
        ) {
          await loadNotes();
        }
      } catch (err: unknown) {
        if (axios.isAxiosError(err) && err.response?.status === 404) {
          ElMessage.warning("该笔记不存在或已被删除");
          removeCurrentNoteDraft(id);
          if (activeNote.value?.id === id) {
            cancelAutoSave();
            cancelLocalDraftTimer();
            activeNote.value = null;
            syncDraft(null);
            lastSavedAt.value = null;
            pendingRecoveryDraft.value = null;
          }
          await loadNotes();
        } else {
          ElMessage.error(extractApiError(err, "更新收藏状态失败"));
        }
      } finally {
        setFavoritePending(id, false);
        if (pendingFavorites.get(id) === task) {
          pendingFavorites.delete(id);
        }
      }
    };

    task = run();
    pendingFavorites.set(id, task);
    return task;
  }

  /**
   * 版本历史回滚成功后，将服务端返回的最新笔记详情同步至工作台编辑态、草稿缓存与列表/分类树。
   */
  async function applyRestoredVersion(restored: NoteDetail): Promise<void> {
    cancelAutoSave();
    cancelLocalDraftTimer();
    detailRequestSeq += 1;
    detailLoading.value = false;
    removeCurrentNoteDraft(restored.id);

    if (activeNote.value?.id === restored.id) {
      activeNote.value = restored;
      syncDraft(restored);
      lastSavedAt.value = restored.updated_at;
      conflictDialogVisible.value = false;
      conflictData.value = null;
      pendingRecoveryDraft.value = null;
      autoSavePaused.value = false;
      autoSaveError.value = null;
    }

    const listItem = notes.value.find((item) => item.id === restored.id);
    if (listItem) {
      listItem.title = restored.title;
      listItem.category = restored.category;
      listItem.category_detail = restored.category_detail;
      listItem.tags = [...restored.tags];
      listItem.tags_detail = [...restored.tags_detail];
      listItem.is_favorite = restored.is_favorite;
      listItem.index_status = restored.index_status;
      listItem.updated_at = restored.updated_at;
    }

    await Promise.all([loadNotes(), taxonomyStore.loadTaxonomy()]);
  }

  /**
   * 软删除笔记：删除末页最后一条时主动回退 page - 1，并依赖 loadNotes 空页兜底。
   */
  async function softDeleteNote(id: number): Promise<boolean> {
    if (deleting.value) return false;

    const wasActive = activeNote.value?.id === id;
    if (wasActive) {
      cancelAutoSave();
    }

    deleting.value = true;
    try {
      await deleteNoteApi(id);
      removeCurrentNoteDraft(id);

      if (activeNote.value?.id === id) {
        cancelAutoSave();
        cancelLocalDraftTimer();
        detailRequestSeq += 1;
        detailLoading.value = false;
        activeNote.value = null;
        syncDraft(null);
        lastSavedAt.value = null;
        conflictDialogVisible.value = false;
        conflictData.value = null;
        pendingRecoveryDraft.value = null;
        autoSavePaused.value = false;
        autoSaveError.value = null;
        if (mobileTab.value === "editor") {
          mobileTab.value = "list";
        }
      }

      const wasInCurrentList = notes.value.some((item) => item.id === id);
      if (wasInCurrentList && notes.value.length <= 1 && page.value > 1) {
        page.value -= 1;
      }

      await Promise.all([loadNotes(), taxonomyStore.loadTaxonomy()]);
      ElMessage.success("笔记已移入回收站");
      return true;
    } catch (err: unknown) {
      if (wasActive && activeNote.value?.id === id && isDirty.value) {
        scheduleAutoSave();
      }
      ElMessage.error(extractApiError(err, "删除笔记失败"));
      return false;
    } finally {
      deleting.value = false;
    }
  }

  /**
   * 分类删除后联动同步筛选条件、当前激活笔记及草稿分类字段。
   */
  async function syncAfterCategoryDeleted(deletedId: number): Promise<void> {
    if (filterMode.value === "category" && selectedCategoryId.value === deletedId) {
      filterMode.value = "all";
      selectedCategoryId.value = null;
      includeChildren.value = false;
      page.value = 1;
    }

    if (activeNote.value?.category === deletedId) {
      activeNote.value.category = null;
      activeNote.value.category_detail = null;
    }

    if (draft.value.category === deletedId) {
      draft.value.category = null;
    }

    await loadNotes();
  }

  /**
   * 标签增删改后联动同步筛选条件、当前激活笔记与草稿中的标签引用。
   */
  async function syncAfterTagMutated(deletedTagId?: number): Promise<void> {
    if (deletedTagId !== undefined) {
      if (filterMode.value === "tag" && selectedTagId.value === deletedTagId) {
        filterMode.value = "all";
        selectedTagId.value = null;
        page.value = 1;
      }
      if (activeNote.value) {
        activeNote.value.tags = activeNote.value.tags.filter((tid) => tid !== deletedTagId);
        activeNote.value.tags_detail = activeNote.value.tags_detail.filter(
          (t) => t.id !== deletedTagId,
        );
      }
      if (draft.value.tags.includes(deletedTagId)) {
        draft.value.tags = draft.value.tags.filter((tid) => tid !== deletedTagId);
      }
    } else if (activeNote.value) {
      // 标签重命名或变色时，同步刷新当前笔记展示的标签元信息
      activeNote.value.tags_detail = activeNote.value.tags
        .map((tid) => taxonomyStore.tagMap.get(tid))
        .filter((t): t is NonNullable<typeof t> => Boolean(t))
        .map((t) => ({ id: t.id, name: t.name, color: t.color }));
    }

    await loadNotes();
  }

  /**
   * 登出时清空全部工作台笔记状态。
   */
  function resetState(): void {
    cancelAutoSave();
    cancelLocalDraftTimer();
    listRequestSeq += 1;
    detailRequestSeq += 1;
    selectIntentSeq += 1;
    pendingFavorites.clear();
    pendingFavoriteIds.value = new Set();
    activeSavePromise = null;
    notes.value = [];
    total.value = 0;
    listLoading.value = false;
    filterMode.value = "all";
    selectedCategoryId.value = null;
    selectedTagId.value = null;
    includeChildren.value = false;
    ordering.value = "-updated_at";
    page.value = 1;
    pageSize.value = 20;
    activeNote.value = null;
    detailLoading.value = false;
    draft.value = createEmptyDraft();
    saving.value = false;
    autoSaving.value = false;
    autoSavePaused.value = false;
    autoSaveError.value = null;
    pendingRecoveryDraft.value = null;
    creating.value = false;
    deleting.value = false;
    lastSavedAt.value = null;
    conflictDialogVisible.value = false;
    conflictData.value = null;
    mobileTab.value = "list";
  }

  return {
    notes,
    total,
    listLoading,
    filterMode,
    selectedCategoryId,
    selectedTagId,
    includeChildren,
    ordering,
    page,
    pageSize,
    activeNote,
    detailLoading,
    draft,
    saving,
    autoSaving,
    autoSavePaused,
    autoSaveError,
    pendingRecoveryDraft,
    creating,
    deleting,
    lastSavedAt,
    conflictDialogVisible,
    conflictData,
    mobileTab,
    isDirty,
    canSave,
    wordCount,
    loadNotes,
    applyFilter,
    resetFilter,
    setOrdering,
    setIncludeChildren,
    setPage,
    setPageSize,
    confirmDiscardOrSave,
    selectNote,
    createNote,
    createNewNote,
    saveActiveNote,
    applyRecoveryDraft,
    dismissRecoveryDraft,
    flushLocalDraft,
    dismissConflict,
    resolveConflictUseServer,
    resolveConflictOverwrite,
    isFavoritePending,
    toggleFavorite,
    applyRestoredVersion,
    softDeleteNote,
    syncAfterCategoryDeleted,
    syncAfterTagMutated,
    resetState,
  };
});
