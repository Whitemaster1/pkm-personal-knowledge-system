<script setup lang="ts">
import { computed, ref, watch } from "vue";
import { ElMessage, ElMessageBox } from "element-plus";
import {
  CopyDocument,
  Delete,
  Link,
  Lock,
  Timer,
  Unlock,
  View,
} from "@element-plus/icons-vue";
import { extractApiError, formatDateTime } from "@/api/notes";
import {
  buildPublicShareUrl,
  copyTextToClipboard,
  deleteShareApi,
  fetchSharesApi,
  upsertNoteShareApi,
  type ShareRecord,
  type UpsertSharePayload,
} from "@/api/shares";

type PasswordMode = "keep" | "set" | "clear";

const props = withDefaults(
  defineProps<{
    visible: boolean;
    noteId: number | null;
    noteTitle?: string;
  }>(),
  {
    noteTitle: "",
  },
);

const emit = defineEmits<{
  "update:visible": [value: boolean];
  updated: [];
}>();

const loading = ref(false);
const saving = ref(false);
const deleting = ref(false);
const loadError = ref<string | null>(null);
const shareRecord = ref<ShareRecord | null>(null);

const isActive = ref(true);
const expiresDate = ref<Date | null>(null);
const passwordMode = ref<PasswordMode>("keep");
const passwordInput = ref("");

let loadSeq = 0;

const dialogTitle = computed(() => {
  const title = props.noteTitle.trim() || "无标题笔记";
  return `公开分享 · ${title}`;
});

const publicShareUrl = computed(() =>
  shareRecord.value ? buildPublicShareUrl(shareRecord.value.share_path) : "",
);

const statusMeta = computed(() => {
  const item = shareRecord.value;
  if (!item) return null;
  if (!item.is_active) {
    return { label: "已停用", type: "info" as const };
  }
  if (item.is_expired) {
    return { label: "已过期", type: "danger" as const };
  }
  return { label: "公开访问中", type: "success" as const };
});

function syncFormFromRecord(record: ShareRecord | null): void {
  shareRecord.value = record;
  if (record) {
    isActive.value = record.is_active;
    if (record.expires_at) {
      const parsed = new Date(record.expires_at);
      expiresDate.value = Number.isNaN(parsed.getTime()) ? null : parsed;
    } else {
      expiresDate.value = null;
    }
    passwordMode.value = record.has_password ? "keep" : "set";
    passwordInput.value = "";
  } else {
    isActive.value = true;
    expiresDate.value = null;
    passwordMode.value = "set";
    passwordInput.value = "";
  }
}

async function loadShareConfig(): Promise<void> {
  if (!props.visible || !props.noteId) {
    syncFormFromRecord(null);
    return;
  }

  const seq = ++loadSeq;
  const targetNoteId = props.noteId;
  loading.value = true;
  loadError.value = null;
  try {
    const shares = await fetchSharesApi();
    if (seq !== loadSeq) return;
    const matched = shares.find((item) => item.note_id === targetNoteId) ?? null;
    syncFormFromRecord(matched);
  } catch (err: unknown) {
    if (seq !== loadSeq) return;
    loadError.value = extractApiError(err, "加载分享配置失败");
  } finally {
    if (seq === loadSeq) {
      loading.value = false;
    }
  }
}

watch(
  () => [props.visible, props.noteId] as const,
  ([open]) => {
    saving.value = false;
    deleting.value = false;
    if (open) {
      void loadShareConfig();
    } else {
      loadSeq += 1;
      loadError.value = null;
    }
  },
  { immediate: true },
);

function applyExpiryPreset(days: number | null): void {
  if (days === null) {
    expiresDate.value = null;
    return;
  }
  expiresDate.value = new Date(Date.now() + days * 24 * 60 * 60 * 1000);
}

async function handleCopyLink(): Promise<void> {
  if (!publicShareUrl.value) return;
  const ok = await copyTextToClipboard(publicShareUrl.value);
  if (ok) {
    ElMessage.success("分享链接已复制到剪贴板");
  } else {
    ElMessage.error(`复制失败，请手动复制：${publicShareUrl.value}`);
  }
}

