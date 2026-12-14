<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import axios from "axios";
import { ElMessage } from "element-plus";
import {
  Clock,
  Folder,
  Lock,
  Timer,
  User,
  View,
  WarningFilled,
} from "@element-plus/icons-vue";
import { extractApiError, formatDateTime } from "@/api/notes";
import {
  fetchPublicShareApi,
  verifyPublicSharePasswordApi,
  type PublicShareContentResponse,
  type PublicSharePasswordRequiredResponse,
} from "@/api/shares";

type ViewStatus = "loading" | "password" | "content" | "expired" | "not_found" | "error";

const ALLOWED_TAGS = new Set([
  "H1",
  "H2",
  "H3",
  "H4",
  "H5",
  "H6",
  "P",
  "BR",
  "HR",
  "BLOCKQUOTE",
  "PRE",
  "CODE",
  "STRONG",
  "B",
  "EM",
  "I",
  "U",
  "S",
  "DEL",
  "INS",
  "MARK",
  "SUB",
  "SUP",
  "SMALL",
  "KBD",
  "SPAN",
  "DIV",
  "UL",
  "OL",
  "LI",
  "DL",
  "DT",
  "DD",
  "TABLE",
  "THEAD",
  "TBODY",
  "TFOOT",
  "TR",
  "TH",
  "TD",
  "CAPTION",
  "COLGROUP",
  "COL",
  "A",
  "IMG",
  "FIGURE",
  "FIGCAPTION",
  "DETAILS",
  "SUMMARY",
]);

const FORBIDDEN_TAGS = new Set([
  "SCRIPT",
  "IFRAME",
  "OBJECT",
  "EMBED",
  "STYLE",
  "SVG",
  "MATH",
  "FORM",
  "INPUT",
  "BUTTON",
  "TEXTAREA",
  "SELECT",
  "OPTION",
  "BASE",
  "META",
  "LINK",
  "NOSCRIPT",
  "TEMPLATE",
  "APPLET",
  "FRAME",
  "FRAMESET",
]);

const GLOBAL_ALLOWED_ATTRS = new Set(["class", "id", "title", "align"]);

const TAG_ALLOWED_ATTRS: Record<string, Set<string>> = {
  A: new Set(["href", "target", "rel"]),
  IMG: new Set(["src", "alt", "width", "height", "loading"]),
  TH: new Set(["colspan", "rowspan", "align"]),
  TD: new Set(["colspan", "rowspan", "align"]),
  OL: new Set(["start", "type"]),
};

const ALLOWED_LINK_PROTOCOLS = new Set(["http:", "https:", "mailto:"]);
const ALLOWED_IMAGE_PROTOCOLS = new Set(["http:", "https:"]);

function sanitizeUrl(raw: string, allowedProtocols: Set<string>): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;

  const normalized = trimmed.replace(/[\u0000-\u0020\u007f]+/g, "").toLowerCase();
  if (/^[/\\]{2}|^\\/.test(normalized)) {
    return null;
  }
  if (
    normalized.startsWith("javascript:") ||
    normalized.startsWith("data:") ||
    normalized.startsWith("vbscript:")
  ) {
    return null;
  }

  if (
    /^\/(?![/\\])/.test(normalized) ||
    normalized.startsWith("./") ||
    normalized.startsWith("../") ||
    normalized.startsWith("#")
  ) {
    return trimmed;
  }

  const colonIdx = normalized.indexOf(":");
  if (colonIdx !== -1) {
    const scheme = normalized.slice(0, colonIdx + 1);
    if (!allowedProtocols.has(scheme)) {
      return null;
    }
    return trimmed;
  }

  return trimmed;
}

