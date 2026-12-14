<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import {
  ArrowDown,
  ChatDotRound,
  Clock,
  Document,
  Key,
  Plus,
  Promotion,
  Refresh,
  RefreshRight,
  Setting,
  VideoPause,
  WarningFilled,
} from "@element-plus/icons-vue";
import { ElMessage } from "element-plus";
import { MdPreview } from "md-editor-v3";
import {
  AiApiError,
  askAiStream,
  getAiLogs,
  getAiStatus,
  isAbortError,
  submitAiFeedback,
  type AiChatHistoryMessage,
  type AiCitationItem,
  type AiConfigResponse,
  type AiFeedbackValue,
  type AiQueryLogItem,
  type AiScope,
  type AiScopeCategory,
  type AiStatusResponse,
  type AiTraceEvent,
} from "@/api/ai";
import { extractApiError, formatDateTime } from "@/api/notes";
import AiConfigDialog from "@/components/workbench/AiConfigDialog.vue";
import RagTracePanel from "@/components/workbench/RagTracePanel.vue";
import WorkbenchPageShell from "@/components/workbench/WorkbenchPageShell.vue";
import { useAppStore } from "@/stores/app";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

interface ChatMessage {
  localId: string;
  role: "user" | "assistant";
  content: string;
  renderedContent: string;
  status: "streaming" | "done" | "aborted" | "error";
  errorDetail?: string;
  logId?: number | null;
  scopeSummary?: string;
  trace?: AiTraceEvent | null;
  citations?: AiCitationItem[];
  latencyMs?: number;
  retrievalMs?: number;
  modelName?: string;
  feedback?: AiFeedbackValue;
  feedbackPending?: boolean;
}

interface CategoryFilterOption {
  id: number | "unclassified";
  name: string;
  children: CategoryFilterOption[];
}

const SKIPPED_CITATION_TAGS = new Set([
  "PRE",
  "CODE",
  "A",
  "BUTTON",
  "SCRIPT",
  "STYLE",
  "TEXTAREA",
  "SVG",
]);

const SKIPPED_CITATION_CLASSES = [
  "md-editor-katex-inline",
  "md-editor-katex-block",
  "md-editor-mermaid",
  "md-editor-echarts",
  "md-editor-code-head",
];

const SUGGESTED_PROMPTS = [
  "帮我总结最近笔记里的核心知识点",
  "我的笔记中关于关键概念有哪些常见对比？",
  "结合相关笔记梳理一个结构化的学习清单",
];

const router = useRouter();
const appStore = useAppStore();
const notesStore = useNotesStore();
const taxonomyStore = useTaxonomyStore();

// 服务配置状态
const statusLoading = ref(true);
const aiStatus = ref<AiStatusResponse | null>(null);
const statusLoadError = ref<string | null>(null);
const aiConfigDialogVisible = ref(false);

// 知识范围筛选状态（backend/apps/ai/serializers.py 已确认支持整数分类 ID、"unclassified" 与 null）
const selectedCategory = ref<AiScopeCategory>(null);
const includeChildren = ref(false);
const selectedTags = ref<number[]>([]);

const categoryFilterOptions = computed<CategoryFilterOption[]>(() => {
  const mapNodes = (
    nodes: typeof taxonomyStore.categoryTree,
  ): CategoryFilterOption[] =>
    nodes.map((node) => ({
      id: node.id,
      name: node.name,
      children: mapNodes(node.children),
    }));

  return [
    { id: "unclassified", name: "未分类", children: [] },
    ...mapNodes(taxonomyStore.categoryTree),
  ];
});

// 会话与流式生成状态
const questionInput = ref("");
const messages = ref<ChatMessage[]>([]);
const isStreaming = ref(false);
const autoFollowBottom = ref(true);
const messagesScrollRef = ref<HTMLElement | null>(null);
const openingNoteId = ref<number | null>(null);

// 历史记录抽屉状态
const historyDrawerVisible = ref(false);
const historyLoading = ref(false);
const historyError = ref<string | null>(null);
const historyLogs = ref<AiQueryLogItem[]>([]);
const historyTotal = ref(0);
const historyPage = ref(1);
const historyPageSize = 10;
const historyFeedbackPendingIds = ref<Set<number>>(new Set());

let localMsgSeq = 0;
let activeAbortController: AbortController | null = null;
let renderRafId: number | null = null;
let lastRenderFlushAt = 0;
let pendingStreamMsgLocalId: string | null = null;
let historyFetchSeq = 0;
let statusRequestSeq = 0;
let isUnmounted = false;

const isConfigured = computed<boolean | null>(() => {
  if (aiStatus.value !== null) {
    return aiStatus.value.configured;
  }
  if (appStore.aiStatus !== null) {
    return appStore.aiStatus.configured;
  }
  if (appStore.health !== null) {
    return appStore.health.ai_configured;
  }
  return null;
});

const aiSourceBadge = computed(() => {
  if (isConfigured.value === null) return null;
  const source = aiStatus.value?.source ?? appStore.aiStatus?.source;
  if (source === "user" && isConfigured.value) {
    return { full: "个人密钥已启用", short: "个人", cls: "is-user" };
  }
  if (source === "server" && isConfigured.value) {
    return { full: "系统配置", short: "系统", cls: "is-server" };
  }
  if (isConfigured.value) {
    return { full: "AI 已启用", short: "已启用", cls: "is-server" };
  }
  return { full: "无 AI 降级模式", short: "未配置", cls: "is-degraded" };
});

const hasScopeFilter = computed(
  () => selectedCategory.value !== null || includeChildren.value || selectedTags.value.length > 0,
);

const canSendQuestion = computed(
  () =>
    isConfigured.value === true &&
    !isStreaming.value &&
    questionInput.value.trim().length > 0 &&
    questionInput.value.trim().length <= 2000,
);

watch(selectedCategory, (nextCategory) => {
  if (typeof nextCategory !== "number" && includeChildren.value) {
    includeChildren.value = false;
  }
});

function createLocalId(): string {
  localMsgSeq += 1;
  return `ai-msg-${Date.now()}-${localMsgSeq}`;
}

function shouldSkipCitationElement(el: Element): boolean {
  if (SKIPPED_CITATION_TAGS.has(el.tagName.toUpperCase())) {
    return true;
  }
  for (const cls of SKIPPED_CITATION_CLASSES) {
    if (el.classList.contains(cls)) {
      return true;
    }
  }
  return false;
}

function hasSkippedCitationAncestor(node: Node, root: Node): boolean {
  let current: Node | null = node.parentNode;
  while (current && current !== root) {
    if (current.nodeType === Node.ELEMENT_NODE && shouldSkipCitationElement(current as Element)) {
      return true;
    }
    current = current.parentNode;
  }
  return false;
}

const DANGEROUS_HTML_TAGS = new Set([
  "SCRIPT",
  "IFRAME",
  "FRAME",
  "FRAMESET",
  "OBJECT",
  "EMBED",
  "APPLET",
  "BASE",
  "META",
  "LINK",
  "STYLE",
  "NOSCRIPT",
  "TEMPLATE",
]);

const URL_ATTR_NAMES = new Set([
  "href",
  "src",
  "xlink:href",
  "formaction",
  "action",
  "poster",
  "background",
]);

function isDangerousUri(rawValue: string): boolean {
  const normalized = rawValue.replace(/[\u0000-\u0020\u007f]+/g, "").toLowerCase();
  if (normalized.startsWith("javascript:") || normalized.startsWith("vbscript:")) {
    return true;
  }
  if (normalized.startsWith("data:")) {
    return !/^data:image\/(?:png|jpe?g|gif|webp|bmp|ico);base64,/.test(normalized);
  }
  return false;
}

