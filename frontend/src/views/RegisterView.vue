<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { useAuthStore } from "@/stores/auth";

const router = useRouter();
const authStore = useAuthStore();

const formRef = ref<FormInstance>();
const loading = ref(false);
const form = reactive({
  username: "",
  nickname: "",
  email: "",
  password: "",
  password_confirm: "",
});

const rules: FormRules = {
  username: [
    { required: true, message: "请输入用户名", trigger: "blur" },
    { min: 3, max: 30, message: "用户名长度需为 3~30 位", trigger: "blur" },
  ],
  email: [{ type: "email", message: "邮箱格式不正确", trigger: "blur" }],
  password: [
    { required: true, message: "请输入密码", trigger: "blur" },
    { min: 6, message: "密码至少 6 位", trigger: "blur" },
  ],
  password_confirm: [
    { required: true, message: "请再次输入密码", trigger: "blur" },
    {
      validator: (_rule, value, callback) => {
        if (value !== form.password) {
          callback(new Error("两次输入的密码不一致"));
        } else {
          callback();
        }
      },
      trigger: "blur",
    },
  ],
};

function extractApiError(err: unknown): string {
  const data = (err as { response?: { data?: Record<string, unknown> } })?.response?.data;
  if (!data) return "注册失败，请检查输入";
  for (const val of Object.values(data)) {
    if (Array.isArray(val) && val.length > 0) return String(val[0]);
    if (typeof val === "string") return val;
  }
  return "注册失败，请检查输入";
}

