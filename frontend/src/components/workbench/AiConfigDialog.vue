<script setup lang="ts">
import { computed, nextTick, onUnmounted, reactive, ref, watch } from "vue";
import { ElMessage, type InputInstance } from "element-plus";
import {
  CircleCheckFilled,
  Key,
  Refresh,
  WarningFilled,
} from "@element-plus/icons-vue";
import {
  getAiConfig,
  parseAxiosAiError,
  testAiConfig,
  updateAiConfig,
  type AiConfigResponse,
  type AiConfigTestPayload,
  type AiConfigTestResponse,
  type AiConfigUpdatePayload,
} from "@/api/ai";
import { useAppStore } from "@/stores/app";

interface ProviderPreset {
  id: "openai" | "deepseek" | "qwen" | "custom";
  label: string;
  baseUrl: string;
  llmModel: string;
  embeddingModel: string;
  visionModel: string;
  hint: string;
}

const PROVIDER_PRESETS: ReadonlyArray<ProviderPreset> = [
  {
    id: "openai",
    label: "OpenAI 官方",
    baseUrl: "https://api.openai.com/v1",
    llmModel: "gpt-4o-mini",
    embeddingModel: "text-embedding-3-small",
    visionModel: "",
    hint: "使用 OpenAI 官方接口；视觉模型留空将自动复用对话模型 gpt-4o-mini",
  },
  {
    id: "deepseek",
    label: "DeepSeek",
    baseUrl: "https://api.deepseek.com/v1",
    llmModel: "deepseek-chat",
    embeddingModel: "",
    visionModel: "",
    hint: "使用 DeepSeek OpenAI 兼容接口（向量模型留空将按默认策略处理）",
  },
  {
    id: "qwen",
    label: "通义千问 (兼容)",
    baseUrl: "https://dashscope.aliyuncs.com/compatible-mode/v1",
    llmModel: "qwen-plus",
    embeddingModel: "text-embedding-v3",
    visionModel: "",
    hint: "使用阿里云百炼 DashScope OpenAI 兼容端点；视觉识图可按需填 qwen-vl-plus",
  },
  {
    id: "custom",
    label: "自定义中转",
    baseUrl: "",
    llmModel: "",
    embeddingModel: "",
    visionModel: "",
    hint: "填写任意兼容 OpenAI 协议的网关地址与模型名称",
  },
];

const props = defineProps<{
  visible: boolean;
}>();

const emit = defineEmits<{
  "update:visible": [value: boolean];
  saved: [config: AiConfigResponse];
}>();

const appStore = useAppStore();

const loading = ref(false);
const loadError = ref<string | null>(null);
const snapshot = ref<AiConfigResponse | null>(null);
const testing = ref(false);
const saving = ref(false);
const formError = ref<string | null>(null);
const testResult = ref<AiConfigTestResponse | null>(null);
const activeCustomPreset = ref(false);
const baseUrlInputRef = ref<InputInstance | null>(null);

const form = reactive({
  api_key: "",
  clear_api_key: false,
  base_url: "",
  llm_model: "",
  embedding_model: "",
  vision_model: "",
});

let loadSeq = 0;
let actionSeq = 0;
let isUnmounted = false;
let syncingForm = false;

const isBusy = computed(() => testing.value || saving.value);

const apiKeyPlaceholder = computed(() =>
  snapshot.value?.has_user_api_key
    ? "留空保持现有个人密钥不变；输入新密钥将覆盖"
    : "输入你的 API Key（如 sk-...）",
);

const activePresetId = computed<ProviderPreset["id"] | null>(() => {
  const normalized = form.base_url.trim().replace(/\/+$/, "").toLowerCase();
  if (normalized) {
    const matched = PROVIDER_PRESETS.find(
      (preset) =>
        preset.id !== "custom" &&
        preset.baseUrl.replace(/\/+$/, "").toLowerCase() === normalized,
    );
    if (matched) return matched.id;
  }
  if (activeCustomPreset.value || normalized.length > 0) {
    return "custom";
  }
  return null;
});

const activePresetHint = computed(() => {
  if (!activePresetId.value) return "";
  return PROVIDER_PRESETS.find((preset) => preset.id === activePresetId.value)?.hint ?? "";
});

const llmPlaceholder = computed(() => {
  if (snapshot.value?.effective_llm_model) {
    return `留空使用默认：${snapshot.value.effective_llm_model}`;
  }
  return "例如 gpt-4o-mini / deepseek-chat";
});

const embeddingPlaceholder = computed(() => {
  if (snapshot.value?.effective_embedding_model) {
    return `留空使用默认：${snapshot.value.effective_embedding_model}`;
  }
  return "例如 text-embedding-3-small";
});