function hasDangerousSrcset(rawValue: string): boolean {
  const candidates = rawValue.split(",");
  for (const candidate of candidates) {
    const urlPart = candidate.trim().split(/\s+/)[0] ?? "";
    if (urlPart && isDangerousUri(urlPart)) {
      return true;
    }
  }
  return false;
}

function isDangerousStyle(rawValue: string): boolean {
  const normalized = rawValue.replace(/[\u0000-\u0020\u007f]+/g, "").toLowerCase();
  return (
    normalized.includes("expression(") ||
    normalized.includes("javascript:") ||
    normalized.includes("vbscript:") ||
    normalized.includes("-moz-binding")
  );
}

function sanitizeDangerousDom(root: HTMLElement): void {
  const elements = root.querySelectorAll("*");
  for (const el of elements) {
    if (!el.isConnected) continue;
    if (DANGEROUS_HTML_TAGS.has(el.tagName.toUpperCase())) {
      el.remove();
      continue;
    }
    for (const attr of [...el.attributes]) {
      const attrName = attr.name.toLowerCase();
      if (attrName.startsWith("on")) {
        el.removeAttribute(attr.name);
        continue;
      }
      if (URL_ATTR_NAMES.has(attrName) && isDangerousUri(attr.value)) {
        el.removeAttribute(attr.name);
        continue;
      }
      if (attrName === "srcset" && hasDangerousSrcset(attr.value)) {
        el.removeAttribute(attr.name);
        continue;
      }
      if (attrName === "style" && isDangerousStyle(attr.value)) {
        el.removeAttribute(attr.name);
      }
    }
  }
}

/**
 * 扫描文本节点中成对闭合的 [[...]] 双链区间（支持嵌套与内部含空格/[n]）。
 */
function findWikiLinkRanges(text: string): Array<[number, number]> {
  const ranges: Array<[number, number]> = [];
  const openStack: number[] = [];
  let i = 0;

  while (i < text.length - 1) {
    if (text[i] === "[" && text[i + 1] === "[") {
      openStack.push(i);
      i += 2;
      continue;
    }
    if (text[i] === "]" && text[i + 1] === "]" && openStack.length > 0) {
      const start = openStack.pop()!;
      ranges.push([start, i + 2]);
      i += 2;
      continue;
    }
    i += 1;
  }

  return ranges;
}

/**
 * 安全解析 MdPreview 输出 HTML：先执行危险标签与事件/协议属性清洗做纵深防御，
 * 再在跳过代码块/公式/链接/按钮与 [[...]] 双链的前提下，
 * 将文本中的 [1] 角标替换为可点击按钮，全程采用 DOM API 防范 XSS。
 */
function sanitizeAiCitations(html: string): string {
  if (!html || (!html.includes("[") && !html.includes("<"))) {
    return html;
  }

  const doc = new DOMParser().parseFromString(html, "text/html");
  const root = doc.body;
  sanitizeDangerousDom(root);

  if (!html.includes("[")) {
    return root.innerHTML;
  }

  const walker = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT);

  const textNodes: Text[] = [];
  let currentNode = walker.nextNode();
  while (currentNode) {
    if (
      currentNode.nodeType === Node.TEXT_NODE &&
      currentNode.nodeValue &&
      currentNode.nodeValue.includes("[") &&
      !hasSkippedCitationAncestor(currentNode, root)
    ) {
      textNodes.push(currentNode as Text);
    }
    currentNode = walker.nextNode();
  }

  const citationPattern = /\[(\d{1,3})\]/g;

  for (const textNode of textNodes) {
    const raw = textNode.nodeValue ?? "";
    const wikiRanges = findWikiLinkRanges(raw);
    citationPattern.lastIndex = 0;

    let lastIndex = 0;
    let match: RegExpExecArray | null;
    let hasReplacement = false;
    const fragment = doc.createDocumentFragment();

    while ((match = citationPattern.exec(raw)) !== null) {
      const matchStart = match.index;
      const matchEnd = matchStart + match[0].length;
      const prevChar = matchStart > 0 ? raw[matchStart - 1] : "";
      const nextChar = raw[matchEnd] ?? "";
      // 跳过 [[...]] 双链内部任意位置的 [n] 以及紧邻方括号的标记
      const insideWikiLink = wikiRanges.some(
        ([rangeStart, rangeEnd]) => matchStart < rangeEnd && matchEnd > rangeStart,
      );
      if (insideWikiLink || prevChar === "[" || nextChar === "]") {
        continue;
      }

      const citationIndex = Number(match[1]);
      if (!Number.isSafeInteger(citationIndex) || citationIndex <= 0) {
        continue;
      }

      hasReplacement = true;
      if (matchStart > lastIndex) {
        fragment.appendChild(doc.createTextNode(raw.slice(lastIndex, matchStart)));
      }

      const button = doc.createElement("button");
      button.type = "button";
      button.className = "ai-citation-badge";
      button.setAttribute("data-citation-index", String(citationIndex));
      button.setAttribute("title", `查看并跳转到引用 [${citationIndex}] 对应笔记`);
      button.textContent = match[0];
      fragment.appendChild(button);

      lastIndex = matchEnd;
    }

    if (!hasReplacement) {
      continue;
    }

    if (lastIndex < raw.length) {
      fragment.appendChild(doc.createTextNode(raw.slice(lastIndex)));
    }

    textNode.parentNode?.replaceChild(fragment, textNode);
  }

  return root.innerHTML;
}

function buildCurrentScopeSummary(): string {
  const parts: string[] = [];
  if (selectedCategory.value === "unclassified") {
    parts.push("分类：未分类");
  } else if (typeof selectedCategory.value === "number") {
    const name = taxonomyStore.getCategoryName(selectedCategory.value);
    parts.push(`分类：${name}${includeChildren.value ? "（含子分类）" : ""}`);
  }
  if (selectedTags.value.length > 0) {
    const names = selectedTags.value.map(
      (id) => taxonomyStore.tagMap.get(id)?.name ?? `标签 #${id}`,
    );
    parts.push(`标签：${names.join("、")}`);
  }
  return parts.join(" · ");
}

function buildHistoryForRequest(): AiChatHistoryMessage[] {
  const paired: AiChatHistoryMessage[] = [];
  let pendingUser: AiChatHistoryMessage | null = null;

  for (const msg of messages.value) {
    const trimmed = msg.content.trim();
    if (msg.role === "user") {
      pendingUser = trimmed ? { role: "user", content: trimmed } : null;
      continue;
    }
    if (msg.role === "assistant" && msg.status === "done" && trimmed) {
      if (pendingUser) {
        paired.push(pendingUser);
        pendingUser = null;
      }
      paired.push({ role: "assistant", content: trimmed });
    } else {
      pendingUser = null;
    }
  }

  return paired.slice(-20);
}

function cancelScheduledRender(targetLocalId?: string) {
  if (targetLocalId && pendingStreamMsgLocalId !== targetLocalId) {
    return;
  }
  if (renderRafId !== null) {
    cancelAnimationFrame(renderRafId);
    renderRafId = null;
  }
  pendingStreamMsgLocalId = null;
}

function flushStreamMessageRender(localId: string, forceScroll = false) {
  const target = messages.value.find((m) => m.localId === localId);
  if (!target) return;
  target.renderedContent = target.content;
  lastRenderFlushAt = performance.now();
  if (forceScroll || autoFollowBottom.value) {
    void scrollToBottom(false);
  }
}

function scheduleStreamRender(localId: string) {
  pendingStreamMsgLocalId = localId;
  if (renderRafId !== null) return;

  const tick = () => {
    renderRafId = null;
    const now = performance.now();
    if (now - lastRenderFlushAt < 48) {
      renderRafId = requestAnimationFrame(tick);
      return;
    }
    const id = pendingStreamMsgLocalId;
    pendingStreamMsgLocalId = null;
    if (id) {
      flushStreamMessageRender(id);
    }
  };

  renderRafId = requestAnimationFrame(tick);
}

