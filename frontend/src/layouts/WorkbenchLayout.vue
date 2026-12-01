<script setup lang="ts">
import {
  Document,
  EditPen,
  FolderOpened,
  SwitchButton,
  User,
} from "@element-plus/icons-vue";
import type { MobileTab } from "@/stores/notes";

defineProps<{
  mobileTab: MobileTab;
  isMobile: boolean;
  isDirty: boolean;
  breadcrumb: string;
  displayName: string;
  healthStatus: "ok" | "degraded" | "error" | "unknown";
  healthLoading?: boolean;
}>();

defineEmits<{
  switchTab: [tab: MobileTab];
  openStatus: [];
  goProfile: [];
  logout: [];
}>();
</script>

<template>
  <div class="wb-shell">
    <header class="wb-header">
      <div class="wb-header-left">
        <span class="wb-logo">PKM</span>
        <span class="wb-brand-title">工作台</span>
        <span class="wb-sep">/</span>
        <span class="wb-breadcrumb" :title="breadcrumb">{{ breadcrumb }}</span>
      </div>

      <div class="wb-header-actions">
        <el-button
          size="small"
          :loading="healthLoading"
          title="系统运行状态"
          @click="$emit('openStatus')"
        >
          <span class="status-dot" :class="'is-' + healthStatus" />
          <span class="btn-text">状态</span>
        </el-button>

        <el-button
          size="small"
          tag="a"
          href="/api/docs/"
          target="_blank"
          rel="noopener noreferrer"
          :icon="Document"
          title="Swagger API 文档"
        >
          <span class="btn-text">API 文档</span>
        </el-button>

        <el-button
          size="small"
          :icon="User"
          :title="displayName"
          @click="$emit('goProfile')"
        >
          <span class="btn-text">{{ displayName }}</span>
        </el-button>

        <el-button
          size="small"
          type="danger"
          plain
          :icon="SwitchButton"
          title="退出登录"
          @click="$emit('logout')"
        >
          <span class="btn-text">退出</span>
        </el-button>
      </div>
    </header>

    <div class="wb-body">
      <aside v-show="!isMobile || mobileTab === 'nav'" class="wb-sidebar">
        <slot name="sidebar" />
      </aside>

      <section v-show="!isMobile || mobileTab === 'list'" class="wb-list">
        <slot name="list" />
      </section>

      <main v-show="!isMobile || mobileTab === 'editor'" class="wb-editor">
        <slot name="editor" />
      </main>
    </div>

    <nav v-if="isMobile" class="wb-bottom-nav" aria-label="移动端主导航">
      <button
        type="button"
        class="wb-nav-btn"
        :class="{ 'is-active': mobileTab === 'nav' }"
        @click="$emit('switchTab', 'nav')"
      >
        <el-icon><FolderOpened /></el-icon>
        <span>目录</span>
      </button>

      <button
        type="button"
        class="wb-nav-btn"
        :class="{ 'is-active': mobileTab === 'list' }"
        @click="$emit('switchTab', 'list')"
      >
        <el-icon><Document /></el-icon>
        <span>笔记</span>
      </button>

      <button
        type="button"
        class="wb-nav-btn"
        :class="{ 'is-active': mobileTab === 'editor' }"
        @click="$emit('switchTab', 'editor')"
      >
        <span class="nav-icon-wrap">
          <el-icon><EditPen /></el-icon>
          <span v-if="isDirty" class="dirty-dot" title="有未保存修改" />
        </span>
        <span>编辑</span>
      </button>
    </nav>
  </div>
</template>

<style scoped>
.wb-shell {
  height: 100vh;
  height: 100dvh;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: #f3f4f6;
}

.wb-header {
  height: 52px;
  flex-shrink: 0;
  padding: 0 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background-color: #ffffff;
  border-bottom: 1px solid #e5e7eb;
}

.wb-header-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.wb-logo {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  flex-shrink: 0;
  border-radius: 7px;
  background-color: #2563eb;
  color: #ffffff;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.5px;
}

.wb-brand-title {
  font-size: 15px;
  font-weight: 600;
  color: #111827;
  flex-shrink: 0;
}

.wb-sep {
  color: #d1d5db;
  flex-shrink: 0;
}

.wb-breadcrumb {
  font-size: 13px;
  color: #4b5563;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.wb-header-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.wb-header-actions :deep(.el-button + .el-button) {
  margin-left: 0;
}

.status-dot {
  display: inline-block;
  width: 8px;
  height: 8px;
  border-radius: 50%;
  margin-right: 6px;
  background-color: #9ca3af;
}

.status-dot.is-ok {
  background-color: #10b981;
}

.status-dot.is-degraded {
  background-color: #f59e0b;
}

.status-dot.is-error {
  background-color: #ef4444;
}

.wb-body {
  flex: 1;
  min-height: 0;
  display: flex;
  overflow: hidden;
}

.wb-sidebar {
  width: 250px;
  flex-shrink: 0;
  height: 100%;
  overflow-y: auto;
  background-color: #ffffff;
  border-right: 1px solid #e5e7eb;
}

.wb-list {
  width: 320px;
  flex-shrink: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: #f9fafb;
  border-right: 1px solid #e5e7eb;
}

.wb-editor {
  flex: 1;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: #ffffff;
}

.wb-bottom-nav {
  height: 56px;
  flex-shrink: 0;
  display: grid;
  grid-template-columns: repeat(3, 1fr);
  background-color: #ffffff;
  border-top: 1px solid #e5e7eb;
  padding-bottom: env(safe-area-inset-bottom);
}

.wb-nav-btn {
  border: none;
  background: transparent;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: 2px;
  font-size: 12px;
  color: #6b7280;
  cursor: pointer;
  padding: 4px 0;
}

.wb-nav-btn.is-active {
  color: #2563eb;
  font-weight: 600;
}

.nav-icon-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
  justify-content: center;
}

.dirty-dot {
  position: absolute;
  top: -2px;
  right: -5px;
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background-color: #ef4444;
}

@media (max-width: 767px) {
  .wb-header {
    padding: 0 10px;
    gap: 6px;
  }

  .wb-brand-title,
  .wb-sep {
    display: none;
  }

  .wb-header-actions {
    gap: 6px;
  }

  .wb-header-actions .btn-text {
    display: none;
  }

  .status-dot {
    margin-right: 0;
  }

  .wb-sidebar,
  .wb-list,
  .wb-editor {
    width: 100%;
    border-right: none;
  }
}
</style>
