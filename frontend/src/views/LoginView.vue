<script setup lang="ts">
import { reactive, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { User, Lock } from "@element-plus/icons-vue";
import { useAuthStore } from "@/stores/auth";

const route = useRoute();
const router = useRouter();
const authStore = useAuthStore();

const formRef = ref<FormInstance>();
const loading = ref(false);
const form = reactive({
  username: "",
  password: "",
});

const rules: FormRules = {
  username: [{ required: true, message: "请输入用户名", trigger: "blur" }],
  password: [{ required: true, message: "请输入密码", trigger: "blur" }],
};

async function handleSubmit() {
  if (!formRef.value) return;
  const valid = await formRef.value.validate().catch(() => false);
  if (!valid) return;

  loading.value = true;
  try {
    await authStore.login(form);
    ElMessage.success("登录成功");
    const redirect = typeof route.query.redirect === "string" ? route.query.redirect : "/";
    await router.push(redirect);
  } catch (err: unknown) {
    const detail = (err as { response?: { data?: { detail?: string } } })?.response?.data?.detail;
    ElMessage.error(detail || "用户名或密码错误");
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
          <h1 class="brand-title">沉静沉淀每一份思考</h1>
          <p class="brand-desc">
            集私人笔记、双链图谱与可溯源检索于一体，让零散灵感与长期研究安静有序地生长。
          </p>
        </div>

        <p class="brand-footnote">
          本地优先的私人知识工作台，支持桌面端与移动端同步阅读和记录。
        </p>
      </div>
    </aside>

    <main class="auth-form-pane">
      <div class="auth-form-box">
        <header class="auth-header">
          <h2 class="auth-title">登录个人知识库</h2>
          <p class="auth-subtitle">输入账号凭证以进入你的私人书房</p>
        </header>

        <el-form
          ref="formRef"
          :model="form"
          :rules="rules"
          label-position="top"
          @submit.prevent="handleSubmit"
        >
          <el-form-item label="用户名" prop="username">
            <el-input
              v-model="form.username"
              placeholder="请输入用户名"
              :prefix-icon="User"
              size="large"
              autocomplete="username"
            />
          </el-form-item>

          <el-form-item label="密码" prop="password">
            <el-input
              v-model="form.password"
              type="password"
              placeholder="请输入密码"
              :prefix-icon="Lock"
              size="large"
              show-password
              autocomplete="current-password"
            />
          </el-form-item>

          <el-button
            type="primary"
            native-type="submit"
            size="large"
            :loading="loading"
            class="submit-btn"
          >
            登录
          </el-button>
        </el-form>

        <div class="auth-footer">
          还没有账号？
          <router-link to="/register">立即注册</router-link>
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
  padding: 40px 32px;
  min-width: 0;
}

.auth-form-box {
  width: 100%;
  max-width: 400px;
}

.auth-header {
  margin-bottom: 24px;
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

.submit-btn {
  width: 100%;
  margin-top: 8px;
}

.auth-footer {
  margin-top: 20px;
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
    padding: 24px 20px 32px;
  }

  .auth-form-box {
    max-width: 100%;
  }

  .auth-header {
    margin-bottom: 18px;
  }

  .auth-title {
    font-size: 1.3rem;
  }
}
</style>