async function scrollToBottom(smooth = true) {
  await nextTick();
  const el = messagesScrollRef.value;
  if (!el) return;
  el.scrollTo({
    top: el.scrollHeight,
    behavior: smooth ? "smooth" : "auto",
  });
}

function handleMessagesScroll() {
  const el = messagesScrollRef.value;
  if (!el) return;
  const distanceToBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
  autoFollowBottom.value = distanceToBottom <= 72;
}

function handleJumpToBottom() {
  autoFollowBottom.value = true;
  void scrollToBottom(true);
}

async function loadStatus() {
  const seq = ++statusRequestSeq;
  statusLoading.value = true;
  statusLoadError.value = null;
  try {
    const [statusRes] = await Promise.all([
      getAiStatus(),
      appStore.loadHealth(),
    ]);
    if (isUnmounted || seq !== statusRequestSeq) return;
    aiStatus.value = statusRes;
    appStore.aiStatus = statusRes;
  } catch (err: unknown) {
    if (isUnmounted || seq !== statusRequestSeq) return;
    statusLoadError.value = extractApiError(err, "获取 AI 服务状态失败，请稍后重试");
  } finally {
    if (!isUnmounted && seq === statusRequestSeq) {
      statusLoading.value = false;
    }
  }
}

watch(
  () => appStore.aiStatus,
  (next) => {
    if (next) {
      aiStatus.value = next;
      statusLoadError.value = null;
      statusLoading.value = false;
      if (!next.configured && isStreaming.value) {
        abortActiveStream();
      }
    } else if (aiStatus.value !== null) {
      aiStatus.value = null;
      if (isStreaming.value) {
        abortActiveStream();
      }
    }
  },
  { immediate: true },
);

async function handleAiConfigSaved(updated: AiConfigResponse) {
  if (!updated.effective_configured && isStreaming.value) {
    abortActiveStream();
  }
  await loadStatus();
}

function handleResetScope() {
  selectedCategory.value = null;
  includeChildren.value = false;
  selectedTags.value = [];
}

function abortActiveStream() {
  if (activeAbortController) {
    activeAbortController.abort();
    activeAbortController = null;
  }
  isStreaming.value = false;
}

function handleNewConversation() {
  abortActiveStream();
  cancelScheduledRender();
  isStreaming.value = false;
  messages.value = [];
  autoFollowBottom.value = true;
}

function applySuggestedPrompt(prompt: string) {
  questionInput.value = prompt;
}

async function handleSendQuestion() {
  if (isConfigured.value !== true || isStreaming.value) return;
  const trimmedQuestion = questionInput.value.trim();
  if (!trimmedQuestion) return;
  if (trimmedQuestion.length > 2000) {
    ElMessage.warning("问题长度不能超过 2000 字");
    return;
  }

  const history = buildHistoryForRequest();
  const scopeCategory = selectedCategory.value;
  const scopeIncludeChildren = typeof scopeCategory === "number" ? includeChildren.value : false;
  const scopeTags = [...selectedTags.value];
  const scopeSummary = buildCurrentScopeSummary();

  const userMsg: ChatMessage = {
    localId: createLocalId(),
    role: "user",
    content: trimmedQuestion,
    renderedContent: trimmedQuestion,
    status: "done",
    scopeSummary,
  };

  const assistantLocalId = createLocalId();
  const assistantMsg: ChatMessage = {
    localId: assistantLocalId,
    role: "assistant",
    content: "",
    renderedContent: "",
    status: "streaming",
    trace: null,
    citations: [],
    feedback: 0,
  };

  questionInput.value = "";
  messages.value.push(userMsg, assistantMsg);
  autoFollowBottom.value = true;

  const controller = new AbortController();
  activeAbortController = controller;
  isStreaming.value = true;

  const getAssistantTarget = () => messages.value.find((m) => m.localId === assistantLocalId);

  try {
    await scrollToBottom(true);
    if (controller.signal.aborted || activeAbortController !== controller) {
      const target = getAssistantTarget();
      if (target && target.status === "streaming") {
        target.renderedContent = target.content;
        target.status = "aborted";
      }
      return;
    }

    await askAiStream(
      {
        question: trimmedQuestion,
        history,
        category: scopeCategory,
        include_children: scopeIncludeChildren,
        tags: scopeTags,
        top_k: 5,
        stream: true,
      },
      {
        onTrace: (tracePayload) => {
          if (controller.signal.aborted || activeAbortController !== controller) return;
          const target = getAssistantTarget();
          if (!target) return;
          target.trace = tracePayload;
          target.retrievalMs = tracePayload.retrieval_ms;
          if (autoFollowBottom.value) {
            void scrollToBottom(false);
          }
        },
        onDelta: (deltaPayload) => {
          if (controller.signal.aborted || activeAbortController !== controller) return;
          const target = getAssistantTarget();
          if (!target || !deltaPayload.content) return;
          target.content += deltaPayload.content;
          scheduleStreamRender(assistantLocalId);
        },
        onDone: (donePayload) => {
          if (controller.signal.aborted || activeAbortController !== controller) return;
          cancelScheduledRender(assistantLocalId);
          const target = getAssistantTarget();
          if (!target) return;
          if (donePayload.answer && donePayload.answer.length > 0) {
            target.content = donePayload.answer;
          }
          target.renderedContent = target.content;
          target.status = "done";
          target.logId = donePayload.log_id;
          target.citations = donePayload.citations ?? [];
          target.latencyMs = donePayload.latency_ms;
          target.retrievalMs = donePayload.retrieval_ms;
          target.modelName = donePayload.model_name;
          target.feedback = 0;
          if (autoFollowBottom.value) {
            void scrollToBottom(false);
          }
        },
        onError: (errPayload) => {
          if (controller.signal.aborted || activeAbortController !== controller) return;
          cancelScheduledRender(assistantLocalId);
          const target = getAssistantTarget();
          if (!target) return;
          target.renderedContent = target.content;
          target.status = "error";
          target.errorDetail = errPayload.detail || "AI 服务暂时无法生成回答，请稍后重试";
        },
      },
      controller.signal,
    );

    // 若流正常结束但未收到 done/error（例如连接意外提前关闭），收敛状态
    const finalTarget = getAssistantTarget();
    if (finalTarget && finalTarget.status === "streaming") {
      cancelScheduledRender(assistantLocalId);
      finalTarget.renderedContent = finalTarget.content;
      finalTarget.status = finalTarget.content.trim() ? "done" : "error";
      if (finalTarget.status === "error") {
        finalTarget.errorDetail = "连接已关闭，未能收到完整回答";
      }
    }
  } catch (err: unknown) {
    cancelScheduledRender(assistantLocalId);
    const target = getAssistantTarget();
    if (isAbortError(err)) {
      if (target) {
        target.renderedContent = target.content;
        target.status = "aborted";
      }
    } else if (err instanceof AiApiError && err.code === "ai_not_configured") {
      if (target) {
        target.status = "error";
        target.errorDetail = err.message;
      }
      await loadStatus();
    } else {
      const msg =
        err instanceof AiApiError ? err.message : extractApiError(err, "发送提问失败，请稍后重试");
      if (target) {
        target.renderedContent = target.content;
        target.status = "error";
        target.errorDetail = msg;
      }
    }
  } finally {
    if (activeAbortController === controller) {
      activeAbortController = null;
      isStreaming.value = false;
    }
  }
}

function handleInputKeydown(e: KeyboardEvent | Event) {
  if (!(e instanceof KeyboardEvent)) return;
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing && e.keyCode !== 229) {
    e.preventDefault();
    void handleSendQuestion();
  }
}