function handleOpenPublicLink(): void {
  if (!publicShareUrl.value) return;
  window.open(publicShareUrl.value, "_blank", "noopener,noreferrer");
}

async function handleSave(): Promise<void> {
  if (!props.noteId || saving.value || deleting.value) return;

  const hasExistingPassword = Boolean(shareRecord.value?.has_password);
  const trimmedPassword = passwordInput.value;

  if (hasExistingPassword && passwordMode.value === "set" && !trimmedPassword.trim()) {
    ElMessage.warning("请输入新密码，或选择「保持原密码」/「清除密码」");
    return;
  }

  const payload: UpsertSharePayload = {
    is_active: isActive.value,
    expires_at: expiresDate.value ? expiresDate.value.toISOString() : null,
  };

  if (hasExistingPassword) {
    if (passwordMode.value === "clear") {
      payload.password = "";
    } else if (passwordMode.value === "set") {
      payload.password = trimmedPassword;
    } else {
      payload.password = null;
    }
  } else if (trimmedPassword.trim()) {
    payload.password = trimmedPassword;
  } else {
    payload.password = null;
  }

  const targetNoteId = props.noteId;
  const seq = loadSeq;
  const wasNew = !shareRecord.value;
  saving.value = true;
  try {
    const saved = await upsertNoteShareApi(targetNoteId, payload);
    if (!props.visible || props.noteId !== targetNoteId || seq !== loadSeq) return;
    syncFormFromRecord(saved);
    emit("updated");
    ElMessage.success(wasNew ? "已生成公开分享链接" : "分享配置已保存");
  } catch (err: unknown) {
    if (!props.visible || props.noteId !== targetNoteId || seq !== loadSeq) return;
    ElMessage.error(extractApiError(err, "保存分享配置失败"));
  } finally {
    if (props.noteId === targetNoteId && seq === loadSeq) {
      saving.value = false;
    }
  }
}