function sanitizeNode(source: Node, targetDoc: Document): Node | null {
  if (source.nodeType === Node.TEXT_NODE) {
    return targetDoc.createTextNode(source.nodeValue ?? "");
  }
  if (source.nodeType !== Node.ELEMENT_NODE) {
    return null;
  }

  const el = source as Element;
  const tagName = el.tagName.toUpperCase();
  if (FORBIDDEN_TAGS.has(tagName)) {
    return null;
  }

  if (!ALLOWED_TAGS.has(tagName)) {
    const frag = targetDoc.createDocumentFragment();
    for (const child of Array.from(el.childNodes)) {
      const cleanChild = sanitizeNode(child, targetDoc);
      if (cleanChild) {
        frag.appendChild(cleanChild);
      }
    }
    return frag;
  }

  const cleanEl = targetDoc.createElement(tagName.toLowerCase());
  const tagAllowed = TAG_ALLOWED_ATTRS[tagName];

  for (const attr of Array.from(el.attributes)) {
    const attrName = attr.name.toLowerCase();
    if (attrName.startsWith("on")) continue;
    const allowed = GLOBAL_ALLOWED_ATTRS.has(attrName) || Boolean(tagAllowed?.has(attrName));
    if (!allowed) continue;

    if (attrName === "href") {
      const safeHref = sanitizeUrl(attr.value, ALLOWED_LINK_PROTOCOLS);
      if (safeHref) {
        cleanEl.setAttribute("href", safeHref);
      }
      continue;
    }
    if (attrName === "src") {
      const safeSrc = sanitizeUrl(attr.value, ALLOWED_IMAGE_PROTOCOLS);
      if (safeSrc) {
        cleanEl.setAttribute("src", safeSrc);
      }
      continue;
    }

    cleanEl.setAttribute(attrName, attr.value);
  }

  if (tagName === "A") {
    const href = cleanEl.getAttribute("href");
    if (href && /^https?:\/\//i.test(href)) {
      cleanEl.setAttribute("target", "_blank");
      cleanEl.setAttribute("rel", "noopener noreferrer");
    } else if (cleanEl.getAttribute("target") === "_blank") {
      cleanEl.setAttribute("rel", "noopener noreferrer");
    }
  }

  for (const child of Array.from(el.childNodes)) {
    const cleanChild = sanitizeNode(child, targetDoc);
    if (cleanChild) {
      cleanEl.appendChild(cleanChild);
    }
  }

  return cleanEl;
}

/**
 * 使用浏览器原生 DOMParser 对后端 rendered_html 执行严格白名单二次净化，
 * 过滤所有危险标签、事件属性与 javascript:/data:/vbscript: 协议。
 */
function sanitizeRenderedHtml(rawHtml: string): string {
  if (!rawHtml) return "";
  const sourceDoc = new DOMParser().parseFromString(rawHtml, "text/html");
  const targetDoc = document.implementation.createHTMLDocument("");
  const container = targetDoc.createElement("div");

  for (const child of Array.from(sourceDoc.body.childNodes)) {
    const cleanChild = sanitizeNode(child, targetDoc);
    if (cleanChild) {
      container.appendChild(cleanChild);
    }
  }

  return container.innerHTML;
}

const route = useRoute();
const router = useRouter();

const status = ref<ViewStatus>("loading");
const errorMessage = ref("加载分享内容失败，请稍后重试");
const passwordMeta = ref<PublicSharePasswordRequiredResponse | null>(null);
const contentData = ref<PublicShareContentResponse | null>(null);

const passwordInput = ref("");
const passwordError = ref("");
const verifying = ref(false);

let fetchSeq = 0;

const token = computed(() => String(route.params.token ?? "").trim());

const sanitizedHtml = computed(() =>
  contentData.value ? sanitizeRenderedHtml(contentData.value.rendered_html) : "",
);

function handleShareErrorStatus(err: unknown): boolean {
  if (!axios.isAxiosError(err) || !err.response) {
    return false;
  }
  const code = err.response.status;
  if (code === 404) {
    status.value = "not_found";
    return true;
  }
  if (code === 410) {
    status.value = "expired";
    return true;
  }
  return false;
}

async function loadPublicShare(): Promise<void> {
  const currentToken = token.value;
  if (!currentToken) {
    status.value = "not_found";
    return;
  }

  const seq = ++fetchSeq;
  status.value = "loading";
  passwordMeta.value = null;
  contentData.value = null;
  passwordInput.value = "";
  passwordError.value = "";

  try {
    const res = await fetchPublicShareApi(currentToken);
    if (seq !== fetchSeq) return;

    if (res.requires_password) {
      passwordMeta.value = res;
      status.value = "password";
    } else {
      contentData.value = res;
      status.value = "content";
    }
  } catch (err: unknown) {
    if (seq !== fetchSeq) return;
    if (handleShareErrorStatus(err)) return;
    errorMessage.value = extractApiError(err, "加载公开分享内容失败，请稍后重试");
    status.value = "error";
  }
}