function getUniqueSourceCitations(
  citations?: AiCitationItem[],
  trace?: AiTraceEvent | null,
): AiCitationItem[] {
  const list: AiCitationItem[] = [];
  const seenNoteIds = new Set<number>();

  if (citations && citations.length > 0) {
    for (const c of citations) {
      if (seenNoteIds.has(c.note_id)) continue;
      seenNoteIds.add(c.note_id);
      list.push(c);
    }
    return list;
  }

  if (trace?.chunks && trace.chunks.length > 0) {
    for (const ch of trace.chunks) {
      if (seenNoteIds.has(ch.note_id)) continue;
      seenNoteIds.add(ch.note_id);
      list.push({
        index: ch.citation_index,
        note_id: ch.note_id,
        note_title: ch.note_title,
        section_path: ch.section_path,
      });
    }
  }
  return list;
}

function resolveCitationNoteId(
  citationIndex: number,
  citations?: AiCitationItem[],
  trace?: AiTraceEvent | null,
): number | null {
  const fromCitations = citations?.find((c) => c.index === citationIndex);
  if (fromCitations) {
    return fromCitations.note_id;
  }
  const fromChunks = trace?.chunks.find((c) => c.citation_index === citationIndex);
  if (fromChunks) {
    return fromChunks.note_id;
  }
  return null;
}

async function openCitedNote(noteId: number) {
  if (!Number.isSafeInteger(noteId) || noteId <= 0) return;
  if (openingNoteId.value !== null) return;

  openingNoteId.value = noteId;
  try {
    const ok = await notesStore.selectNote(noteId);
    if (!ok) return;
    notesStore.mobileTab = "editor";
    historyDrawerVisible.value = false;
    await router.push("/");
  } finally {
    openingNoteId.value = null;
  }
}

function handleAnswerAreaClick(
  e: MouseEvent,
  citations?: AiCitationItem[],
  trace?: AiTraceEvent | null,
) {
  const target = (e.target as HTMLElement | null)?.closest<HTMLButtonElement>(
    "button.ai-citation-badge",
  );
  if (!target || !target.closest(".md-editor-preview")) return;

  const idx = Number(target.dataset.citationIndex);
  if (!Number.isSafeInteger(idx) || idx <= 0) return;

  e.preventDefault();
  e.stopPropagation();

  const noteId = resolveCitationNoteId(idx, citations, trace);
  if (noteId === null) {
    ElMessage.info(`未找到引用 [${idx}] 对应的笔记来源`);
    return;
  }
  void openCitedNote(noteId);
}

function syncFeedbackState(logId: number, feedback: AiFeedbackValue) {
  for (const msg of messages.value) {
    if (msg.logId === logId) {
      msg.feedback = feedback;
    }
  }
  for (const item of historyLogs.value) {
    if (item.id === logId) {
      item.feedback = feedback;
    }
  }
}

async function handleToggleMessageFeedback(msg: ChatMessage, desired: 1 | -1) {
  const logId = msg.logId;
  if (!logId || msg.feedbackPending) return;

  const nextFeedback: AiFeedbackValue = msg.feedback === desired ? 0 : desired;
  msg.feedbackPending = true;
  try {
    const res = await submitAiFeedback(logId, nextFeedback);
    syncFeedbackState(logId, res.feedback);
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "提交反馈失败"));
  } finally {
    msg.feedbackPending = false;
  }
}

async function handleToggleHistoryFeedback(item: AiQueryLogItem, desired: 1 | -1) {
  if (historyFeedbackPendingIds.value.has(item.id)) return;
  const nextFeedback: AiFeedbackValue = item.feedback === desired ? 0 : desired;
  historyFeedbackPendingIds.value = new Set([...historyFeedbackPendingIds.value, item.id]);
  try {
    const res = await submitAiFeedback(item.id, nextFeedback);
    syncFeedbackState(item.id, res.feedback);
  } catch (err: unknown) {
    ElMessage.error(extractApiError(err, "提交反馈失败"));
  } finally {
    const next = new Set(historyFeedbackPendingIds.value);
    next.delete(item.id);
    historyFeedbackPendingIds.value = next;
  }
}

async function loadHistoryLogs(targetPage = historyPage.value) {
  const seq = ++historyFetchSeq;
  historyLoading.value = true;
  historyError.value = null;
  try {
    const res = await getAiLogs({
      page: targetPage,
      page_size: historyPageSize,
    });
    if (seq !== historyFetchSeq) return;
    historyLogs.value = res.results;
    historyTotal.value = res.count;
    historyPage.value = targetPage;
  } catch (err: unknown) {
    if (seq !== historyFetchSeq) return;
    historyError.value = extractApiError(err, "加载历史问答记录失败");
  } finally {
    if (seq === historyFetchSeq) {
      historyLoading.value = false;
    }
  }
}

function handleOpenHistoryDrawer() {
  historyDrawerVisible.value = true;
  void loadHistoryLogs(1);
}

function handleHistoryPageChange(nextPage: number) {
  void loadHistoryLogs(Math.max(1, nextPage));
}

function buildTraceFromLog(item: AiQueryLogItem): AiTraceEvent {
  return {
    retrieval_ms: item.retrieval_ms ?? 0,
    scope: item.scope_json ?? {
      category: null,
      include_children: false,
      tags: [],
      top_k: 5,
    },
    chunks: item.retrieved_chunks ?? [],
  };
}

function formatScopeLabel(scope?: AiScope | null): string {
  if (!scope) return "全库检索";
  const parts: string[] = [];
  if (typeof scope.category === "number") {
    const catName = taxonomyStore.getCategoryName(scope.category);
    parts.push(`${catName}${scope.include_children ? "（含子分类）" : ""}`);
  } else if (scope.category === "unclassified") {
    parts.push("未分类");
  }
  if (Array.isArray(scope.tags) && scope.tags.length > 0) {
    const tagNames = scope.tags.map((id) => taxonomyStore.tagMap.get(id)?.name ?? `#${id}`);
    parts.push(`标签: ${tagNames.join("、")}`);
  }
  return parts.length > 0 ? parts.join(" · ") : "全库检索";
}

onMounted(() => {
  void loadStatus();
});

onUnmounted(() => {
  isUnmounted = true;
  statusRequestSeq += 1;
  abortActiveStream();
  cancelScheduledRender();
  historyFetchSeq += 1;
});
</script>

