<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref } from "vue";
import { onBeforeRouteLeave, useRouter } from "vue-router";
import type { CategoryTreeNode } from "@/api/categories";
import CategoryFormDialog from "@/components/workbench/CategoryFormDialog.vue";
import NoteEditorPanel from "@/components/workbench/NoteEditorPanel.vue";
import NoteListPanel from "@/components/workbench/NoteListPanel.vue";
import SidebarNav from "@/components/workbench/SidebarNav.vue";
import SystemStatusDialog from "@/components/workbench/SystemStatusDialog.vue";
import TagManagerDialog from "@/components/workbench/TagManagerDialog.vue";
import WorkbenchLayout from "@/layouts/WorkbenchLayout.vue";
import { useAppStore } from "@/stores/app";
import { useAuthStore } from "@/stores/auth";
import { useNotesStore, type MobileTab } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

const router = useRouter();
const appStore = useAppStore();
const authStore = useAuthStore();
const taxonomyStore = useTaxonomyStore();
const notesStore = useNotesStore();

const isMobile = ref(false);
let mediaQuery: MediaQueryList | null = null;

// 弹窗状态
const statusDialogVisible = ref(false);
const categoryDialogVisible = ref(false);
const editingCategory = ref<CategoryTreeNode | null>(null);
const defaultCategoryParentId = ref<number | null>(null);
const tagManagerVisible = ref(false);

const showAiStatus = computed(() => appStore.health?.ai_configured === true);

const healthStatus = computed<"ok" | "degraded" | "error" | "unknown">(() => {
  if (appStore.healthError) return "error";
  if (!appStore.health) return "unknown";
  return appStore.health.status === "ok" ? "ok" : "degraded";
});

const breadcrumb = computed(() => {
  switch (notesStore.filterMode) {
    case "favorite":
      return "我的收藏";
    case "unclassified":
      return "未分类";
    case "category":
      return taxonomyStore.getCategoryName(notesStore.selectedCategoryId);
    case "tag": {
      const tag =
        notesStore.selectedTagId !== null
          ? taxonomyStore.tagMap.get(notesStore.selectedTagId)
          : undefined;
      return tag ? `# ${tag.name}` : "标签筛选";
    }
    default:
      return "全部笔记";
  }
});

function updateBreakpoint() {
  isMobile.value = mediaQuery ? mediaQuery.matches : window.innerWidth < 768;
}

function handleBeforeUnload(e: BeforeUnloadEvent) {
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

  void Promise.allSettled([
    appStore.loadHealth(),
    taxonomyStore.loadTaxonomy(),
    notesStore.loadNotes(),
  ]);
});

onUnmounted(() => {
  mediaQuery?.removeEventListener("change", updateBreakpoint);
  window.removeEventListener("beforeunload", handleBeforeUnload);
});

onBeforeRouteLeave(async (_to, _from) => {
  if (!notesStore.isDirty) return true;
  return await notesStore.confirmDiscardOrSave();
});

async function handleSwitchMobileTab(nextTab: MobileTab) {
  if (nextTab === notesStore.mobileTab) return;
  if (notesStore.mobileTab === "editor" && notesStore.isDirty) {
    const ok = await notesStore.confirmDiscardOrSave();
    if (!ok) return;
  }
  notesStore.mobileTab = nextTab;
}

function handleSidebarSelectFilter() {
  if (isMobile.value) {
    notesStore.mobileTab = "list";
  }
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

async function handleSelectNote(id: number) {
  const ok = await notesStore.selectNote(id);
  if (ok && isMobile.value) {
    notesStore.mobileTab = "editor";
  }
}

async function handleCreateNote() {
  const ok = await notesStore.createNewNote();
  if (ok && isMobile.value) {
    notesStore.mobileTab = "editor";
  }
}

async function handleBackToList() {
  await handleSwitchMobileTab("list");
}

async function handleGoProfile() {
  await router.push("/profile");
}

async function handleLogout() {
  if (notesStore.isDirty) {
    const ok = await notesStore.confirmDiscardOrSave();
    if (!ok) return;
  }
  notesStore.resetState();
  taxonomyStore.resetState();
  authStore.logout();
  await router.push("/login");
}
</script>

<template>
  <WorkbenchLayout
    :mobile-tab="notesStore.mobileTab"
    :is-mobile="isMobile"
    :is-dirty="notesStore.isDirty"
    :breadcrumb="breadcrumb"
    :display-name="authStore.displayName"
    :health-status="healthStatus"
    :health-loading="appStore.healthLoading"
    @switch-tab="handleSwitchMobileTab"
    @open-status="statusDialogVisible = true"
    @go-profile="handleGoProfile"
    @logout="handleLogout"
  >
    <template #sidebar>
      <SidebarNav
        @select-filter="handleSidebarSelectFilter"
        @open-category-dialog="handleOpenCategoryDialog"
        @open-tag-manager="tagManagerVisible = true"
      />
    </template>

    <template #list>
      <NoteListPanel
        :show-ai-status="showAiStatus"
        @select-note="handleSelectNote"
        @create-note="handleCreateNote"
      />
    </template>

    <template #editor>
      <NoteEditorPanel
        :show-ai-status="showAiStatus"
        :is-mobile="isMobile"
        @back-to-list="handleBackToList"
        @create-note="handleCreateNote"
      />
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
