<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ArrowLeft, Expand, Fold } from "@element-plus/icons-vue";
import type { CategoryTreeNode } from "@/api/categories";
import CategoryFormDialog from "@/components/workbench/CategoryFormDialog.vue";
import SidebarNav from "@/components/workbench/SidebarNav.vue";
import SystemStatusDialog from "@/components/workbench/SystemStatusDialog.vue";
import TagManagerDialog from "@/components/workbench/TagManagerDialog.vue";
import WorkbenchLayout from "@/layouts/WorkbenchLayout.vue";
import { useAppStore } from "@/stores/app";
import { useAuthStore } from "@/stores/auth";
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

defineProps<{
  pageTitle: string;
}>();

const router = useRouter();
const appStore = useAppStore();
const authStore = useAuthStore();
const taxonomyStore = useTaxonomyStore();
const notesStore = useNotesStore();

const isMobile = ref(false);
const sidebarCollapsed = ref(false);
const mobileDrawerOpen = ref(false);
let mediaQuery: MediaQueryList | null = null;

const statusDialogVisible = ref(false);
const categoryDialogVisible = ref(false);
const editingCategory = ref<CategoryTreeNode | null>(null);
const defaultCategoryParentId = ref<number | null>(null);
const tagManagerVisible = ref(false);

const healthStatus = computed<"ok" | "degraded" | "error" | "unknown">(() => {
  if (appStore.healthError) return "error";
  if (!appStore.health) return "unknown";
  return appStore.health.status === "ok" ? "ok" : "degraded";
});

const sidebarToggleTitle = computed(() => {
  if (isMobile.value) return "展开侧栏";
  return sidebarCollapsed.value ? "展开侧栏" : "收起侧栏";
});

function updateBreakpoint() {
  isMobile.value = mediaQuery ? mediaQuery.matches : window.innerWidth < 768;
  if (!isMobile.value) {
    mobileDrawerOpen.value = false;
  }
}

function handleBeforeUnload(e: BeforeUnloadEvent) {
  notesStore.flushLocalDraft();
  if (notesStore.isDirty) {
    e.preventDefault();
    e.returnValue = "";
  }
}

onMounted(() => {
  mediaQuery = window.matchMedia("(max-width: 767px)");
  updateBreakpoint();
  mediaQuery.addEventListener("change", updateBreakpoint);
  window.addEventListener("beforeunload", handleBeforeUnload);

  // 直接从地址栏进入或刷新子页面时，按需初始化健康状态、分类标签与侧栏列表（绝不自动 selectNote）
  if (!appStore.health && !appStore.healthLoading) {
    void appStore.loadHealth();
  }
  if (
    taxonomyStore.categoriesFlat.length === 0 &&
    taxonomyStore.tags.length === 0 &&
    !taxonomyStore.loading
  ) {
    void taxonomyStore.loadTaxonomy();
  }
  if (notesStore.notes.length === 0 && !notesStore.listLoading) {
    void notesStore.loadNotes();
  }
});

onUnmounted(() => {
  mediaQuery?.removeEventListener("change", updateBreakpoint);
  window.removeEventListener("beforeunload", handleBeforeUnload);
});

function handleToggleSidebar() {
  if (isMobile.value) {
    mobileDrawerOpen.value = !mobileDrawerOpen.value;
  } else {
    sidebarCollapsed.value = !sidebarCollapsed.value;
  }
}

function handleCollapseSidebar() {
  if (isMobile.value) {
    mobileDrawerOpen.value = false;
  } else {
    sidebarCollapsed.value = true;
  }
}

async function handleBackHome() {
  if (isMobile.value) {
    mobileDrawerOpen.value = false;
  }
  await router.push("/");
}

async function handleSelectNote(id: number) {
  const ok = await notesStore.selectNote(id);
  if (!ok) return;
  if (isMobile.value) {
    mobileDrawerOpen.value = false;
  }
  await router.push("/");
}

async function handleCreateNote() {
  const ok = await notesStore.createNewNote();
  if (!ok) return;
  if (isMobile.value) {
    mobileDrawerOpen.value = false;
  }
  await router.push("/");
}

async function handleSelectFilter() {
  if (isMobile.value) {
    mobileDrawerOpen.value = false;
  }
  await router.push("/");
}

function handleOpenCategoryDialog(payload: {
  mode: "create" | "edit";
  category?: CategoryTreeNode | null;
  defaultParentId?: number | null;
}) {
  if (payload.mode === "edit" && payload.category) {
    editingCategory.value = payload.category;
    defaultCategoryParentId.value = null;
  } else {
    editingCategory.value = null;
    defaultCategoryParentId.value = payload.defaultParentId ?? null;
  }
  categoryDialogVisible.value = true;
}