<template>
  <WorkbenchPageShell page-title="AI 问答">
    <template #topbar-actions>
      <div class="topbar-actions-inner">
        <span
          v-if="aiSourceBadge"
          class="ai-status-pill"
          :class="aiSourceBadge.cls"
          :title="aiSourceBadge.full"
        >
          <span class="pill-text-full">{{ aiSourceBadge.full }}</span>
          <span class="pill-text-short">{{ aiSourceBadge.short }}</span>
        </span>

        <el-button
          size="small"
          plain
          :icon="Setting"
          class="topbar-pill-btn topbar-settings-btn"
          title="AI 设置"
          aria-label="AI 设置"
          @click="aiConfigDialogVisible = true"
        >
          <span class="topbar-btn-label">AI 设置</span>
        </el-button>

        <template v-if="isConfigured === true">
          <el-button
            size="small"
            plain
            :icon="Clock"
            class="topbar-pill-btn topbar-history-btn"
            title="历史记录"
            @click="handleOpenHistoryDrawer"
          >
            <span class="topbar-btn-label">历史记录</span>
          </el-button>
          <el-button
            size="small"
            type="primary"
            plain
            :icon="Plus"
            class="topbar-pill-btn topbar-new-btn"
            @click="handleNewConversation"
          >
            <span class="topbar-btn-label-full">开启新对话</span>
            <span class="topbar-btn-label-short">新对话</span>
          </el-button>
        </template>
      </div>
    </template>

    <template #default="{ isMobile }">
      <div class="ai-page-container">
        <!-- 初始状态检测骨架 -->
        <div v-if="statusLoading && isConfigured === null" class="ai-skeleton-wrap">
          <div class="ai-skeleton-card">
            <el-skeleton :rows="5" animated />
          </div>
        </div>

        <!-- 状态接口异常时的温和提示 -->
        <div v-else-if="statusLoadError && isConfigured === null" class="ai-degraded-wrap">
          <div class="ai-degraded-card">
            <el-icon class="degraded-icon is-warn"><WarningFilled /></el-icon>
            <h2 class="degraded-title">暂时无法检测 AI 服务状态</h2>
            <p class="degraded-desc">{{ statusLoadError }}</p>
            <div class="degraded-actions">
              <el-button plain @click="router.push('/')">返回工作台</el-button>
              <el-button type="primary" :icon="Refresh" :loading="statusLoading" @click="loadStatus">
                刷新检测
              </el-button>
            </div>
          </div>
        </div>

        <!-- 无 Key 优雅降级引导卡片 -->
        <div v-else-if="isConfigured === false" class="ai-degraded-wrap">
          <div class="ai-degraded-card">
            <el-icon class="degraded-icon"><ChatDotRound /></el-icon>
            <h2 class="degraded-title">AI 问答服务未配置</h2>
            <p class="degraded-desc">
              {{
                aiStatus?.message ||
                "服务端尚未配置 LLM_API_KEY，当前处于无 AI 降级模式。基础笔记编辑、全文搜索、知识图谱与导入导出功能均可正常使用。"
              }}
            </p>

            <div v-if="aiStatus?.index_stats" class="degraded-stats-row">
              <span class="stat-chip">活跃笔记 {{ aiStatus.index_stats.total }} 篇</span>
              <span class="stat-chip is-success">已索引 {{ aiStatus.index_stats.completed }}</span>
              <span class="stat-chip">待处理 {{ aiStatus.index_stats.pending }}</span>
              <span v-if="aiStatus.index_stats.failed > 0" class="stat-chip is-danger">
                失败 {{ aiStatus.index_stats.failed }}
              </span>
            </div>

            <p class="degraded-hint">
              你可以点击下方「配置 API 密钥」填写个人密钥（加密存储并立即生效），或在后端环境配置全局
              <code>LLM_API_KEY</code>、<code>LLM_MODEL</code> 与
              <code>EMBEDDING_MODEL</code> 后刷新检测。
            </p>

            <div class="degraded-actions">
              <el-button
                type="primary"
                :icon="Key"
                @click="aiConfigDialogVisible = true"
              >
                配置 API 密钥
              </el-button>
              <el-button plain :icon="Refresh" :loading="statusLoading" @click="loadStatus">
                刷新检测
              </el-button>
              <el-button plain @click="router.push('/')">返回工作台</el-button>
            </div>
          </div>
        </div>

        <!-- 已配置 AI：三段式对话工作台 -->
        <template v-else>
          <!-- 1. 顶部知识范围筛选栏 -->
          <section class="ai-scope-bar" aria-label="知识检索范围">
            <div class="scope-control">
              <span class="scope-label">分类</span>
              <el-tree-select
                v-model="selectedCategory"
                :data="categoryFilterOptions"
                node-key="id"
                :props="{ label: 'name', children: 'children' }"
                :check-strictly="true"
                :render-after-expand="false"
                clearable
                :value-on-clear="null"
                placeholder="全部分类（不限）"
                class="scope-select category-select"
              />
            </div>

            <div v-if="typeof selectedCategory === 'number'" class="scope-control scope-switch-wrap">
              <el-switch
                v-model="includeChildren"
                size="small"
                active-text="含子分类"
              />
            </div>

            <div class="scope-control scope-tags-control">
              <span class="scope-label">标签</span>
              <el-select
                v-model="selectedTags"
                multiple
                clearable
                filterable
                collapse-tags
                collapse-tags-tooltip
                placeholder="全部标签"
                class="scope-select tag-select"
              >
                <el-option
                  v-for="tag in taxonomyStore.tags"
                  :key="tag.id"
                  :label="tag.name"
                  :value="tag.id"
                >
                  <span class="tag-option-row">
                    <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
                    <span>{{ tag.name }}</span>
                  </span>
                </el-option>
              </el-select>
            </div>

            <el-button
              v-if="hasScopeFilter"
              link
              type="primary"
              size="small"
              :icon="RefreshRight"
              class="scope-reset-btn"
              @click="handleResetScope"
            >
              重置范围
            </el-button>
          </section>

          <!-- 2. 中间独立滚动对话流 -->
          <div
            ref="messagesScrollRef"
            class="ai-messages-scroll"
            @scroll="handleMessagesScroll"
          >
            <!-- 初始欢迎引导 -->
            <div v-if="messages.length === 0" class="ai-welcome-card">
              <div class="welcome-badge">
                <el-icon><ChatDotRound /></el-icon>
                <span>混合检索 RAG 助手</span>
              </div>
              <h2 class="welcome-title">向你的个人知识库提问</h2>
              <p class="welcome-desc">
                基于向量语义与中英文 BM25 混合检索（RRF 融合），结合你指定的分类与标签范围生成带出处引用的回答，支持最多 10 轮连续追问。
              </p>

              <div v-if="aiStatus?.index_stats" class="welcome-stats">
                <span>知识库共 {{ aiStatus.index_stats.total }} 篇活跃笔记</span>
                <span>已索引 {{ aiStatus.index_stats.completed }} 篇</span>
                <template v-if="aiStatus.llm_model">
                  <span>模型 {{ aiStatus.llm_model }}</span>
                </template>
              </div>

              <div class="welcome-prompts">
                <button
                  v-for="prompt in SUGGESTED_PROMPTS"
                  :key="prompt"
                  type="button"
                  class="prompt-chip"
                  @click="applySuggestedPrompt(prompt)"
                >
                  {{ prompt }}
                </button>
              </div>
            </div>

            <!-- 对话消息列表 -->
            <div v-else class="ai-message-list">
              <div
                v-for="msg in messages"
                :key="msg.localId"
                class="chat-row"
                :class="msg.role === 'user' ? 'is-user' : 'is-assistant'"
              >
                <!-- 用户消息气泡 -->
                <div v-if="msg.role === 'user'" class="user-bubble-wrap">
                  <div v-if="msg.scopeSummary" class="user-scope-tag">
                    {{ msg.scopeSummary }}
                  </div>
                  <div class="user-bubble">{{ msg.content }}</div>
                </div>

                <!-- 助手回答卡片 -->
                <div v-else class="assistant-card">
                  <!-- 流式等待首字阶段 -->
                  <div
                    v-if="msg.status === 'streaming' && !msg.renderedContent"
                    class="assistant-thinking"
                  >
                    <span class="thinking-dot" />
                    <span>
                      {{ msg.trace ? "已检索到参考片段，正在组织回答..." : "正在检索知识库并思考..." }}
                    </span>
                  </div>

                  <!-- Markdown 回答正文与可点击引用角标 -->
                  <div
                    v-if="msg.renderedContent"
                    class="assistant-markdown-wrap"
                    @click="handleAnswerAreaClick($event, msg.citations, msg.trace)"
                  >
                    <MdPreview
                      :id="msg.localId"
                      :model-value="msg.renderedContent"
                      theme="light"
                      preview-theme="github"
                      :no-mermaid="true"
                      :no-echarts="true"
                      :code-style-reverse="false"
                      :show-code-row-number="false"
                      :sanitize="sanitizeAiCitations"
                      class="ai-md-preview"
                    />
                  </div>

                  <!-- 中止或异常状态轻提示 -->
                  <div v-if="msg.status === 'aborted'" class="msg-state-note is-muted">
                    已停止生成
                  </div>
                  <div v-else-if="msg.status === 'error'" class="msg-state-note is-error">
                    <el-icon><WarningFilled /></el-icon>
                    <span>{{ msg.errorDetail || "生成回答时出现异常" }}</span>
                  </div>

                  <!-- 参考来源快捷跳转条 -->
                  <div
                    v-if="getUniqueSourceCitations(msg.citations, msg.trace).length > 0"
                    class="citations-bar"
                  >
                    <span class="citations-label">参考来源：</span>
                    <button
                      v-for="cite in getUniqueSourceCitations(msg.citations, msg.trace)"
                      :key="`${msg.localId}-cite-${cite.note_id}`"
                      type="button"
                      class="citation-source-chip"
                      :disabled="openingNoteId === cite.note_id"
                      :title="`打开笔记「${cite.note_title || '无标题笔记'}」`"
                      @click="openCitedNote(cite.note_id)"
                    >
                      <span class="cite-index">[{{ cite.index }}]</span>
                      <el-icon class="cite-icon"><Document /></el-icon>
                      <span class="cite-title">{{ cite.note_title || "无标题笔记" }}</span>
                    </button>
                  </div>

                  <!-- 可折叠检索过程面板 -->
                  <RagTracePanel
                    v-if="msg.trace"
                    :trace="msg.trace"
                    :streaming="msg.status === 'streaming'"
                    @open-note="openCitedNote"
                  />

                  <!-- 完成态元信息与赞/踩反馈 -->
                  <div
                    v-if="msg.status === 'done' && msg.logId"
                    class="assistant-footer"
                  >
                    <div class="assistant-meta">
                      <span v-if="msg.modelName">{{ msg.modelName }}</span>
                      <span v-if="typeof msg.latencyMs === 'number'">
                        总耗时 {{ msg.latencyMs }} ms
                      </span>
                    </div>

                    <div class="feedback-actions">
                      <button
                        type="button"
                        class="feedback-btn"
                        :class="{ 'is-active-up': msg.feedback === 1 }"
                        :disabled="Boolean(msg.feedbackPending)"
                        title="有帮助"
                        aria-label="赞"
                        @click="handleToggleMessageFeedback(msg, 1)"
                      >
                        <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                          <path d="M7 10v12" />
                          <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
                        </svg>
                        <span>赞</span>
                      </button>

                      <button
                        type="button"
                        class="feedback-btn"
                        :class="{ 'is-active-down': msg.feedback === -1 }"
                        :disabled="Boolean(msg.feedbackPending)"
                        title="待改进"
                        aria-label="踩"
                        @click="handleToggleMessageFeedback(msg, -1)"
                      >
                        <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                          <path d="M17 14V2" />
                          <path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
                        </svg>
                        <span>踩</span>
                      </button>
                    </div>
                  </div>
                </div>
              </div>
            </div>
          </div>

          <!-- 3. 底部提问输入区与回到底部浮钮 -->
          <div class="ai-composer-wrap">
            <button
              v-if="!autoFollowBottom && messages.length > 0"
              type="button"
              class="jump-bottom-pill"
              @click="handleJumpToBottom"
            >
              <el-icon><ArrowDown /></el-icon>
              <span>回到底部</span>
            </button>

            <div class="ai-composer-card">
              <el-input
                v-model="questionInput"
                type="textarea"
                :autosize="{ minRows: 1, maxRows: 4 }"
                maxlength="2000"
                show-word-limit
                resize="none"
                placeholder="输入你的问题（Enter 发送，Shift + Enter 换行）..."
                class="composer-textarea"
                @keydown="handleInputKeydown"
              />

              <div class="composer-actions">
                <span v-if="!isMobile" class="composer-tip">
                  支持多轮追问，点击回答中的 [1] 角标可直达原笔记
                </span>

                <el-button
                  v-if="isStreaming"
                  type="danger"
                  plain
                  :icon="VideoPause"
                  class="composer-action-btn"
                  @click="abortActiveStream"
                >
                  停止生成
                </el-button>

                <el-button
                  v-else
                  type="primary"
                  :icon="Promotion"
                  :disabled="!canSendQuestion"
                  class="composer-action-btn"
                  @click="handleSendQuestion"
                >
                  发送
                </el-button>
              </div>
            </div>
          </div>
        </template>
      </div>

      <!-- 历史问答记录抽屉 -->
      <el-drawer
        v-model="historyDrawerVisible"
        title="历史问答记录"
        :size="isMobile ? '100%' : '560px'"
        destroy-on-close
      >
        <div class="history-drawer-shell">
          <div class="history-drawer-toolbar">
            <span class="history-count-text">共 {{ historyTotal }} 条记录</span>
            <el-button
              size="small"
              plain
              :icon="Refresh"
              :loading="historyLoading"
              @click="loadHistoryLogs(historyPage)"
            >
              刷新
            </el-button>
          </div>

          <div class="history-drawer-body">
            <div v-if="historyLoading && historyLogs.length === 0" class="history-state-box">
              <el-skeleton :rows="6" animated />
            </div>

            <div v-else-if="historyError" class="history-empty-box">
              <p class="history-empty-title">加载失败</p>
              <p class="history-empty-desc">{{ historyError }}</p>
              <el-button size="small" type="primary" plain @click="loadHistoryLogs(historyPage)">
                重试
              </el-button>
            </div>

            <div v-else-if="historyLogs.length === 0" class="history-empty-box">
              <p class="history-empty-title">暂无历史问答记录</p>
              <p class="history-empty-desc">发起提问后，检索上下文与回答会自动保存于此。</p>
            </div>

            <div v-else class="history-log-list">
              <article
                v-for="item in historyLogs"
                :key="item.id"
                class="history-log-card"
              >
                <div class="history-log-header">
                  <span class="history-log-time">{{ formatDateTime(item.created_at) }}</span>
                  <div class="history-log-badges">
                    <span class="history-meta-pill">{{ formatScopeLabel(item.scope_json) }}</span>
                    <span v-if="item.model_name" class="history-meta-pill">{{ item.model_name }}</span>
                  </div>
                </div>

                <h3 class="history-question">{{ item.question }}</h3>

                <div
                  class="history-answer-wrap"
                  @click="handleAnswerAreaClick($event, item.citations, buildTraceFromLog(item))"
                >
                  <MdPreview
                    :id="`history-log-${item.id}`"
                    :model-value="item.answer || ''"
                    theme="light"
                    preview-theme="github"
                    :no-mermaid="true"
                    :no-echarts="true"
                    :code-style-reverse="false"
                    :show-code-row-number="false"
                    :sanitize="sanitizeAiCitations"
                    class="ai-md-preview"
                  />
                </div>

                <div
                  v-if="getUniqueSourceCitations(item.citations, buildTraceFromLog(item)).length > 0"
                  class="citations-bar"
                >
                  <span class="citations-label">参考来源：</span>
                  <button
                    v-for="cite in getUniqueSourceCitations(item.citations, buildTraceFromLog(item))"
                    :key="`hist-${item.id}-cite-${cite.note_id}`"
                    type="button"
                    class="citation-source-chip"
                    :disabled="openingNoteId === cite.note_id"
                    @click="openCitedNote(cite.note_id)"
                  >
                    <span class="cite-index">[{{ cite.index }}]</span>
                    <el-icon class="cite-icon"><Document /></el-icon>
                    <span class="cite-title">{{ cite.note_title || "无标题笔记" }}</span>
                  </button>
                </div>

                <RagTracePanel
                  :trace="buildTraceFromLog(item)"
                  @open-note="openCitedNote"
                />

                <div class="assistant-footer">
                  <div class="assistant-meta">
                    <span>检索 {{ item.retrieval_ms }} ms</span>
                    <span>总耗时 {{ item.latency_ms }} ms</span>
                  </div>

                  <div class="feedback-actions">
                    <button
                      type="button"
                      class="feedback-btn"
                      :class="{ 'is-active-up': item.feedback === 1 }"
                      :disabled="historyFeedbackPendingIds.has(item.id)"
                      title="有帮助"
                      aria-label="赞"
                      @click="handleToggleHistoryFeedback(item, 1)"
                    >
                      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <path d="M7 10v12" />
                        <path d="M15 5.88 14 10h5.83a2 2 0 0 1 1.92 2.56l-2.33 8A2 2 0 0 1 17.5 22H4a2 2 0 0 1-2-2v-8a2 2 0 0 1 2-2h2.76a2 2 0 0 0 1.79-1.11L12 2a3.13 3.13 0 0 1 3 3.88Z" />
                      </svg>
                      <span>赞</span>
                    </button>

                    <button
                      type="button"
                      class="feedback-btn"
                      :class="{ 'is-active-down': item.feedback === -1 }"
                      :disabled="historyFeedbackPendingIds.has(item.id)"
                      title="待改进"
                      aria-label="踩"
                      @click="handleToggleHistoryFeedback(item, -1)"
                    >
                      <svg viewBox="0 0 24 24" width="14" height="14" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">
                        <path d="M17 14V2" />
                        <path d="M9 18.12 10 14H4.17a2 2 0 0 1-1.92-2.56l2.33-8A2 2 0 0 1 6.5 2H20a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2h-2.76a2 2 0 0 0-1.79 1.11L12 22a3.13 3.13 0 0 1-3-3.88Z" />
                      </svg>
                      <span>踩</span>
                    </button>
                  </div>
                </div>
              </article>
            </div>
          </div>

          <div v-if="historyTotal > 0" class="history-pagination">
            <el-pagination
              :current-page="historyPage"
              :page-size="historyPageSize"
              :total="historyTotal"
              :pager-count="isMobile ? 5 : 7"
              layout="prev, pager, next"
              @current-change="handleHistoryPageChange"
            />
          </div>
        </div>
      </el-drawer>

      <AiConfigDialog
        v-model:visible="aiConfigDialogVisible"
        @saved="handleAiConfigSaved"
      />
    </template>
  </WorkbenchPageShell>