function validateBaseUrl(raw: string): string | null {
  const trimmed = raw.trim();
  if (!trimmed) return null;
  if (/\s/.test(trimmed)) {
    return "Base URL 不能包含空格或换行符";
  }
  let parsed: URL;
  try {
    parsed = new URL(trimmed);
  } catch {
    return "Base URL 格式无效，请输入完整的 http:// 或 https:// 地址";
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    return "Base URL 仅支持 http:// 或 https:// 协议";
  }
  if (!parsed.hostname) {
    return "Base URL 必须包含有效的主机名或域名";
  }
  return null;
}

function syncFormFromConfig(config: AiConfigResponse): void {
  syncingForm = true;
  snapshot.value = config;
  form.api_key = "";
  form.clear_api_key = false;
  form.base_url = config.base_url ?? "";
  form.llm_model = config.llm_model ?? "";
  form.embedding_model = config.embedding_model ?? "";
  form.vision_model = config.vision_model ?? "";
  activeCustomPreset.value = false;
  formError.value = null;
  testResult.value = null;
  void nextTick(() => {
    syncingForm = false;
  });
}

function resetTransientState(): void {
  syncingForm = true;
  form.api_key = "";
  form.clear_api_key = false;
  formError.value = null;
  testResult.value = null;
  activeCustomPreset.value = false;
  testing.value = false;
  saving.value = false;
  void nextTick(() => {
    syncingForm = false;
  });
}

async function loadConfig(): Promise<void> {
  const seq = ++loadSeq;
  loading.value = true;
  loadError.value = null;
  try {
    const data = await getAiConfig();
    if (isUnmounted || seq !== loadSeq || !props.visible) return;
    syncFormFromConfig(data);
  } catch (err: unknown) {
    if (isUnmounted || seq !== loadSeq || !props.visible) return;
    loadError.value = parseAxiosAiError(err, "加载 AI 配置失败").message;
  } finally {
    if (!isUnmounted && seq === loadSeq) {
      loading.value = false;
    }
  }
}

watch(
  () => props.visible,
  (visible) => {
    if (visible) {
      formError.value = null;
      testResult.value = null;
      activeCustomPreset.value = false;
      void loadConfig();
    } else {
      loadSeq += 1;
      actionSeq += 1;
      loading.value = false;
      loadError.value = null;
      resetTransientState();
    }
  },
  { immediate: true },
);

// API Key 与「清空个人密钥」双向互斥，防止状态冲突或误删输入
watch(
  () => form.api_key,
  (val) => {
    if (syncingForm) return;
    if (val.trim().length > 0 && form.clear_api_key) {
      form.clear_api_key = false;
    }
    formError.value = null;
    testResult.value = null;
  },
);

watch(
  () => form.clear_api_key,
  (clear) => {
    if (syncingForm) return;
    if (clear && form.api_key.trim().length > 0) {
      form.api_key = "";
    }
    formError.value = null;
    testResult.value = null;
  },
);

watch(
  [
    () => form.base_url,
    () => form.llm_model,
    () => form.embedding_model,
    () => form.vision_model,
  ],
  () => {
    if (syncingForm) return;
    formError.value = null;
    testResult.value = null;
  },
);

onUnmounted(() => {
  isUnmounted = true;
  loadSeq += 1;
  actionSeq += 1;
});

function handleDialogVisibleChange(nextVisible: boolean): void {
  if (!nextVisible && isBusy.value) {
    return;
  }
  emit("update:visible", nextVisible);
}

function handleCancel(): void {
  if (isBusy.value) return;
  emit("update:visible", false);
}

function applyPreset(preset: ProviderPreset): void {
  if (isBusy.value) return;
  // 仅填入 Base URL 与推荐模型默认值，绝不清空已输入的 api_key，也不静默改动 clear_api_key
  form.base_url = preset.baseUrl;
  form.llm_model = preset.llmModel;
  form.embedding_model = preset.embeddingModel;
  form.vision_model = preset.visionModel;
  activeCustomPreset.value = preset.id === "custom";
  formError.value = null;
  testResult.value = null;

  if (preset.id === "custom") {
    void nextTick(() => {
      baseUrlInputRef.value?.focus();
    });
  }
}

