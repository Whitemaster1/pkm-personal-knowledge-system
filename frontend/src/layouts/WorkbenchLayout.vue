<script setup lang="ts">
defineProps<{
  isMobile: boolean;
  sidebarCollapsed: boolean;
  mobileDrawerOpen: boolean;
}>();

defineEmits<{
  closeMobileDrawer: [];
}>();
</script>

<template>
  <div
    class="wb-shell"
    :class="{
      'is-mobile': isMobile,
      'is-sidebar-collapsed': !isMobile && sidebarCollapsed,
    }"
  >
    <!-- 手机端抽屉遮罩层 -->
    <transition name="wb-fade">
      <div
        v-if="isMobile && mobileDrawerOpen"
        class="wb-drawer-backdrop"
        aria-hidden="true"
        @click="$emit('closeMobileDrawer')"
      />
    </transition>

    <!-- 左侧边栏：PC 端可折叠，手机端为滑出抽屉 -->
    <aside
      class="wb-sidebar"
      :class="{
        'is-collapsed': !isMobile && sidebarCollapsed,
        'is-mobile-drawer': isMobile,
        'is-open': isMobile && mobileDrawerOpen,
      }"
      :aria-hidden="isMobile ? !mobileDrawerOpen : sidebarCollapsed"
      :inert="isMobile ? !mobileDrawerOpen : sidebarCollapsed"
    >
      <div class="wb-sidebar-inner">
        <slot name="sidebar" />
      </div>
    </aside>

    <!-- 右侧居中沉浸文档画布 -->
    <main class="wb-canvas">
      <slot name="editor" />
    </main>
  </div>
</template>

<style scoped>
.wb-shell {
  position: relative;
  height: 100vh;
  height: 100dvh;
  display: flex;
  padding: 10px;
  gap: 10px;
  overflow: hidden;
  background-color: #f0f2f5;
}

.wb-shell.is-mobile {
  padding: 0;
  gap: 0;
  background-color: #ffffff;
}

.wb-sidebar {
  width: 276px;
  flex-shrink: 0;
  height: 100%;
  overflow: hidden;
  background-color: #f7f7f5;
  border-radius: 16px;
  border: 1px solid rgba(55, 53, 47, 0.08);
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.04);
  transition:
    width 0.24s cubic-bezier(0.22, 1, 0.36, 1),
    margin-right 0.24s cubic-bezier(0.22, 1, 0.36, 1),
    opacity 0.18s ease,
    border-color 0.2s ease;
}

.wb-sidebar-inner {
  width: 276px;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.wb-sidebar.is-collapsed {
  width: 0;
  margin-right: -10px;
  opacity: 0;
  border-width: 0;
  border-color: transparent;
  box-shadow: none;
}

/* 手机端滑出抽屉式侧栏 */
.wb-sidebar.is-mobile-drawer {
  position: fixed;
  top: 0;
  left: 0;
  bottom: 0;
  z-index: 1000;
  width: min(304px, 84vw);
  max-width: 100vw;
  margin-right: 0;
  border-radius: 0 18px 18px 0;
  transform: translateX(-100%);
  border: none;
  border-right: 1px solid rgba(55, 53, 47, 0.08);
  box-shadow: none;
  transition:
    transform 0.26s cubic-bezier(0.22, 1, 0.36, 1),
    box-shadow 0.26s ease;
}

.wb-sidebar.is-mobile-drawer .wb-sidebar-inner {
  width: 100%;
}

.wb-sidebar.is-mobile-drawer.is-open {
  transform: translateX(0);
  box-shadow: 0 14px 40px rgba(15, 23, 42, 0.14);
}

.wb-drawer-backdrop {
  position: fixed;
  inset: 0;
  z-index: 999;
  background-color: rgba(15, 23, 42, 0.32);
  backdrop-filter: blur(2px);
}

.wb-fade-enter-active,
.wb-fade-leave-active {
  transition: opacity 0.2s ease;
}

.wb-fade-enter-from,
.wb-fade-leave-to {
  opacity: 0;
}

.wb-canvas {
  flex: 1;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: #ffffff;
  border-radius: 16px;
  border: 1px solid rgba(55, 53, 47, 0.07);
  box-shadow: 0 2px 12px rgba(15, 23, 42, 0.04);
}

.wb-shell.is-mobile .wb-canvas {
  border-radius: 0;
  border: none;
  box-shadow: none;
}

@media (prefers-reduced-motion: reduce) {
  .wb-sidebar,
  .wb-fade-enter-active,
  .wb-fade-leave-active {
    transition-duration: 0.01ms !important;
  }
}
</style>