</template>

<style scoped>
.topbar-actions-inner {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: nowrap;
  min-width: 0;
  max-width: 100%;
}

.topbar-actions-inner :deep(.el-button + .el-button) {
  margin-left: 0;
}

.topbar-pill-btn {
  border-radius: var(--pkm-radius-md);
  flex-shrink: 0;
}

.pill-text-short,
.topbar-btn-label-short {
  display: none;
}

.ai-status-pill {
  padding: 3px 10px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
}

.ai-status-pill.is-user {
  background-color: var(--pkm-success-soft);
  color: var(--pkm-success);
}

.ai-status-pill.is-server {
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
}

.ai-status-pill.is-degraded {
  background-color: var(--pkm-amber-soft);
  color: var(--pkm-amber);
}

.ai-page-container {
  width: 100%;
  max-width: 960px;
  margin: 0 auto;
  padding: 16px 28px 16px;
  flex: 1;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
  overflow: hidden;
  position: relative;
}

.ai-skeleton-wrap,
.ai-degraded-wrap {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 16px 8px;
}

.ai-skeleton-card {
  width: 100%;
  max-width: 560px;
  padding: 28px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
}

.ai-degraded-card {
  width: 100%;
  max-width: 520px;
  padding: 32px 28px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
}

.degraded-icon {
  width: 44px;
  height: 44px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-amber-soft);
  color: var(--pkm-amber);
  font-size: 22px;
}

