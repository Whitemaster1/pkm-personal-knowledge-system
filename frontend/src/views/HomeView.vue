<script setup lang="ts">
import { onMounted } from "vue";
import { useRouter } from "vue-router";
import { Refresh, Document, Connection, Cpu, User, SwitchButton } from "@element-plus/icons-vue";
import { useAppStore } from "@/stores/app";
import { useAuthStore } from "@/stores/auth";

const router = useRouter();
const appStore = useAppStore();
const authStore = useAuthStore();

const milestones = [
  { code: "M0", name: "环境与工程骨架", done: true },
  { code: "M1", name: "多用户认证与隔离", done: true },
  { code: "M2", name: "笔记 / 分类 / 标签", done: false },
  { code: "M3", name: "双端编辑器与附件", done: false },
  { code: "M4", name: "全文搜索与知识图谱", done: false },
  { code: "M5", name: "收藏、回收站与版本", done: false },
  { code: "M6", name: "分享、导出与批量导入", done: false },
  { code: "M7", name: "AI 底座与混合检索 RAG", done: false },
  { code: "M8", name: "自动打标与混合 OCR 拍照", done: false },
  { code: "M9", name: "离线评测与 Docker 多环境", done: false },
];

async function handleLogout() {
  authStore.logout();
  await router.push("/login");
}

onMounted(() => {
  appStore.loadHealth();
});
</script>

<template>
  <div class="pkm-shell">
    <header class="pkm-header">
      <div class="pkm-brand">
        <span class="pkm-logo">PKM</span>
        <div>
          <h1>个人知识管理系统</h1>
          <p class="pkm-sub">
            欢迎回来，<strong>{{ authStore.displayName }}</strong> · PC + 手机双端响应式工作台
          </p>
        </div>
      </div>
      <div class="pkm-actions">
        <el-button :icon="Refresh" :loading="appStore.healthLoading" @click="appStore.loadHealth">
          检测后端
        </el-button>
        <el-button :icon="User" @click="router.push('/profile')">
          个人中心
        </el-button>
        <el-button type="primary" tag="a" href="/api/docs/" target="_blank">
          Swagger 文档
        </el-button>
        <el-button type="danger" plain :icon="SwitchButton" @click="handleLogout">
          退出
        </el-button>
      </div>
    </header>

    <main class="pkm-main">
      <el-card class="status-card" shadow="never">
        <template #header>
          <div class="card-title">
            <el-icon><Connection /></el-icon>
            <span>系统运行状态（/api/health/）</span>
          </div>
        </template>

        <el-alert
          v-if="appStore.healthError"
          :title="appStore.healthError"
          type="warning"
          show-icon
          :closable="false"
        />

        <div v-else-if="appStore.health" class="status-grid">
          <div class="metric">
            <span class="label">服务状态</span>
            <el-tag :type="appStore.health.status === 'ok' ? 'success' : 'warning'">
              {{ appStore.health.status }} (v{{ appStore.health.version }})
            </el-tag>
          </div>
          <div class="metric">
            <span class="label">数据库引擎</span>
            <el-tag type="info">{{ appStore.health.database }}</el-tag>
          </div>
          <div class="metric">
            <span class="label">云端 AI 接口</span>
            <el-tag :type="appStore.health.ai_configured ? 'success' : 'info'">
              {{ appStore.health.ai_configured ? "已配置" : "未配置（已优雅降级）" }}
            </el-tag>
          </div>
          <div class="metric">
            <span class="label">本地 OCR 引擎</span>
            <el-tag :type="appStore.health.ocr_available ? 'success' : 'info'">
              {{ appStore.health.ocr_available ? "就绪" : "待 M8 安装" }}
            </el-tag>
          </div>
        </div>
      </el-card>

      <el-card class="roadmap-card" shadow="never">
        <template #header>
          <div class="card-title">
            <el-icon><Cpu /></el-icon>
            <span>分阶段交付路线</span>
          </div>
        </template>
        <div class="milestone-grid">
          <div
            v-for="item in milestones"
            :key="item.code"
            class="milestone-item"
            :class="{ 'is-done': item.done }"
          >
            <div class="m-top">
              <strong>{{ item.code }}</strong>
              <el-tag size="small" :type="item.done ? 'success' : 'info'">
                {{ item.done ? "已完成" : "规划中" }}
              </el-tag>
            </div>
            <div class="m-name">{{ item.name }}</div>
          </div>
        </div>
      </el-card>

      <el-card shadow="never">
        <template #header>
          <div class="card-title">
            <el-icon><Document /></el-icon>
            <span>下一步</span>
          </div>
        </template>
        <p class="next-tip">
          M1 已完成多用户注册/登录、JWT 自动刷新、个人中心与密码修改。接下来将进入 M2：分类树、标签、笔记 CRUD、多用户数据隔离、新手《上手指南》笔记与双端工作台布局。
        </p>
      </el-card>
    </main>
  </div>
</template>

<style scoped>
.pkm-shell {
  max-width: 1080px;
  margin: 0 auto;
  padding: 20px 16px 40px;
}

.pkm-header {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 20px;
  padding: 18px 20px;
  background: #ffffff;
  border-radius: 12px;
  border: 1px solid #e5e7eb;
}

.pkm-brand {
  display: flex;
  align-items: center;
  gap: 14px;
}

.pkm-logo {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 44px;
  height: 44px;
  border-radius: 10px;
  background: #2563eb;
  color: #ffffff;
  font-weight: 700;
  letter-spacing: 0.5px;
}

.pkm-brand h1 {
  margin: 0;
  font-size: 1.25rem;
  color: #111827;
}

.pkm-sub {
  margin: 4px 0 0;
  font-size: 0.875rem;
  color: #6b7280;
}

.pkm-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
}

.pkm-main {
  display: flex;
  flex-direction: column;
  gap: 16px;
}

.card-title {
  display: flex;
  align-items: center;
  gap: 8px;
  font-weight: 600;
}

.status-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
  gap: 14px;
}

.metric {
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 12px;
  border-radius: 8px;
  background: #f9fafb;
}

.metric .label {
  font-size: 0.8rem;
  color: #6b7280;
}

.milestone-grid {
  display: grid;
  grid-template-columns: repeat(auto-fill, minmax(190px, 1fr));
  gap: 12px;
}

.milestone-item {
  padding: 12px;
  border-radius: 8px;
  border: 1px solid #e5e7eb;
  background: #ffffff;
}

.milestone-item.is-done {
  border-color: #bbf7d0;
  background: #f0fdf4;
}

.m-top {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
}

.m-name {
  font-size: 0.9rem;
  color: #374151;
}

.next-tip {
  margin: 0;
  color: #4b5563;
  line-height: 1.6;
}

@media (max-width: 640px) {
  .pkm-shell {
    padding: 12px 10px 28px;
  }

  .pkm-header {
    padding: 14px;
  }

  .pkm-actions {
    width: 100%;
  }

  .pkm-actions > * {
    flex: 1 1 45%;
    margin-left: 0 !important;
  }
}
</style>