async function handleSubmit() {
  if (!formRef.value) return;
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) return;

  loading.value = true;
  try {
    await authStore.register(form);
    ElMessage.success("注册成功，欢迎使用 PKM");
    await router.push("/");
  } catch (err) {
    ElMessage.error(extractApiError(err));
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div class="auth-page">
    <aside class="auth-brand-pane" aria-label="品牌介绍">
      <div class="brand-inner">
        <div class="brand-mark">
          <span class="brand-seal">PKM</span>
          <span class="brand-name">青石书房</span>
        </div>

        <div class="brand-copy">
          <h1 class="brand-title">开启你的私人知识书房</h1>
          <p class="brand-desc">
            独立的数据空间、可溯源的语义检索与清晰的双链图谱，陪伴每一次深度思考与整理。
          </p>
        </div>

        <p class="brand-footnote">
          每位成员拥有相互隔离的笔记库与密钥偏好配置，随时安全导出与归档。
        </p>
      </div>
    </aside>

    <main class="auth-form-pane">
      <div class="auth-form-box">
        <header class="auth-header">
          <h2 class="auth-title">创建个人账号</h2>
          <p class="auth-subtitle">拥有独立的知识空间、双链图谱与智能问答</p>
        </header>

        <el-form
          ref="formRef"
          :model="form"
          :rules="rules"
          label-position="top"
          class="register-form"
          @submit.prevent="handleSubmit"
        >
          <el-form-item label="用户名" prop="username">
            <el-input v-model="form.username" placeholder="3~30 位字母/数字/下划线" autocomplete="username" />
          </el-form-item>

          <el-form-item label="昵称（选填）" prop="nickname">
            <el-input v-model="form.nickname" placeholder="怎么称呼你" />
          </el-form-item>

          <el-form-item label="邮箱（选填）" prop="email">
            <el-input v-model="form.email" placeholder="example@domain.com" autocomplete="email" />
          </el-form-item>

          <el-form-item label="密码" prop="password">
            <el-input
              v-model="form.password"
              type="password"
              placeholder="至少 6 位，建议字母+数字组合"
              show-password
              autocomplete="new-password"
            />
          </el-form-item>

          <el-form-item label="确认密码" prop="password_confirm">
            <el-input
              v-model="form.password_confirm"
              type="password"
              placeholder="再次输入密码"
              show-password
              autocomplete="new-password"
            />
          </el-form-item>

          <el-button
            type="primary"
            native-type="submit"
            size="large"
            :loading="loading"
            class="submit-btn"
          >
            注册并登录
          </el-button>
        </el-form>

        <div class="auth-footer">
          已有账号？
          <router-link to="/login">返回登录</router-link>
        </div>
      </div>
    </main>
  </div>
</template>

<style scoped>
.auth-page {
  min-height: 100vh;
  min-height: 100dvh;
  display: grid;
  grid-template-columns: minmax(360px, 44%) minmax(0, 1fr);
  background-color: var(--pkm-bg-paper);
  color: var(--pkm-ink-primary);
}

.auth-brand-pane {
  background-color: #162C36;
  border-right: 1px solid rgba(30, 90, 110, 0.35);
  padding: 48px 44px;
  display: flex;
  flex-direction: column;
  justify-content: center;
  min-width: 0;
}

.brand-inner {
  width: 100%;
  max-width: 400px;
  margin: 0 auto;
  display: flex;
  flex-direction: column;
  gap: 32px;
}

.brand-mark {
  display: inline-flex;
  align-items: center;
  gap: 10px;
}

.brand-seal {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  padding: 5px 10px;
  border-radius: var(--pkm-radius-sm);
  background-color: var(--pkm-accent);
  border: 1px solid rgba(238, 241, 244, 0.22);
  color: #FDFDFC;
  font-family: var(--pkm-font-mono);
  font-size: 12px;
  font-weight: 600;
  letter-spacing: 0.04em;
}

.brand-name {
  font-size: 15px;
  font-weight: 600;
  color: #EEF1F4;
}

.brand-copy {
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.brand-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: clamp(1.65rem, 2.5vw, 2.1rem);
  font-weight: 600;
  line-height: 1.38;
  letter-spacing: 0.01em;
  color: #FDFDFC;
}

.brand-desc {
  margin: 0;
  font-size: 0.9375rem;
  line-height: 1.75;
  color: rgba(238, 241, 244, 0.82);
  max-width: 34ch;
}

.brand-footnote {
  margin: 0;
  padding-top: 18px;
  border-top: 1px solid rgba(238, 241, 244, 0.12);
  font-size: 0.8125rem;
  line-height: 1.6;
  color: rgba(238, 241, 244, 0.62);
}

.auth-form-pane {
  background-color: var(--pkm-bg-paper);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 36px 32px;
  min-width: 0;
}

.auth-form-box {
  width: 100%;
  max-width: 420px;
}

.auth-header {
  margin-bottom: 20px;
}

.auth-title {
  margin: 0;
  font-family: var(--pkm-font-serif);
  font-size: 1.45rem;
  font-weight: 600;
  line-height: 1.35;
  color: var(--pkm-ink-primary);
}

.auth-subtitle {
  margin: 6px 0 0;
  font-size: 0.875rem;
  line-height: 1.5;
  color: var(--pkm-ink-secondary);
}

.register-form :deep(.el-form-item) {
  margin-bottom: 14px;
}

.submit-btn {
  width: 100%;
  margin-top: 6px;
}

.auth-footer {
  margin-top: 18px;
  text-align: center;
  font-size: 0.9rem;
  color: var(--pkm-ink-secondary);
}

.auth-footer a {
  color: var(--pkm-accent);
  text-decoration: none;
  font-weight: 500;
}

.auth-footer a:hover {
  color: var(--pkm-accent-hover);
  text-decoration: underline;
}

@media (max-width: 899px) {
  .auth-page {
    grid-template-columns: 1fr;
    grid-template-rows: auto 1fr;
  }

  .auth-brand-pane {
    padding: 20px 20px 18px;
    border-right: none;
    border-bottom: 1px solid rgba(30, 90, 110, 0.35);
  }

  .brand-inner {
    max-width: 100%;
    gap: 10px;
  }

  .brand-copy {
    gap: 6px;
  }

  .brand-title {
    font-size: 1.3rem;
  }

  .brand-desc {
    font-size: 0.85rem;
    line-height: 1.55;
    max-width: none;
  }

  .brand-footnote {
    display: none;
  }

  .auth-form-pane {
    align-items: flex-start;
    padding: 22px 20px 32px;
  }

  .auth-form-box {
    max-width: 100%;
  }

  .auth-header {
    margin-bottom: 16px;
  }

  .auth-title {
    font-size: 1.3rem;
  }
}
</style>