async function handleTestConnection(): Promise<void> {
  if (isBusy.value || loading.value || Boolean(loadError.value)) return;
  formError.value = null;
  testResult.value = null;

  const urlErr = validateBaseUrl(form.base_url);
  if (urlErr) {
    formError.value = urlErr;
    return;
  }

  const payload: AiConfigTestPayload = {
    clear_api_key: form.clear_api_key,
    base_url: form.base_url.trim(),
    llm_model: form.llm_model.trim(),
  };
  if (!form.clear_api_key && form.api_key.trim()) {
    payload.api_key = form.api_key.trim();
  }

  const seq = ++actionSeq;
  testing.value = true;
  try {
    const res = await testAiConfig(payload);
    if (isUnmounted || seq !== actionSeq || !props.visible) return;
    testResult.value = res;
  } catch (err: unknown) {
    if (isUnmounted || seq !== actionSeq || !props.visible) return;
    const parsed = parseAxiosAiError(err, "测试连接请求失败");
    testResult.value = {
      ok: false,
      model: "",
      latency_ms: 0,
      detail: parsed.message,
    };
  } finally {
    if (!isUnmounted && seq === actionSeq) {
      testing.value = false;
    }
  }
}

async function handleSave(): Promise<void> {
  if (isBusy.value || loading.value || Boolean(loadError.value)) return;
  formError.value = null;

  const urlErr = validateBaseUrl(form.base_url);
  if (urlErr) {
    formError.value = urlErr;
    return;
  }

  const payload: AiConfigUpdatePayload = {
    clear_api_key: form.clear_api_key,
    base_url: form.base_url.trim(),
    llm_model: form.llm_model.trim(),
    embedding_model: form.embedding_model.trim(),
    vision_model: form.vision_model.trim(),
  };
  if (!form.clear_api_key && form.api_key.trim()) {
    payload.api_key = form.api_key.trim();
  }

  const seq = ++actionSeq;
  const wasClearingKey = form.clear_api_key;
  saving.value = true;
  try {
    const updated = await updateAiConfig(payload);
    await appStore.loadAiStatus();
    if (isUnmounted || seq !== actionSeq) return;

    syncFormFromConfig(updated);
    ElMessage.success(wasClearingKey ? "已清空个人 AI 密钥并刷新配置" : "AI 配置已保存并生效");
    emit("saved", updated);
    emit("update:visible", false);
  } catch (err: unknown) {
    if (isUnmounted || seq !== actionSeq || !props.visible) return;
    formError.value = parseAxiosAiError(err, "保存 AI 配置失败").message;
  } finally {
    if (!isUnmounted && seq === actionSeq) {
      saving.value = false;
    }
  }
}
</script>

