import { defineStore } from "pinia";
import { ref } from "vue";
import { fetchHealth, type HealthResponse } from "@/api/health";

export const useAppStore = defineStore("app", () => {
  const health = ref<HealthResponse | null>(null);
  const healthLoading = ref(false);
  const healthError = ref<string | null>(null);

  async function loadHealth() {
    healthLoading.value = true;
    healthError.value = null;
    try {
      health.value = await fetchHealth();
    } catch {
      healthError.value = "后端接口暂未连接，请确认 Django 服务已启动。";
    } finally {
      healthLoading.value = false;
    }
  }

  return {
    health,
    healthLoading,
    healthError,
    loadHealth,
  };
});
