<script setup lang="ts">
import { computed, onMounted, onUnmounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { ArrowLeft, Key, Refresh, SwitchButton } from "@element-plus/icons-vue";
import { getAiConfig, parseAxiosAiError, type AiConfigResponse } from "@/api/ai";
import { changePasswordApi } from "@/api/auth";
import AiConfigDialog from "@/components/workbench/AiConfigDialog.vue";
import { useAuthStore } from "@/stores/auth";

const router = useRouter();
const authStore = useAuthStore();

const aiConfig = ref<AiConfigResponse | null>(null);
const aiConfigLoading = ref(false);
const aiConfigError = ref<string | null>(null);
const aiConfigDialogVisible = ref(false);
let aiConfigSeq = 0;
let isUnmounted = false;

const aiStatusTagMeta = computed(() => {
  const cfg = aiConfig.value;
  if (!cfg) {
    return { label: "检测中", type: "info" as const };
  }
  if (cfg.source === "user") {
    return { label: "个人密钥已启用", type: "success" as const };
  }
  if (cfg.source === "server") {
    return { label: "使用系统全局", type: "info" as const };
  }
  return { label: "未配置", type: "warning" as const };
});

const profileSaving = ref(false);
const profileForm = reactive({
  username: "",
  email: "",
  nickname: "",
  bio: "",
  auto_tag_on_save: false,
});

const pwdFormRef = ref<FormInstance>();
const pwdSaving = ref(false);
const pwdForm = reactive({
  old_password: "",
  new_password: "",
  new_password_confirm: "",
});

const pwdRules: FormRules = {
  old_password: [{ required: true, message: "请输入原密码", trigger: "blur" }],
  new_password: [
    { required: true, message: "请输入新密码", trigger: "blur" },
    { min: 6, message: "新密码至少 6 位", trigger: "blur" },
  ],
  new_password_confirm: [
    { required: true, message: "请确认新密码", trigger: "blur" },
    {
      validator: (_rule, value, callback) => {
        if (value !== pwdForm.new_password) {
          callback(new Error("两次输入的新密码不一致"));
        } else {
          callback();
        }
      },
      trigger: "blur",
    },
  ],
};

function syncFromStore() {
  if (!authStore.user) return;
  profileForm.username = authStore.user.username;
  profileForm.email = authStore.user.email;
  profileForm.nickname = authStore.user.nickname;
  profileForm.bio = authStore.user.bio;
  profileForm.auto_tag_on_save = authStore.user.auto_tag_on_save;
}

async function loadAiConfig() {
  const seq = ++aiConfigSeq;
  aiConfigLoading.value = true;
  aiConfigError.value = null;
  try {
    const res = await getAiConfig();
    if (isUnmounted || seq !== aiConfigSeq) return;
    aiConfig.value = res;
  } catch (err: unknown) {
    if (isUnmounted || seq !== aiConfigSeq) return;
    aiConfigError.value = parseAxiosAiError(err, "加载 AI 配置失败").message;
  } finally {
    if (!isUnmounted && seq === aiConfigSeq) {
      aiConfigLoading.value = false;
    }
  }
}

onMounted(async () => {
  void loadAiConfig();
  if (!authStore.user) {
    await authStore.fetchMe();
  }
  syncFromStore();
});

onUnmounted(() => {
  isUnmounted = true;
  aiConfigSeq += 1;
});

function handleAiConfigSaved(updated: AiConfigResponse) {
  aiConfig.value = updated;
  aiConfigError.value = null;
}

async function handleSaveProfile() {
  profileSaving.value = true;
  try {
    await authStore.updateMe({
      email: profileForm.email,
      nickname: profileForm.nickname,
      bio: profileForm.bio,
      auto_tag_on_save: profileForm.auto_tag_on_save,
    });
    ElMessage.success("个人资料已更新");
  } catch {
    ElMessage.error("更新失败，请检查邮箱格式或输入内容");
  } finally {
    profileSaving.value = false;
  }
}

async function handleChangePassword() {
  if (!pwdFormRef.value) return;
  const valid = await pwdFormRef.value.validate().catch(() => false);
  if (!valid) return;

  pwdSaving.value = true;
  try {
    await changePasswordApi(pwdForm);
    ElMessage.success("密码修改成功，下次登录请使用新密码");
    pwdForm.old_password = "";
    pwdForm.new_password = "";
    pwdForm.new_password_confirm = "";
  } catch (err: unknown) {
    const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
    const msg = data ? String(Object.values(data).flat()[0] ?? "密码修改失败") : "密码修改失败";
    ElMessage.error(msg);
  } finally {
    pwdSaving.value = false;
  }
}

async function handleLogout() {
  aiConfig.value = null;
  authStore.logout();
  await router.push("/login");
}
</script>

<template>
  <div class="profile-page">
    <div class="profile-shell">
      <header class="profile-header">
        <el-button :icon="ArrowLeft" @click="router.push('/')">返回工作台</el-button>
        <h1 class="profile-title">个人中心</h1>
        <el-button type="danger" plain :icon="SwitchButton" @click="handleLogout">
          退出登录
        </el-button>
      </header>

      <div class="profile-grid">
        <el-card shadow="never">
          <template #header>
            <strong class="card-heading">个人资料与 AI 偏好</strong>
          </template>

          <el-form label-position="top" @submit.prevent="handleSaveProfile">
            <el-form-item label="用户名">
              <el-input v-model="profileForm.username" disabled />
            </el-form-item>

            <el-form-item label="昵称">
              <el-input v-model="profileForm.nickname" placeholder="显示名称" />
            </el-form-item>

            <el-form-item label="邮箱">
              <el-input v-model="profileForm.email" placeholder="example@domain.com" />
            </el-form-item>

            <el-form-item label="个人简介">
              <el-input
                v-model="profileForm.bio"
                type="textarea"
                :rows="3"
                maxlength="200"
                show-word-limit
                placeholder="一句话介绍自己或学习方向"
              />
            </el-form-item>

            <el-form-item label="自动打标签偏好">
              <div class="switch-row">
                <el-switch v-model="profileForm.auto_tag_on_save" />
                <span class="switch-desc">无标签笔记保存时自动推荐并补全标签（配置个人或全局 AI 密钥后生效）</span>
              </div>
            </el-form-item>

            <el-button type="primary" native-type="submit" :loading="profileSaving">
              保存资料
            </el-button>
          </el-form>
        </el-card>

        <el-card shadow="never">
          <template #header>
            <strong class="card-heading">账号安全与修改密码</strong>
          </template>

          <el-form
            ref="pwdFormRef"
            :model="pwdForm"
            :rules="pwdRules"
            label-position="top"
            @submit.prevent="handleChangePassword"
          >
            <el-form-item label="原密码" prop="old_password">
              <el-input v-model="pwdForm.old_password" type="password" show-password />
            </el-form-item>

            <el-form-item label="新密码" prop="new_password">
              <el-input v-model="pwdForm.new_password" type="password" show-password />
            </el-form-item>

            <el-form-item label="确认新密码" prop="new_password_confirm">
              <el-input v-model="pwdForm.new_password_confirm" type="password" show-password />
            </el-form-item>

            <el-button type="primary" native-type="submit" :loading="pwdSaving">
              更新密码
            </el-button>
          </el-form>
        </el-card>

        <el-card shadow="never" class="ai-config-card">
          <template #header>
            <div class="ai-card-header">
              <div class="ai-card-title-group">
                <strong class="card-heading">AI 模型与 API 密钥</strong>
                <el-tag
                  size="small"
                  effect="light"
                  :type="aiStatusTagMeta.type"
                >
                  {{ aiStatusTagMeta.label }}
                </el-tag>
              </div>
              <el-button
                type="primary"
                plain
                size="small"
                :icon="Key"
                @click="aiConfigDialogVisible = true"
              >
                配置 / 修改密钥
              </el-button>
            </div>
          </template>

          <div v-if="aiConfigLoading && !aiConfig" class="ai-config-skeleton">
            <el-skeleton :rows="3" animated />
          </div>

          <div v-else-if="aiConfigError && !aiConfig" class="ai-config-error-box">
            <el-alert type="warning" :title="aiConfigError" :closable="false" show-icon />
            <el-button size="small" plain :icon="Refresh" @click="loadAiConfig">
              重新加载
            </el-button>
          </div>

          <div v-else-if="aiConfig" class="ai-meta-grid">
            <div class="ai-meta-item">
              <span class="ai-meta-label">个人密钥状态</span>
              <div class="ai-meta-value">
                <code v-if="aiConfig.has_user_api_key" class="masked-key-badge">
                  {{ aiConfig.api_key_masked }}
                </code>
                <span v-else-if="aiConfig.server_configured" class="ai-meta-muted">
                  未设置个人密钥（正使用服务端全局配置）
                </span>
                <span v-else class="ai-meta-muted">
                  未配置（当前处于无 AI 降级模式）
                </span>
              </div>
            </div>

            <div class="ai-meta-item">
              <span class="ai-meta-label">自定义 Base URL</span>
              <div class="ai-meta-value">
                <span v-if="aiConfig.base_url" class="ai-meta-url">{{ aiConfig.base_url }}</span>
                <span v-else class="ai-meta-muted">默认（未覆盖）</span>
              </div>
            </div>

            <div class="ai-meta-item">
              <span class="ai-meta-label">生效对话模型</span>
              <div class="ai-meta-value">
                <span v-if="aiConfig.effective_llm_model">{{ aiConfig.effective_llm_model }}</span>
                <span v-else class="ai-meta-muted">未指定</span>
              </div>
            </div>

            <div class="ai-meta-item">
              <span class="ai-meta-label">生效向量模型</span>
              <div class="ai-meta-value">
                <span v-if="aiConfig.effective_embedding_model">
                  {{ aiConfig.effective_embedding_model }}
                </span>
                <span v-else class="ai-meta-muted">未指定</span>
              </div>
            </div>

            <div class="ai-meta-item">
              <span class="ai-meta-label">生效视觉模型</span>
              <div class="ai-meta-value">
                <span v-if="aiConfig.effective_vision_model">
                  {{ aiConfig.effective_vision_model }}
                </span>
                <span v-else class="ai-meta-muted">复用对话模型</span>
              </div>
            </div>
          </div>
        </el-card>
      </div>

      <AiConfigDialog
        v-model:visible="aiConfigDialogVisible"
        @saved="handleAiConfigSaved"
      />
    </div>
  </div>
</template>

<style scoped>
.profile-page {
  min-height: 100vh;
  min-height: 100dvh;
  background-color: var(--pkm-bg-list);
  color: var(--pkm-ink-primary);
}

.profile-shell {
  max-width: 960px;
  margin: 0 auto;
  padding: 20px 16px 40px;
}

.profile-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  margin-bottom: 18px;
  padding: 12px 18px;
  background-color: var(--pkm-bg-paper);
  border-radius: var(--pkm-radius-lg);
  border: 1px solid var(--pkm-border);
}