async function handleCategorySaved() {
  await notesStore.loadNotes();
  if (notesStore.activeNote?.category != null) {
    const latestCategory = taxonomyStore.categoryMap.get(notesStore.activeNote.category);
    if (latestCategory) {
      notesStore.activeNote.category_detail = {
        id: latestCategory.id,
        name: latestCategory.name,
      };
    }
  }
}

async function handleTagChanged(deletedTagId?: number) {
  await notesStore.syncAfterTagMutated(deletedTagId);
}

async function handleGoProfile() {
  mobileDrawerOpen.value = false;
  await router.push("/profile");
}

async function handleLogout() {
  if (notesStore.isDirty) {
    const ok = await notesStore.confirmDiscardOrSave();
    if (!ok) return;
  }
  mobileDrawerOpen.value = false;
  notesStore.resetState();
  taxonomyStore.resetState();
  authStore.logout();
  await router.push("/login");
}
</script>

<template>
  <WorkbenchLayout
    :is-mobile="isMobile"
    :sidebar-collapsed="sidebarCollapsed"
    :mobile-drawer-open="mobileDrawerOpen"
    @close-mobile-drawer="mobileDrawerOpen = false"
  >
    <template #sidebar>
      <SidebarNav
        :is-mobile="isMobile"
        :display-name="authStore.displayName"
        :health-status="healthStatus"
        :health-loading="appStore.healthLoading"
        @select-filter="handleSelectFilter"
        @select-note="handleSelectNote"
        @create-note="handleCreateNote"
        @collapse-sidebar="handleCollapseSidebar"
        @open-status="statusDialogVisible = true"
        @go-profile="handleGoProfile"
        @logout="handleLogout"
        @open-category-dialog="handleOpenCategoryDialog"
        @open-tag-manager="tagManagerVisible = true"
      />
    </template>

    <template #editor>
      <div class="shell-page">
        <header class="shell-topbar">
          <div class="shell-topbar-left">
            <button
              type="button"
              class="sidebar-toggle-btn"
              :title="sidebarToggleTitle"
              :aria-label="sidebarToggleTitle"
              @click="handleToggleSidebar"
            >
              <el-icon>
                <Expand v-if="isMobile || sidebarCollapsed" />
                <Fold v-else />
              </el-icon>
            </button>

            <button
              type="button"
              class="shell-back-btn"
              title="返回工作台"
              @click="handleBackHome"
            >
              <el-icon><ArrowLeft /></el-icon>
              <span>返回工作台</span>
            </button>

            <span class="shell-sep" aria-hidden="true">/</span>
            <h1 class="shell-title">{{ pageTitle }}</h1>
          </div>

          <div class="shell-topbar-right">
            <slot name="topbar-actions" />
          </div>
        </header>

        <div class="shell-body">
          <slot :is-mobile="isMobile" />
        </div>
      </div>
    </template>
  </WorkbenchLayout>

  <SystemStatusDialog v-model:visible="statusDialogVisible" />

  <CategoryFormDialog
    v-model:visible="categoryDialogVisible"
    :editing-category="editingCategory"
    :default-parent-id="defaultCategoryParentId"
    @saved="handleCategorySaved"
  />

  <TagManagerDialog
    v-model:visible="tagManagerVisible"
    @changed="handleTagChanged"
  />
</template>

<style scoped>
.shell-page {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background-color: #ffffff;
}

.shell-topbar {
  flex-shrink: 0;
  height: 46px;
  padding: 0 18px 0 14px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  background-color: rgba(255, 255, 255, 0.94);
  border-bottom: 1px solid rgba(55, 53, 47, 0.06);
}

.shell-topbar-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex: 1;
}

.sidebar-toggle-btn {
  width: 28px;
  height: 28px;
  border: none;
  background: transparent;
  border-radius: 6px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: #6b6a65;
  cursor: pointer;
  flex-shrink: 0;
  padding: 0;
}

.sidebar-toggle-btn:hover {
  background-color: rgba(55, 53, 47, 0.06);
  color: #2f2e2a;
}

.shell-back-btn {
  height: 28px;
  padding: 0 10px;
  border: 1px solid rgba(55, 53, 47, 0.1);
  background-color: rgba(247, 247, 245, 0.72);
  border-radius: 8px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  font-weight: 500;
  color: #4b4a45;
  cursor: pointer;
  flex-shrink: 0;
}

.shell-back-btn:hover {
  background-color: rgba(55, 53, 47, 0.08);
  border-color: rgba(55, 53, 47, 0.18);
  color: #2f2e2a;
}

.shell-sep {
  color: #c7c5bf;
  font-size: 13px;
  flex-shrink: 0;
}

.shell-title {
  margin: 0;
  font-size: 14px;
  font-weight: 600;
  color: #37352f;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.shell-topbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}

.shell-body {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

@media (max-width: 767px) {
  .shell-topbar {
    padding: 0 10px;
    gap: 8px;
  }

  .shell-back-btn span {
    display: none;
  }

  .shell-back-btn {
    width: 28px;
    padding: 0;
    justify-content: center;
  }
}
</style>