async function handleVerifyPassword(): Promise<void> {
  if (verifying.value) return;
  const pwd = passwordInput.value;
  if (!pwd.trim()) {
    passwordError.value = "请输入访问密码";
    ElMessage.warning("请输入访问密码");
    return;
  }

  const seq = fetchSeq;
  verifying.value = true;
  passwordError.value = "";
  try {
    const res = await verifyPublicSharePasswordApi(token.value, pwd);
    if (seq !== fetchSeq) return;
    contentData.value = res;
    status.value = "content";
  } catch (err: unknown) {
    if (seq !== fetchSeq) return;
    if (handleShareErrorStatus(err)) return;
    if (axios.isAxiosError(err) && err.response?.status === 403) {
      passwordError.value = extractApiError(err, "访问密码错误");
      ElMessage.error(passwordError.value);
      return;
    }
    const msg = extractApiError(err, "验证密码失败，请稍后重试");
    passwordError.value = msg;
    ElMessage.error(msg);
  } finally {
    verifying.value = false;
  }
}

function handleGoHome(): void {
  void router.push("/");
}

watch(
  token,
  () => {
    void loadPublicShare();
  },
  { immediate: true },
);
</script>

<template>
  <div class="public-share-page">
    <div class="public-share-shell">
      <!-- 顶部轻量品牌栏 -->
      <header class="public-topbar">
        <div class="brand-group">
          <span class="brand-badge" aria-hidden="true">P</span>
          <span class="brand-title">青石书房 公开分享</span>
        </div>

        <el-button size="small" plain @click="handleGoHome">
          前往工作台
        </el-button>
      </header>

      <!-- 加载骨架 -->
      <main v-if="status === 'loading'" class="paper-card state-card">
        <el-skeleton :rows="8" animated />
      </main>

      <!-- 404 失效 / 已删除 -->
      <main v-else-if="status === 'not_found'" class="paper-card state-card is-centered">
        <el-icon class="state-icon"><WarningFilled /></el-icon>
        <h1 class="state-title">分享链接无效或已关闭</h1>
        <p class="state-desc">
          该公开分享链接不存在、已被作者关闭或原笔记已移入回收站。
        </p>
        <el-button type="primary" plain @click="handleGoHome">返回首页</el-button>
      </main>

      <!-- 410 已过期 -->
      <main v-else-if="status === 'expired'" class="paper-card state-card is-centered">
        <el-icon class="state-icon is-warn"><Timer /></el-icon>
        <h1 class="state-title">该分享链接已过期</h1>
        <p class="state-desc">
          此链接的有效期已结束，如需继续查看请联系笔记作者重新延长有效期。
        </p>
        <el-button type="primary" plain @click="handleGoHome">返回首页</el-button>
      </main>

      <!-- 其他错误 -->
      <main v-else-if="status === 'error'" class="paper-card state-card is-centered">
        <el-icon class="state-icon is-danger"><WarningFilled /></el-icon>
        <h1 class="state-title">加载未能完成</h1>
        <p class="state-desc">{{ errorMessage }}</p>
        <el-button type="primary" plain @click="loadPublicShare">重新加载</el-button>
      </main>

      <!-- 访问密码门禁 -->
      <main v-else-if="status === 'password' && passwordMeta" class="paper-card gate-card">
        <div class="gate-badge">
          <el-icon><Lock /></el-icon>
          <span>受保护的分享文档</span>
        </div>

        <h1 class="gate-title">{{ passwordMeta.title || "无标题笔记" }}</h1>

        <div class="gate-meta">
          <span class="meta-item">
            <el-icon><User /></el-icon>
            <span>作者：{{ passwordMeta.author_name }}</span>
          </span>
          <span v-if="passwordMeta.expires_at" class="meta-item">
            <el-icon><Timer /></el-icon>
            <span>有效期至 {{ formatDateTime(passwordMeta.expires_at) }}</span>
          </span>
        </div>

        <form class="gate-form" @submit.prevent="handleVerifyPassword">
          <el-input
            v-model="passwordInput"
            type="password"
            size="large"
            show-password
            placeholder="请输入访问密码以解锁正文"
            autocomplete="off"
            aria-label="访问密码"
          >
            <template #prefix>
              <el-icon><Lock /></el-icon>
            </template>
          </el-input>

          <p v-if="passwordError" class="gate-error" role="alert">
            {{ passwordError }}
          </p>

          <el-button
            type="primary"
            native-type="submit"
            size="large"
            :loading="verifying"
            class="gate-submit-btn"
          >
            解锁阅读
          </el-button>
        </form>
      </main>

      <!-- 正文展示态 -->
      <article v-else-if="status === 'content' && contentData" class="paper-card doc-paper">
        <header class="doc-header">
          <h1 class="doc-title">{{ contentData.title || "无标题笔记" }}</h1>

          <div class="doc-meta-row">
            <span class="meta-item">
              <el-icon><User /></el-icon>
              <span>{{ contentData.author_name }}</span>
            </span>

            <span class="meta-chip is-category">
              <el-icon><Folder /></el-icon>
              <span>{{ contentData.category_name || "未分类" }}</span>
            </span>

            <span
              v-for="(tag, idx) in contentData.tags"
              :key="`${tag.name}-${idx}`"
              class="meta-chip is-tag"
            >
              <span class="tag-dot" :style="{ backgroundColor: tag.color }" />
              <span>{{ tag.name }}</span>
            </span>

            <span class="meta-item">
              <el-icon><Clock /></el-icon>
              <span>更新于 {{ formatDateTime(contentData.updated_at) }}</span>
            </span>

            <span class="meta-item">
              <el-icon><View /></el-icon>
              <span>{{ contentData.view_count }} 次浏览</span>
            </span>

            <span v-if="contentData.expires_at" class="meta-item">
              <el-icon><Timer /></el-icon>
              <span>有效期至 {{ formatDateTime(contentData.expires_at) }}</span>
            </span>
          </div>
        </header>

        <div
          v-if="sanitizedHtml"
          class="share-markdown-body md-editor-preview"
          v-html="sanitizedHtml"
        />
        <p v-else class="empty-content-tip">（该笔记暂无正文内容）</p>
      </article>
    </div>
  </div>