.profile-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 1.25rem;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.profile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(300px, 100%), 1fr));
  gap: 16px;
}

.profile-grid > * {
  min-width: 0;
}

.card-heading {
  font-size: 14px;
  font-weight: 600;
  color: var(--pkm-ink-primary);
}

.ai-config-card {
  grid-column: 1 / -1;
}

.ai-card-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
}

.ai-card-title-group {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 8px;
}

.ai-config-skeleton {
  padding: 4px 0;
}

.ai-config-error-box {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 10px;
}

.ai-meta-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(210px, 100%), 1fr));
  gap: 12px;
}

.ai-meta-item {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 10px 12px;
  border-radius: var(--pkm-radius-md);
  background-color: var(--pkm-bg-list);
  border: 1px solid var(--pkm-border);
  min-width: 0;
}

.ai-meta-label {
  font-size: 12px;
  color: var(--pkm-ink-secondary);
}

.ai-meta-value {
  font-size: 13px;
  font-weight: 500;
  color: var(--pkm-ink-primary);
  font-variant-numeric: tabular-nums;
  word-break: break-word;
}

.ai-meta-muted {
  color: var(--pkm-ink-muted);
  font-weight: 400;
}

.ai-meta-url {
  word-break: break-all;
}

.masked-key-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-success-soft);
  color: var(--pkm-success);
  font-family: var(--pkm-font-mono);
  font-variant-numeric: tabular-nums;
  font-size: 12.5px;
}

.switch-row {
  display: flex;
  align-items: flex-start;
  gap: 10px;
}

.switch-desc {
  font-size: 0.85rem;
  color: var(--pkm-ink-secondary);
  line-height: 1.45;
}

@media (max-width: 899px) {
  .profile-shell {
    padding: 14px 12px 28px;
  }

  .profile-header {
    padding: 10px 12px;
    gap: 8px;
    flex-wrap: wrap;
  }

  .profile-title {
    font-size: 1.08rem;
  }
}
</style>