<template>
  <el-dialog
    :model-value="visible"
    title="AI 模型与 API 密钥配置"
    width="min(540px, calc(100vw - 24px))"
    top="6vh"
    append-to-body
    :close-on-click-modal="!isBusy"
    :close-on-press-escape="!isBusy"
    :show-close="!isBusy"
    class="ai-config-dialog"
    @update:model-value="handleDialogVisibleChange"
  >
    <div class="ai-config-body">
      <div v-if="loading && !snapshot" class="ai-config-skeleton">
        <el-skeleton :rows="5" animated />
      </div>

      <div v-else-if="loadError && !snapshot" class="ai-config-load-error">
        <el-icon class="load-error-icon"><WarningFilled /></el-icon>
        <p class="load-error-text">{{ loadError }}</p>
        <el-button type="primary" plain :icon="Refresh" :loading="loading" @click="loadConfig">
          重新加载
        </el-button>
      </div>

      <template v-else>
        <!-- 当前密钥与来源状态 -->
        <section class="key-status-row" aria-label="当前密钥状态">
          <template v-if="snapshot?.has_user_api_key">
            <el-tag size="small" type="success" effect="light">
              当前已保存：<code class="masked-key-code">{{ snapshot.api_key_masked }}</code>
            </el-tag>
            <span class="status-badge-note">个人密钥生效中</span>
          </template>
          <template v-else-if="snapshot?.server_configured">
            <el-tag size="small" type="info" effect="plain">
              未设个人密钥（当前使用系统配置）
            </el-tag>
          </template>
          <template v-else>
            <el-tag size="small" type="warning" effect="light">
              未配置个人密钥（无 AI 降级模式）
            </el-tag>
          </template>
        </section>

        <!-- 快捷服务商预设 -->
        <section class="preset-section" aria-label="快捷服务商预设">
          <div class="section-label-row">
            <span class="section-label">快捷服务商预设</span>
            <span class="section-tip">仅填充端点与推荐模型，不会清空已输入密钥</span>
          </div>
          <div class="preset-chips-row">
            <button
              v-for="preset in PROVIDER_PRESETS"
              :key="preset.id"
              type="button"
              class="preset-chip"
              :class="{ 'is-active': activePresetId === preset.id }"
              :disabled="isBusy"
              @click="applyPreset(preset)"
            >
              {{ preset.label }}
            </button>
          </div>
          <p v-if="activePresetHint" class="preset-hint">{{ activePresetHint }}</p>
        </section>

        <!-- 参数表单 -->
        <el-form label-position="top" class="ai-config-form" @submit.prevent="handleSave">
          <el-form-item label="个人 API 密钥（API Key）">
            <el-input
              v-model="form.api_key"
              type="password"
              show-password
              clearable
              autocomplete="new-password"
              :disabled="isBusy"
              :prefix-icon="Key"
              :placeholder="apiKeyPlaceholder"
            />
          </el-form-item>

          <div
            v-if="snapshot?.has_user_api_key"
            class="clear-key-box"
            :class="{ 'is-active': form.clear_api_key }"
          >
            <div class="clear-key-control">
              <el-switch v-model="form.clear_api_key" :disabled="isBusy" />
              <span class="clear-key-label">清空个人密钥</span>
            </div>
            <p v-if="form.clear_api_key" class="clear-key-warn">
              保存后将删除已保存的个人密钥{{
                snapshot?.server_configured ? "（自动回落系统配置）" : "（进入无 AI 降级模式）"
              }}；若直接输入新密钥将自动取消清空
            </p>
          </div>

          <el-form-item label="Base URL（OpenAI 兼容接口地址，可选）">
            <el-input
              ref="baseUrlInputRef"
              v-model="form.base_url"
              clearable
              :disabled="isBusy"
              class="mono-input"
              placeholder="留空则使用默认官方端点，例如 https://api.openai.com/v1"
            />
          </el-form-item>

          <div class="model-fields-grid">
            <el-form-item label="对话模型（LLM Model）">
              <el-input
                v-model="form.llm_model"
                clearable
                :disabled="isBusy"
                class="mono-input"
                :placeholder="llmPlaceholder"
              />
            </el-form-item>

            <el-form-item label="向量模型（Embedding Model）">
              <el-input
                v-model="form.embedding_model"
                clearable
                :disabled="isBusy"
                class="mono-input"
                :placeholder="embeddingPlaceholder"
              />
            </el-form-item>
          </div>

          <el-form-item label="视觉模型（Vision Model，留空自动复用对话模型）">
            <el-input
              v-model="form.vision_model"
              clearable
              :disabled="isBusy"
              class="mono-input"
              placeholder="留空将自动复用对话模型"
            />
          </el-form-item>
        </el-form>

        <!-- 表单/保存报错 -->
        <el-alert
          v-if="formError"
          type="error"
          :title="formError"
          :closable="false"
          show-icon
        />

        <!-- 测试连接内联结果区 -->
        <div
          v-if="testResult"
          class="test-result-box"
          :class="testResult.ok ? 'is-success' : 'is-fail'"
          role="status"
          aria-live="polite"
        >
          <el-icon class="test-result-icon">
            <CircleCheckFilled v-if="testResult.ok" />
            <WarningFilled v-else />
          </el-icon>
          <div class="test-result-content">
            <div class="test-result-title">
              <span>{{ testResult.ok ? "连接成功" : "连接测试未通过" }}</span>
              <span v-if="testResult.ok" class="test-result-meta">
                模型：{{ testResult.model || "默认模型" }} · 耗时 {{ testResult.latency_ms }} ms
              </span>
            </div>
            <p class="test-result-detail">{{ testResult.detail }}</p>
          </div>
        </div>
      </template>
    </div>

    <template #footer>
      <div class="ai-config-footer">
        <el-button
          plain
          type="primary"
          class="footer-test-btn"
          :loading="testing"
          :disabled="isBusy || loading || Boolean(loadError)"
          @click="handleTestConnection"
        >
          测试连接
        </el-button>

        <div class="footer-right-actions">
          <el-button :disabled="isBusy" @click="handleCancel">取消</el-button>
          <el-button
            type="primary"
            :loading="saving"
            :disabled="isBusy || loading || Boolean(loadError)"
            @click="handleSave"
          >
            保存配置
          </el-button>
        </div>
      </div>
    </template>
  </el-dialog>
</template>

<style scoped>
.ai-config-body {
  max-height: min(64dvh, 540px);
  overflow-y: auto;
  overscroll-behavior: contain;
  padding-right: 2px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.ai-config-skeleton {
  padding: 8px 2px;
}

.ai-config-load-error {
  padding: 28px 16px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  align-items: center;
  text-align: center;
  gap: 10px;
}

.load-error-icon {
  font-size: 28px;
  color: var(--pkm-amber);
}

.load-error-text {
  margin: 0;
  font-size: 13px;
  color: var(--pkm-ink-secondary);
  line-height: 1.5;
}

.key-status-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
  padding: 10px 12px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
}

