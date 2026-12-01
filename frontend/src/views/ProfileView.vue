<script setup lang="ts">
import { onMounted, reactive, ref } from "vue";
import { useRouter } from "vue-router";
import { ElMessage, type FormInstance, type FormRules } from "element-plus";
import { ArrowLeft, SwitchButton } from "@element-plus/icons-vue";
import { changePasswordApi } from "@/api/auth";
import { useAuthStore } from "@/stores/auth";

const router = useRouter();
const authStore = useAuthStore();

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

onMounted(async () => {
  if (!authStore.user) {
    await authStore.fetchMe();
  }
  syncFromStore();
});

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
  authStore.logout();
  await router.push("/login");
}
</script>

<template>
  <div class="profile-shell">
    <header class="profile-header">
      <el-button :icon="ArrowLeft" @click="router.push('/')">返回工作台</el-button>
      <h2>个人中心</h2>
      <el-button type="danger" plain :icon="SwitchButton" @click="handleLogout">
        退出登录
      </el-button>
    </header>

    <div class="profile-grid">
      <el-card shadow="never">
        <template #header>
          <strong>个人资料与 AI 偏好</strong>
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
              <span class="switch-desc">无标签笔记保存时自动推荐并补全标签（M8 接入 AI 后生效）</span>
            </div>
          </el-form-item>

          <el-button type="primary" native-type="submit" :loading="profileSaving">
            保存资料
          </el-button>
        </el-form>
      </el-card>

      <el-card shadow="never">
        <template #header>
          <strong>账号安全 · 修改密码</strong>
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
    </div>
  </div>
</template>

<style scoped>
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
  margin-bottom: 20px;
  padding: 14px 18px;
  background: #ffffff;
  border-radius: 12px;
  border: 1px solid #e5e7eb;
}

.profile-header h2 {
  margin: 0;
  font-size: 1.15rem;
}

.profile-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(300px, 1fr));
  gap: 16px;
}

.switch-row {
  display: flex;
  align-items: center;
  gap: 10px;
}

.switch-desc {
  font-size: 0.85rem;
  color: #6b7280;
  line-height: 1.4;
}
</style>
