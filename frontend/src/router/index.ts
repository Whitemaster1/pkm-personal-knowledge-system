import { createRouter, createWebHistory } from "vue-router";
import { useAuthStore } from "@/stores/auth";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/login",
      name: "login",
      component: () => import("@/views/LoginView.vue"),
      meta: { guestOnly: true, title: "登录" },
    },
    {
      path: "/register",
      name: "register",
      component: () => import("@/views/RegisterView.vue"),
      meta: { guestOnly: true, title: "注册" },
    },
    {
      path: "/",
      name: "home",
      component: () => import("@/views/HomeView.vue"),
      meta: { requiresAuth: true, title: "工作台" },
    },
    {
      path: "/search",
      name: "search",
      component: () => import("@/views/SearchView.vue"),
      meta: { requiresAuth: true, title: "全文搜索" },
    },
    {
      path: "/graph",
      name: "graph",
      component: () => import("@/views/GraphView.vue"),
      meta: { requiresAuth: true, title: "知识图谱" },
    },
    {
      path: "/ai",
      name: "ai",
      component: () => import("@/views/AIChatView.vue"),
      meta: { requiresAuth: true, title: "AI 问答" },
    },
    {
      path: "/trash",
      name: "trash",
      component: () => import("@/views/TrashView.vue"),
      meta: { requiresAuth: true, title: "回收站" },
    },
    {
      path: "/shares",
      name: "shares",
      component: () => import("@/views/SharesView.vue"),
      meta: { requiresAuth: true, title: "分享与导入导出" },
    },
    {
      path: "/notes/:id/print",
      name: "note-print",
      component: () => import("@/views/PrintNoteView.vue"),
      meta: { requiresAuth: true, title: "打印预览" },
    },
    {
      path: "/share/:token",
      name: "share-public",
      component: () => import("@/views/SharePublicView.vue"),
      meta: { allowAnonymous: true, title: "公开分享" },
    },
    {
      path: "/profile",
      name: "profile",
      component: () => import("@/views/ProfileView.vue"),
      meta: { requiresAuth: true, title: "个人中心" },
    },
  ],
});

router.beforeEach(async (to) => {
  if (to.meta.allowAnonymous) {
    return true;
  }

  const authStore = useAuthStore();

  if (authStore.isAuthenticated && !authStore.user) {
    try {
      await authStore.fetchMe();
    } catch {
      authStore.logout();
    }
  }

  if (to.meta.requiresAuth && !authStore.isAuthenticated) {
    return {
      name: "login",
      query: { redirect: to.fullPath },
    };
  }

  if (to.meta.guestOnly && authStore.isAuthenticated) {
    return { name: "home" };
  }

  return true;
});

router.afterEach((to) => {
  const pageTitle = to.meta?.title ? `${String(to.meta.title)} - PKM` : "个人知识管理系统 · PKM";
  document.title = pageTitle;
});

export default router;