</template>

<style scoped>
.public-share-page {
  min-height: 100vh;
  min-height: 100dvh;
  overflow-y: auto;
  overflow-x: hidden;
  overscroll-behavior: contain;
  background-color: var(--pkm-bg-list);
  padding: 20px 16px 40px;
}

.public-share-shell {
  width: 100%;
  max-width: 820px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.public-topbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 4px 2px;
}

.brand-group {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
}

.brand-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 24px;
  height: 24px;
  border-radius: var(--pkm-radius-md);
  background-color: var(--pkm-accent);
  color: var(--pkm-bg-paper);
  font-family: var(--pkm-font-mono);
  font-size: 13px;
  font-weight: 700;
  flex-shrink: 0;
}

.brand-title {
  font-size: 13px;
  font-weight: 600;
  color: var(--pkm-ink-secondary);
}

.paper-card {
  width: 100%;
  background-color: var(--pkm-bg-paper);
  border-radius: var(--pkm-radius-xl);
  border: 1px solid var(--pkm-border);
  box-shadow: var(--pkm-shadow-subtle);
}

.state-card {
  padding: 36px 28px;
}

.state-card.is-centered {
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 12px;
  padding: 52px 28px;
}

.state-icon {
  font-size: 36px;
  color: var(--pkm-ink-muted);
}

.state-icon.is-warn {
  color: var(--pkm-amber);
}

.state-icon.is-danger {
  color: var(--pkm-danger);
}

.state-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 20px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.state-desc {
  margin: 0;
  max-width: 440px;
  font-size: 14px;
  line-height: 1.65;
  color: var(--pkm-ink-secondary);
}

/* 密码门禁卡片 */
.gate-card {
  max-width: 480px;
  margin: 28px auto 0;
  padding: 32px 28px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.gate-badge {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  align-self: flex-start;
  padding: 4px 10px;
  border-radius: 999px;
  background-color: var(--pkm-amber-soft);
  color: var(--pkm-amber);
  font-size: 12px;
  font-weight: 500;
}

.gate-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 22px;
  font-weight: 700;
  line-height: 1.35;
  color: var(--pkm-ink-primary);
  word-break: break-word;
}

.gate-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 14px;
  font-size: 13px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.gate-form {
  display: flex;
  flex-direction: column;
  gap: 12px;
  margin-top: 6px;
}

.gate-error {
  margin: 0;
  font-size: 13px;
  color: var(--pkm-danger);
}

.gate-submit-btn {
  width: 100%;
}

/* 纸张正文卡片 */
.doc-paper {
  padding: 36px 44px 44px;
}

.doc-header {
  padding-bottom: 18px;
  margin-bottom: 22px;
  border-bottom: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.doc-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 30px;
  font-weight: 700;
  line-height: 1.3;
  letter-spacing: -0.015em;
  color: var(--pkm-ink-primary);
  word-break: break-word;
}

