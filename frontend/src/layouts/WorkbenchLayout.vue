<script setup lang="ts">
withDefaults(
  defineProps<{
    isMobile: boolean;
    sidebarCollapsed: boolean;
    mobileDrawerOpen: boolean;
    hasListPane?: boolean;
    listCollapsed?: boolean;
    mobileActivePane?: "list" | "editor";
  }>(),
  {
    hasListPane: false,
    listCollapsed: false,
    mobileActivePane: "editor",
  },
);

defineEmits<{
  closeMobileDrawer: [];
}>();
</script>

<template>
  <div
    class="wb-shell"
    :class="{
      'is-mobile': isMobile,
      'has-list-pane': hasListPane,
      'is-sidebar-collapsed': !isMobile && sidebarCollapsed,
      'is-list-collapsed': !isMobile && hasListPane && listCollapsed,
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

    <!-- 左侧导航轨：桌面端可折叠，手机端为固定滑出抽屉 -->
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

    <!-- 中栏笔记目录：仅在启用三栏模式时挂载，桌面端可折叠，手机端与编辑区互斥切换 -->
    <section
      v-if="hasListPane"
      class="wb-list"
      aria-label="笔记目录"
      :class="{
        'is-collapsed': !isMobile && listCollapsed,
        'is-mobile-hidden': isMobile && mobileActivePane !== 'list',
      }"
      :aria-hidden="isMobile ? mobileActivePane !== 'list' : listCollapsed"
      :inert="isMobile ? mobileActivePane !== 'list' : listCollapsed"
    >
      <div class="wb-list-inner">
        <slot name="list" />
      </div>
    </section>

    <!-- 右侧沉浸写作与阅读画布 -->
    <main
      class="wb-canvas"
      :class="{
        'is-mobile-hidden': isMobile && hasListPane && mobileActivePane !== 'editor',
      }"
      :aria-hidden="isMobile && hasListPane ? mobileActivePane !== 'editor' : false"
      :inert="isMobile && hasListPane && mobileActivePane !== 'editor'"
    >
      <slot name="editor" />
    </main>
  </div>
</template>

<style scoped>
.wb-shell {
  position: relative;
  width: 100%;
  height: 100vh;
  height: 100dvh;
  display: flex;
  padding: 0;
  gap: 0;
  overflow: hidden;
  background-color: var(--pkm-bg-paper, #FDFDFC);
}

.wb-sidebar {
  width: 224px;
  flex-shrink: 0;
  height: 100%;
  overflow: hidden;
  background-color: var(--pkm-bg-rail, #EEF1F4);
  border-right: 1px solid var(--pkm-border, rgba(24, 34, 47, 0.09));
  border-radius: 0;
  box-shadow: none;
  transition:
    width 0.22s cubic-bezier(0.22, 1, 0.36, 1),
    opacity 0.16s ease,
    border-color 0.18s ease;
}

.wb-sidebar-inner {
  width: 224px;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.wb-sidebar.is-collapsed {
  width: 0;
  opacity: 0;
  border-right-width: 0;
  border-color: transparent;
  pointer-events: none;
}

/* 手机端滑出抽屉式导航栏 */
.wb-sidebar.is-mobile-drawer {
  position: fixed;
  top: 0;
  left: 0;
  bottom: 0;
  z-index: 1000;
  width: min(296px, 84vw);
  max-width: 100vw;
  border-radius: 0 12px 12px 0;
  transform: translateX(-100%);
  border: none;
  border-right: 1px solid var(--pkm-border, rgba(24, 34, 47, 0.09));
  box-shadow: none;
  transition:
    transform 0.24s cubic-bezier(0.22, 1, 0.36, 1),
    box-shadow 0.24s ease;
}

.wb-sidebar.is-mobile-drawer .wb-sidebar-inner {
  width: 100%;
}

.wb-sidebar.is-mobile-drawer.is-open {
  transform: translateX(0);
  box-shadow: 0 12px 32px rgba(24, 34, 47, 0.14);
}

.wb-drawer-backdrop {
  position: fixed;
  inset: 0;
  z-index: 999;
  background-color: rgba(24, 34, 47, 0.36);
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

.wb-list {
  width: 300px;
  flex-shrink: 0;
  height: 100%;
  overflow: hidden;
  background-color: var(--pkm-bg-list, #F7F8FA);
  border-right: 1px solid var(--pkm-border, rgba(24, 34, 47, 0.09));
  transition:
    width 0.22s cubic-bezier(0.22, 1, 0.36, 1),
    opacity 0.16s ease,
    border-color 0.18s ease;
}

.wb-list-inner {
  width: 300px;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.wb-list.is-collapsed {
  width: 0;
  opacity: 0;
  border-right-width: 0;
  border-color: transparent;
  pointer-events: none;
}

.wb-shell.is-mobile .wb-list {
  flex: 1;
  min-width: 0;
  width: 100%;
  border-right: none;
}

.wb-shell.is-mobile .wb-list-inner {
  width: 100%;
}

.wb-list.is-mobile-hidden {
  display: none;
}

.wb-canvas {
  flex: 1;
  min-width: 0;
  min-height: 0;
  height: 100%;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: var(--pkm-bg-paper, #FDFDFC);
  border: none;
  border-radius: 0;
  box-shadow: none;
}

.wb-canvas.is-mobile-hidden {
  display: none;
}

@media (prefers-reduced-motion: reduce) {
  .wb-sidebar,
  .wb-list,
  .wb-fade-enter-active,
  .wb-fade-leave-active {
    transition-duration: 0.01ms !important;
  }
}
</style>