.degraded-icon.is-warn {
  background-color: var(--pkm-amber-soft);
  color: var(--pkm-amber);
}

.degraded-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 18px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.degraded-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--pkm-ink-secondary);
}

.degraded-stats-row {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px;
}

.stat-chip {
  padding: 3px 10px;
  border-radius: 999px;
  background-color: var(--pkm-bg-paper);
  border: 1px solid var(--pkm-border);
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.stat-chip.is-success {
  color: var(--pkm-success);
  border-color: rgba(35, 122, 87, 0.25);
  background-color: var(--pkm-success-soft);
}

.stat-chip.is-danger {
  color: var(--pkm-danger);
  border-color: rgba(184, 59, 59, 0.25);
  background-color: var(--pkm-danger-soft);
}

.degraded-hint {
  margin: 0;
  font-size: 12px;
  line-height: 1.6;
  color: var(--pkm-ink-muted);
}

.degraded-hint code {
  padding: 1px 6px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-primary);
  font-family: var(--pkm-font-mono);
  font-size: 11px;
}

.degraded-actions {
  margin-top: 4px;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}

.degraded-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

/* 顶部范围筛选栏 */
.ai-scope-bar {
  flex-shrink: 0;
  min-width: 0;
  max-width: 100%;
  padding: 10px 14px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px 14px;
}

.scope-control {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.scope-label {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  flex-shrink: 0;
}

.scope-select {
  width: 190px;
}

.tag-select {
  width: 220px;
}

.scope-select :deep(.el-select__wrapper) {
  border-radius: var(--pkm-radius-md);
}

.tag-option-row {
  display: inline-flex;
  align-items: center;
  gap: 8px;
}

.tag-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.scope-reset-btn {
  margin-left: auto;
}

/* 中间对话流独立滚动容器 */
.ai-messages-scroll {
  flex: 1;
  min-width: 0;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding: 4px 4px 12px;
  display: flex;
  flex-direction: column;
}

.ai-welcome-card {
  margin: auto;
  width: 100%;
  max-width: 600px;
  padding: 28px 26px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.welcome-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 12px;
  border-radius: 999px;
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  font-size: 12px;
  font-weight: 500;
}

.welcome-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 19px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.welcome-desc {
  margin: 0;
  font-size: 13px;
  line-height: 1.65;
  color: var(--pkm-ink-secondary);
}

.welcome-stats {
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 6px 14px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.welcome-prompts {
  margin-top: 6px;
  display: flex;
  flex-wrap: wrap;
  justify-content: center;
  gap: 8px;
}

.prompt-chip {
  border: 1px solid var(--pkm-border-strong);
  background-color: var(--pkm-bg-paper);
  color: var(--pkm-ink-primary);
  border-radius: var(--pkm-radius-md);
  padding: 7px 12px;
  font-size: 12px;
  cursor: pointer;
}

.prompt-chip:hover {
  border-color: var(--pkm-accent-border);
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
}

.ai-message-list {
  display: flex;
  flex-direction: column;
  gap: 14px;
  min-width: 0;
}

.chat-row {
  display: flex;
  width: 100%;
  min-width: 0;
}

.chat-row.is-user {
  justify-content: flex-end;
}

.chat-row.is-assistant {
  justify-content: flex-start;
}

.user-bubble-wrap {
  max-width: min(78%, 680px);
  display: flex;
  flex-direction: column;
  align-items: flex-end;
  gap: 4px;
}

.user-scope-tag {
  font-size: 11px;
  color: var(--pkm-ink-muted);
  padding: 0 4px;
}

.user-bubble {
  padding: 10px 14px;
  border-radius: var(--pkm-radius-xl) var(--pkm-radius-xl) var(--pkm-radius-sm) var(--pkm-radius-xl);
  background-color: var(--pkm-ink-primary);
  color: var(--pkm-bg-paper);
  font-size: 14px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
}

.assistant-card {
  width: 100%;
  max-width: 100%;
  min-width: 0;
  padding: 14px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-paper);
  border: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.assistant-thinking {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  font-size: 13px;
  color: var(--pkm-ink-secondary);
  padding: 2px 0;
}

.thinking-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background-color: var(--pkm-accent);
  animation: ai-pulse 1.2s ease-in-out infinite;
}

@keyframes ai-pulse {
  0%,
  100% {
    opacity: 0.35;
    transform: scale(0.9);
  }
  50% {
    opacity: 1;
    transform: scale(1.1);
  }
}

.assistant-markdown-wrap,
.history-answer-wrap {
  min-width: 0;
  max-width: 100%;
  overflow-x: hidden;
}

.ai-md-preview {
  --md-bk-color: transparent;
  --md-color: var(--pkm-ink-primary);
  background: transparent;
  max-width: 100%;
}

.ai-md-preview :deep(.md-editor-preview-wrapper) {
  padding: 0;
}

.ai-md-preview :deep(.md-editor-preview) {
  font-size: 14px;
  line-height: 1.75;
  color: var(--pkm-ink-primary);
  word-break: break-word;
}

.ai-md-preview :deep(.md-editor-preview a) {
  color: var(--pkm-accent);
}

.ai-md-preview :deep(pre) {
  max-width: 100%;
  overflow-x: auto;
}

.ai-md-preview :deep(table) {
  display: block;
  width: max-content;
  max-width: 100%;
  overflow-x: auto;
}

.ai-md-preview :deep(.md-editor-code) {
  border-radius: var(--pkm-radius-lg);
  max-width: 100%;
}

.ai-md-preview :deep(.ai-citation-badge) {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 0 5px;
  margin: 0 2px;
  border: none;
  border-radius: var(--pkm-radius-sm);
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  line-height: 1.45;
  vertical-align: super;
  color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
  cursor: pointer;
}

.ai-md-preview :deep(.ai-citation-badge:hover) {
  background-color: rgba(30, 90, 110, 0.18);
  color: var(--pkm-accent-hover);
}

.msg-state-note {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  padding: 6px 10px;
  border-radius: var(--pkm-radius-md);
}

.msg-state-note.is-muted {
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  align-self: flex-start;
}

.msg-state-note.is-error {
  background-color: var(--pkm-danger-soft);
  border: 1px solid rgba(184, 59, 59, 0.22);
  color: var(--pkm-danger);
}

.citations-bar {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding-top: 4px;
  min-width: 0;
}

.citations-label {
  font-size: 11px;
  color: var(--pkm-ink-muted);
  flex-shrink: 0;
}

.citation-source-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  max-width: min(240px, 100%);
  padding: 3px 9px;
  border-radius: var(--pkm-radius-md);
  border: 1px solid var(--pkm-accent-border);
  background-color: var(--pkm-accent-soft);
  color: var(--pkm-accent);
  font-size: 12px;
  cursor: pointer;
}