.doc-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px 12px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}

.meta-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-bg-inset);
  color: var(--pkm-ink-secondary);
  font-size: 12px;
}

.tag-dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  flex-shrink: 0;
}

.empty-content-tip {
  margin: 20px 0;
  font-size: 14px;
  color: var(--pkm-ink-muted);
  text-align: center;
}

.share-markdown-body {
  width: 100%;
  min-width: 0;
  font-size: 15px;
  line-height: 1.8;
  color: var(--pkm-ink-regular);
  word-break: break-word;
}

.share-markdown-body :deep(h1),
.share-markdown-body :deep(h2),
.share-markdown-body :deep(h3),
.share-markdown-body :deep(h4) {
  margin: 1.35em 0 0.6em;
  font-weight: 650;
  line-height: 1.35;
  color: var(--pkm-ink-primary);
}

.share-markdown-body :deep(h1:first-child),
.share-markdown-body :deep(h2:first-child),
.share-markdown-body :deep(h3:first-child),
.share-markdown-body :deep(h4:first-child),
.share-markdown-body :deep(p:first-child) {
  margin-top: 0;
}

.share-markdown-body :deep(h1) {
  font-size: 1.65em;
  padding-bottom: 0.3em;
  border-bottom: 1px solid var(--pkm-border);
}

.share-markdown-body :deep(h2) {
  font-size: 1.38em;
  padding-bottom: 0.25em;
  border-bottom: 1px solid var(--pkm-border);
}

.share-markdown-body :deep(h3) {
  font-size: 1.18em;
}

.share-markdown-body :deep(h4) {
  font-size: 1.04em;
}

.share-markdown-body :deep(p) {
  margin: 0 0 0.95em;
  line-height: 1.8;
}

.share-markdown-body :deep(p:last-child) {
  margin-bottom: 0;
}

.share-markdown-body :deep(a) {
  color: var(--pkm-accent);
  text-underline-offset: 2px;
}

.share-markdown-body :deep(a:hover) {
  color: var(--pkm-accent-hover);
}

.share-markdown-body :deep(ul),
.share-markdown-body :deep(ol) {
  margin: 0.6em 0 1em;
  padding-left: 1.6em;
  line-height: 1.75;
}

.share-markdown-body :deep(ul) {
  list-style-type: disc;
}

.share-markdown-body :deep(ol) {
  list-style-type: decimal;
}

.share-markdown-body :deep(li) {
  margin: 0.3em 0;
}

.share-markdown-body :deep(li > p) {
  margin: 0.25em 0;
}

.share-markdown-body :deep(li > ul),
.share-markdown-body :deep(li > ol) {
  margin: 0.25em 0 0.35em;
}

.share-markdown-body :deep(hr) {
  margin: 1.6em 0;
  border: none;
  border-top: 1px solid var(--pkm-border-strong);
}

.share-markdown-body :deep(pre) {
  max-width: 100%;
  overflow-x: auto;
  padding: 14px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
}

.share-markdown-body :deep(code) {
  font-family: var(--pkm-font-mono);
}

.share-markdown-body :deep(:not(pre) > code) {
  background-color: var(--pkm-bg-inset);
  padding: 0.15em 0.4em;
  border-radius: var(--pkm-radius-sm);
}

.share-markdown-body :deep(table) {
  display: block;
  width: 100%;
  max-width: 100%;
  overflow-x: auto;
  border-collapse: collapse;
}

.share-markdown-body :deep(th),
.share-markdown-body :deep(td) {
  border: 1px solid var(--pkm-border-strong);
  padding: 6px 12px;
}

.share-markdown-body :deep(blockquote) {
  margin: 14px 0;
  padding: 6px 14px;
  border-left: 3px solid var(--pkm-accent-border);
  background-color: var(--pkm-bg-list);
  color: var(--pkm-ink-secondary);
  border-radius: 0 var(--pkm-radius-md) var(--pkm-radius-md) 0;
}

.share-markdown-body :deep(img) {
  max-width: 100%;
  height: auto;
  border-radius: var(--pkm-radius-md);
}

@media (max-width: 899px) {
  .public-share-page {
    padding: 12px 10px 28px;
  }

  .paper-card {
    border-radius: var(--pkm-radius-lg);
  }

  .doc-paper {
    padding: 20px 16px 28px;
  }

  .doc-title {
    font-size: 24px;
  }

  .gate-card {
    margin-top: 12px;
    padding: 22px 18px;
  }
}
</style>