async function handleDeleteShare(): Promise<void> {
  const current = shareRecord.value;
  if (!current || !props.noteId || saving.value || deleting.value) return;

  const targetNoteId = props.noteId;
  const seq = loadSeq;

  try {
    await ElMessageBox.confirm(
      "确定撤销并删除此公开分享链接吗？删除后原链接将立即失效，访问统计也会一并清除。",
      "撤销公开分享",
      {
        type: "warning",
        confirmButtonText: "确认撤销",
        cancelButtonText: "取消",
        confirmButtonClass: "el-button--danger",
      },
    );
  } catch {
    return;
  }

  if (!props.visible || props.noteId !== targetNoteId || seq !== loadSeq) return;

  deleting.value = true;
  try {
    await deleteShareApi(current.id);
    if (!props.visible || props.noteId !== targetNoteId || seq !== loadSeq) return;
    syncFormFromRecord(null);
    emit("updated");
    ElMessage.success("已撤销公开分享链接");
    emit("update:visible", false);
  } catch (err: unknown) {
    if (!props.visible || props.noteId !== targetNoteId || seq !== loadSeq) return;
    ElMessage.error(extractApiError(err, "撤销分享失败"));
  } finally {
    if (props.noteId === targetNoteId && seq === loadSeq) {
      deleting.value = false;
    }
  }
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    :title="dialogTitle"
    width="min(520px, calc(100vw - 24px))"
    append-to-body
    :close-on-click-modal="!saving && !deleting"
    :close-on-press-escape="!saving && !deleting"
    :show-close="!saving && !deleting"
    @update:model-value="emit('update:visible', $event)"
  >
    <div v-if="loading" class="share-dialog-loading">
      <el-skeleton :rows="5" animated />
    </div>

    <div v-else-if="loadError" class="share-dialog-error">
      <p class="error-text">{{ loadError }}</p>
      <el-button type="primary" plain size="small" @click="loadShareConfig">
        重新加载
      </el-button>
    </div>

    <div v-else class="share-dialog-body">
      <!-- 已有分享链接卡片 -->
      <section v-if="shareRecord" class="share-link-card">
        <div class="share-status-row">
          <div class="status-badges">
            <el-tag v-if="statusMeta" size="small" effect="light" :type="statusMeta.type">
              {{ statusMeta.label }}
            </el-tag>
            <el-tag
              size="small"
              effect="plain"
              :type="shareRecord.has_password ? 'warning' : 'info'"
            >
              <span class="tag-inline">
                <el-icon>
                  <Lock v-if="shareRecord.has_password" />
                  <Unlock v-else />
                </el-icon>
                <span>{{ shareRecord.has_password ? "已设密码" : "免密公开" }}</span>
              </span>
            </el-tag>
          </div>

          <span class="share-views">
            <el-icon><View /></el-icon>
            <span>{{ shareRecord.view_count }} 次浏览</span>
          </span>
        </div>

        <div class="share-url-row">
          <el-input
            :model-value="publicShareUrl"
            readonly
            size="default"
            class="share-url-input"
            aria-label="公开分享链接"
          >
            <template #prefix>
              <el-icon><Link /></el-icon>
            </template>
          </el-input>

          <el-button
            type="primary"
            plain
            :icon="CopyDocument"
            @click="handleCopyLink"
          >
            复制
          </el-button>

          <el-button @click="handleOpenPublicLink">打开</el-button>
        </div>

        <p class="share-meta-hint">
          创建于 {{ formatDateTime(shareRecord.created_at) }}
          <template v-if="shareRecord.expires_at">
            · 有效期至 {{ formatDateTime(shareRecord.expires_at) }}
          </template>
          <template v-else>· 永久有效</template>
        </p>
      </section>

      <div v-else class="share-intro-tip">
        生成公开分享链接后，获得链接的人可在无需登录的情况下阅读当前笔记内容。
      </div>

      <!-- 配置表单 -->
      <div class="share-form">
        <div class="form-row-inline">
          <div class="form-label-block">
            <span class="form-label">启用公开访问</span>
            <span class="form-desc">关闭后链接将临时失效（返回 404），可随时重新开启</span>
          </div>
          <el-switch v-model="isActive" />
        </div>

        <div class="form-field">
          <div class="field-header">
            <span class="form-label">
              <el-icon><Timer /></el-icon>
              <span>有效期设置</span>
            </span>
            <div class="preset-btns">
              <button type="button" class="preset-chip" @click="applyExpiryPreset(1)">1 天</button>
              <button type="button" class="preset-chip" @click="applyExpiryPreset(7)">7 天</button>
              <button type="button" class="preset-chip" @click="applyExpiryPreset(30)">30 天</button>
              <button
                type="button"
                class="preset-chip"
                :class="{ 'is-active': expiresDate === null }"
                @click="applyExpiryPreset(null)"
              >
                永久
              </button>
            </div>
          </div>

          <el-date-picker
            v-model="expiresDate"
            type="datetime"
            placeholder="留空表示永久有效"
            clearable
            class="expiry-picker"
          />
        </div>

        <div class="form-field">
          <div class="field-header">
            <span class="form-label">
              <el-icon><Lock /></el-icon>
              <span>访问密码保护</span>
            </span>
          </div>

          <template v-if="shareRecord?.has_password">
            <el-radio-group v-model="passwordMode" size="small" class="pwd-mode-group">
              <el-radio-button value="keep">保持原密码</el-radio-button>
              <el-radio-button value="set">修改密码</el-radio-button>
              <el-radio-button value="clear">清除密码</el-radio-button>
            </el-radio-group>

            <el-input
              v-if="passwordMode === 'set'"
              v-model="passwordInput"
              type="password"
              show-password
              clearable
              placeholder="输入新的访问密码"
              autocomplete="new-password"
              class="pwd-input"
            />
            <p v-else-if="passwordMode === 'clear'" class="pwd-hint is-warn">
              保存后将移除当前密码，任何持有链接的人均可直接查看正文。
            </p>
            <p v-else class="pwd-hint">
              当前已启用密码验证，保存配置时默认保留原有密码不变。
            </p>
          </template>

          <template v-else>
            <el-input
              v-model="passwordInput"
              type="password"
              show-password
              clearable
              placeholder="留空表示免密公开访问"
              autocomplete="new-password"
            />
          </template>
        </div>
      </div>
    </div>

    <template #footer>
      <div class="share-dialog-footer">
        <el-button
          v-if="shareRecord"
          type="danger"
          plain
          :icon="Delete"
          :loading="deleting"
          :disabled="loading || saving"
          @click="handleDeleteShare"
        >
          撤销分享
        </el-button>

        <div class="footer-right">
          <el-button :disabled="saving || deleting" @click="emit('update:visible', false)">
            关闭
          </el-button>
          <el-button
            type="primary"
            :loading="saving"
            :disabled="loading || deleting || Boolean(loadError)"
            @click="handleSave"
          >
            {{ shareRecord ? "保存配置" : "生成公开链接" }}
          </el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.share-dialog-loading {
  padding: 8px 4px;
}

.share-dialog-error {
  padding: 20px 12px;
  text-align: center;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
}

.error-text {
  margin: 0;
  font-size: 13px;
  color: var(--pkm-danger);
}

.share-dialog-body {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.share-link-card {
  padding: 14px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.share-status-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.status-badges {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.tag-inline {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.share-views {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-secondary);
}

.share-url-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.share-url-row :deep(.el-button + .el-button) {
  margin-left: 0;
}

.share-url-input {
  flex: 1;
  min-width: 0;
}

.share-url-input :deep(.el-input__inner) {
  font-family: var(--pkm-font-mono);
  font-size: 12.5px;
}

.share-meta-hint {
  margin: 0;
  font-size: 12px;
  font-variant-numeric: tabular-nums;
  color: var(--pkm-ink-muted);
}

.share-intro-tip {
  padding: 12px 14px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  font-size: 13px;
  line-height: 1.55;
  color: var(--pkm-ink-secondary);
}

.share-form {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.form-row-inline {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 10px 12px;
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
}

.form-label-block {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.form-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.form-desc {
  font-size: 12px;
  color: var(--pkm-ink-muted);
}

.form-field {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.field-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.preset-btns {
  display: inline-flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
}

.preset-chip {
  border: 1px solid var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  color: var(--pkm-ink-secondary);
  font-size: 11px;
  font-variant-numeric: tabular-nums;
  padding: 3px 9px;
  border-radius: 999px;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.preset-chip:hover {
  background-color: var(--pkm-accent-soft);
  border-color: var(--pkm-accent-border);
  color: var(--pkm-accent);
}

.preset-chip.is-active {
  background-color: var(--pkm-active-bg);
  border-color: var(--pkm-accent);
  color: var(--pkm-accent);
  font-weight: 500;
}

.expiry-picker {
  width: 100%;
}

.expiry-picker :deep(.el-input__inner) {
  font-variant-numeric: tabular-nums;
}

.pwd-mode-group {
  display: flex;
  flex-wrap: wrap;
}

.pwd-input {
  margin-top: 2px;
}

.pwd-hint {
  margin: 0;
  font-size: 12px;
  color: var(--pkm-ink-muted);
}

.pwd-hint.is-warn {
  color: var(--pkm-amber);
}

.share-dialog-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.footer-right {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  margin-left: auto;
}

.footer-right :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 899px) {
  .share-url-row {
    flex-wrap: wrap;
  }

  .share-url-input {
    width: 100%;
    flex-basis: 100%;
  }

  .share-url-row :deep(.el-button) {
    flex: 1 1 0;
  }

  .pwd-mode-group {
    width: 100%;
  }

  .pwd-mode-group :deep(.el-radio-button) {
    flex: 1 1 auto;
  }

  .pwd-mode-group :deep(.el-radio-button__inner) {
    width: 100%;
    padding-left: 8px;
    padding-right: 8px;
  }

  .footer-right {
    flex: 1 1 auto;
    justify-content: flex-end;
  }
}
</style>