.key-status-row :deep(.el-tag) {
  max-width: 100%;
  height: auto;
  white-space: normal;
  word-break: break-all;
  line-height: 1.4;
  padding-top: 3px;
  padding-bottom: 3px;
}

.masked-key-code {
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  font-size: 11.5px;
}

.status-badge-note {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
}

.preset-section {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.section-label-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 6px;
}

.section-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.section-tip {
  font-size: 11px;
  color: var(--pkm-ink-muted);
}

.preset-chips-row {
  display: flex;
  flex-wrap: wrap;
  gap: 7px;
}

.preset-chip {
  border: 1px solid var(--pkm-border-strong);
  background-color: var(--pkm-bg-list);
  color: var(--pkm-ink-secondary);
  font-size: 12px;
  font-weight: 500;
  padding: 5px 11px;
  border-radius: 999px;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.preset-chip:hover:not(:disabled) {
  border-color: var(--pkm-accent-border);
  color: var(--pkm-accent);
  background-color: var(--pkm-accent-soft);
}

.preset-chip.is-active {
  background-color: var(--pkm-active-bg);
  border-color: var(--pkm-accent);
  color: var(--pkm-accent);
}

.preset-chip:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}

.preset-hint {
  margin: 0;
  font-size: 12px;
  color: var(--pkm-ink-secondary);
  line-height: 1.45;
}

.ai-config-form :deep(.el-form-item) {
  margin-bottom: 12px;
}

.ai-config-form :deep(.el-form-item:last-child) {
  margin-bottom: 0;
}

.ai-config-form :deep(.el-form-item__label) {
  padding-bottom: 4px;
  font-size: 13px;
  color: var(--pkm-ink-primary);
}

.mono-input :deep(.el-input__inner) {
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
}

.clear-key-box {
  margin-bottom: 12px;
  padding: 10px 12px;
  border-radius: var(--pkm-radius-lg);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  display: flex;
  flex-direction: column;
  gap: 6px;
  transition: border-color 0.16s ease, background-color 0.16s ease;
}

.clear-key-box.is-active {
  background-color: var(--pkm-amber-soft);
  border-color: rgba(180, 105, 30, 0.36);
}

.clear-key-control {
  display: flex;
  align-items: center;
  gap: 8px;
}

.clear-key-label {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
}

.clear-key-warn {
  margin: 0;
  font-size: 12px;
  line-height: 1.45;
  color: var(--pkm-amber);
}

.model-fields-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
}

.test-result-box {
  padding: 10px 12px;
  border-radius: var(--pkm-radius-lg);
  display: flex;
  align-items: flex-start;
  gap: 8px;
  font-size: 12.5px;
  line-height: 1.5;
}

.test-result-box.is-success {
  background-color: var(--pkm-success-soft);
  border: 1px solid rgba(35, 122, 87, 0.28);
  color: var(--el-color-success-dark-2);
}

.test-result-box.is-fail {
  background-color: var(--pkm-danger-soft);
  border: 1px solid rgba(184, 59, 59, 0.28);
  color: var(--el-color-danger-dark-2);
}

.test-result-icon {
  font-size: 16px;
  margin-top: 2px;
  flex-shrink: 0;
}

.test-result-box.is-success .test-result-icon {
  color: var(--pkm-success);
}

.test-result-box.is-fail .test-result-icon {
  color: var(--pkm-danger);
}

.test-result-content {
  min-width: 0;
  flex: 1;
}

.test-result-title {
  display: flex;
  align-items: baseline;
  flex-wrap: wrap;
  gap: 6px;
  font-weight: 600;
}

.test-result-meta {
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  font-weight: 500;
  font-size: 12px;
  opacity: 0.9;
}

.test-result-detail {
  margin: 2px 0 0;
  word-break: break-word;
}

.ai-config-footer {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 8px;
}

.footer-right-actions {
  display: flex;
  align-items: center;
  gap: 8px;
}

.ai-config-footer :deep(.el-button + .el-button) {
  margin-left: 0;
}

@media (max-width: 899px) {
  .ai-config-body {
    max-height: min(60dvh, 480px);
  }

  .model-fields-grid {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }

  .ai-config-footer {
    flex-direction: column;
    align-items: stretch;
  }

  .footer-test-btn {
    width: 100%;
  }

  .footer-right-actions {
    width: 100%;
    display: flex;
    gap: 8px;
  }

  .footer-right-actions :deep(.el-button) {
    flex: 1 1 0;
  }
}
</style>
