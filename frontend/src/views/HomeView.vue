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
import { useNotesStore } from "@/stores/notes";
import { useTaxonomyStore } from "@/stores/taxonomy";

const router = useRouter();
const appStore = useAppStore();
const authStore = useAuthStore();
const taxonomyStore = useTaxonomyStore();
const notesStore = useNotesStore();

const isMobile = ref(false);
const sidebarCollapsed = ref(false);
const listCollapsed = ref(false);
const mobileDrawerOpen = ref(false);
let mediaQuery: MediaQueryList | null = null;
let isUnmounted = false;

// 弹窗状态
const statusDialogVisible = ref(false);
const categoryDialogVisible = ref(false);
const editingCategory = ref<CategoryTreeNode | null>(null);
const defaultCategoryParentId = ref<number | null>(null);
const tagManagerVisible = ref(false);

const showAiStatus = computed(() => appStore.aiConfigured);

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
  isMobile.value = mediaQuery ? mediaQuery.matches : window.innerWidth < 900;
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

async function initWorkbench() {
  await Promise.allSettled([
    appStore.loadHealth(),
    appStore.loadAiStatus(),
    taxonomyStore.loadTaxonomy(),
    notesStore.loadNotes(),
  ]);

  if (isUnmounted) return;

  // 首次进入工作台若有笔记且尚未打开任何文档，默认加载第一篇
  if (
    notesStore.notes.length > 0 &&
    !notesStore.activeNote &&
    !notesStore.detailLoading &&
    !notesStore.creating
  ) {
    await notesStore.selectNote(notesStore.notes[0].id);
  }
}

onMounted(() => {
  mediaQuery = window.matchMedia("(max-width: 899px)");
  updateBreakpoint();
  mediaQuery.addEventListener("change", updateBreakpoint);
  window.addEventListener("beforeunload", handleBeforeUnload);

  void initWorkbench();
});

onUnmounted(() => {
  isUnmounted = true;
  mediaQuery?.removeEventListener("change", updateBreakpoint);
  window.removeEventListener("beforeunload", handleBeforeUnload);
});

onBeforeRouteLeave(async (_to, _from) => {
  if (!notesStore.isDirty) return true;
  return await notesStore.confirmDiscardOrSave();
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

function handleToggleListPane() {
  if (isMobile.value) {
    notesStore.mobileTab = notesStore.mobileTab === "editor" ? "list" : "editor";
  } else {
    listCollapsed.value = !listCollapsed.value;
  }
}

function handleBackToList() {
  notesStore.mobileTab = "list";
}

function handleSelectFilter() {
  if (isMobile.value) {
    mobileDrawerOpen.value = false;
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
    mobileDrawerOpen.value = false;
    notesStore.mobileTab = "editor";
  }
}

async function handleCreateNote() {
  const ok = await notesStore.createNewNote();
  if (ok && isMobile.value) {
    mobileDrawerOpen.value = false;
    notesStore.mobileTab = "editor";
  }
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
    :has-list-pane="true"
    :list-collapsed="listCollapsed"
    :mobile-active-pane="notesStore.mobileTab === 'editor' ? 'editor' : 'list'"
    @close-mobile-drawer="mobileDrawerOpen = false"
  >
    <template #sidebar>
      <SidebarNav
        :is-mobile="isMobile"
        :display-name="authStore.displayName"
        :health-status="healthStatus"
        :health-loading="appStore.healthLoading"
        :hide-note-list="true"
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

    <template #list>
      <NoteListPanel
        :show-ai-status="showAiStatus"
        :is-mobile="isMobile"
        :sidebar-collapsed="sidebarCollapsed"
        @select-note="handleSelectNote"
        @create-note="handleCreateNote"
        @open-mobile-drawer="mobileDrawerOpen = true"
        @expand-sidebar="sidebarCollapsed = false"
      />
    </template>

    <template #editor>
      <NoteEditorPanel
        :show-ai-status="showAiStatus"
        :is-mobile="isMobile"
        :sidebar-collapsed="sidebarCollapsed"
        :list-collapsed="listCollapsed"
        :has-list-pane="true"
        :breadcrumb="breadcrumb"
        @toggle-sidebar="handleToggleSidebar"
        @toggle-list-pane="handleToggleListPane"
        @open-mobile-drawer="mobileDrawerOpen = true"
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
