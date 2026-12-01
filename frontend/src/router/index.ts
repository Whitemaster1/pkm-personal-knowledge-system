import { createRouter, createWebHistory } from "vue-router";
import HomeView from "@/views/HomeView.vue";

const router = createRouter({
  history: createWebHistory(),
  routes: [
    {
      path: "/",
      name: "home",
      component: HomeView,
      meta: { title: "工作台" },
    },
  ],
});

router.afterEach((to) => {
  const pageTitle = to.meta?.title ? `${String(to.meta.title)} - PKM` : "个人知识管理系统 · PKM";
  document.title = pageTitle;
});

export default router;