.citation-source-chip:hover {
  background-color: rgba(30, 90, 110, 0.16);
  border-color: var(--pkm-accent);
  color: var(--pkm-accent-hover);
}

.cite-index {
  font-weight: 600;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  flex-shrink: 0;
}

.cite-icon {
  font-size: 12px;
  flex-shrink: 0;
}

.cite-title {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.assistant-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
  padding-top: 6px;
  border-top: 1px solid var(--pkm-border);
}

.assistant-meta {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.feedback-actions {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.feedback-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 3px 9px;
  border-radius: var(--pkm-radius-md);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  color: var(--pkm-ink-secondary);
  font-size: 12px;
  cursor: pointer;
}

.feedback-btn:hover:not(:disabled) {
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-primary);
}

.feedback-btn.is-active-up {
  border-color: rgba(35, 122, 87, 0.35);
  background-color: var(--pkm-success-soft);
  color: var(--pkm-success);
}

.feedback-btn.is-active-down {
  border-color: rgba(184, 59, 59, 0.35);
  background-color: var(--pkm-danger-soft);
  color: var(--pkm-danger);
}

.feedback-btn:disabled {
  opacity: 0.55;
  cursor: not-allowed;
}

/* 底部输入区与回到底部浮钮 */
.ai-composer-wrap {
  flex-shrink: 0;
  position: relative;
  min-width: 0;
}

.jump-bottom-pill {
  position: absolute;
  left: 50%;
  top: -38px;
  transform: translateX(-50%);
  z-index: 4;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 5px 12px;
  border-radius: 999px;
  border: 1px solid var(--pkm-border-strong);
  background-color: var(--pkm-bg-elevated);
  box-shadow: var(--pkm-shadow-subtle);
  color: var(--pkm-ink-primary);
  font-size: 12px;
  cursor: pointer;
}

.jump-bottom-pill:hover {
  border-color: var(--pkm-accent-border);
  color: var(--pkm-accent);
}

.ai-composer-card {
  padding: 10px 12px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border-strong);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.composer-textarea :deep(.el-textarea__inner) {
  border: none;
  box-shadow: none;
  background-color: transparent;
  padding: 2px 4px;
  font-size: 14px;
  line-height: 1.6;
  color: var(--pkm-ink-primary);
}

.composer-textarea :deep(.el-input__count) {
  background-color: transparent;
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.composer-actions {
  display: flex;
  align-items: center;
  justify-content: flex-end;
  gap: 10px;
}

.composer-tip {
  margin-right: auto;
  font-size: 11px;
  color: var(--pkm-ink-muted);
}

.composer-action-btn {
  border-radius: var(--pkm-radius-md);
}

/* 历史问答记录抽屉 */
.history-drawer-shell {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.history-drawer-toolbar {
  flex-shrink: 0;
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--pkm-border);
}

.history-count-text {
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.history-drawer-body {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 2px;
}

.history-state-box {
  padding: 12px 4px;
}

.history-empty-box {
  margin-top: 24px;
  padding: 24px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 8px;
}

.history-empty-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 15px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.history-empty-desc {
  margin: 0;
  font-size: 12px;
  color: var(--pkm-ink-muted);
}

.history-log-list {
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.history-log-card {
  padding: 12px 14px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
  background-color: var(--pkm-bg-paper);
  min-width: 0;
  max-width: 100%;
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.history-log-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}

.history-log-time {
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.history-log-badges {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 5px;
}

.history-meta-pill {
  padding: 1px 7px;
  border-radius: 999px;
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 11px;
}

.history-question {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  line-height: 1.5;
  color: var(--pkm-ink-primary);
  word-break: break-word;
}

.history-pagination {
  flex-shrink: 0;
  display: flex;
  justify-content: center;
  max-width: 100%;
  overflow-x: auto;
  padding-top: 6px;
  border-top: 1px solid var(--pkm-border);
}

@media (max-width: 899px) {
  .topbar-actions-inner {
    gap: 4px;
  }

  .ai-status-pill {
    padding: 2px 6px;
    font-size: 11px;
  }

  .pill-text-full,
  .topbar-btn-label,
  .topbar-btn-label-full {
    display: none;
  }

  .pill-text-short,
  .topbar-btn-label-short {
    display: inline;
  }

  .topbar-pill-btn {
    height: 26px;
    padding: 0 6px;
    font-size: 11px;
  }

  .topbar-settings-btn :deep([class*="el-icon"] + span),
  .topbar-history-btn :deep([class*="el-icon"] + span) {
    margin-left: 0;
  }

  .ai-page-container {
    padding: 10px 12px 12px;
    gap: 10px;
  }

  .ai-degraded-card {
    padding: 24px 18px;
  }

  .ai-scope-bar {
    padding: 10px 12px;
    gap: 8px;
  }

  .scope-control {
    flex: 1 1 140px;
  }

  .scope-tags-control {
    flex: 1 1 100%;
  }

  .scope-select,
  .tag-select {
    width: 100%;
    flex: 1;
    min-width: 0;
  }

  .user-bubble-wrap {
    max-width: 90%;
  }

  .assistant-card {
    padding: 12px;
  }

  .ai-composer-card {
    padding: 8px 10px;
  }
}
</style>
