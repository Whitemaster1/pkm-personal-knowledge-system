import { defineStore } from "pinia";
import { computed, ref } from "vue";
import { getAiStatus, type AiStatusResponse } from "@/api/ai";
import { fetchHealth, type HealthResponse } from "@/api/health";

export const useAppStore = defineStore("app", () => {
  const health = ref<HealthResponse | null>(null);
  const healthLoading = ref(false);
  const healthError = ref<string | null>(null);

  const aiStatus = ref<AiStatusResponse | null>(null);
  const aiStatusLoading = ref(false);
  let aiStatusRequestSeq = 0;

  const aiConfigured = computed<boolean>(() => {
    if (aiStatus.value !== null) {
      return aiStatus.value.configured;
    }
    return health.value?.ai_configured === true;
  });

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

  async function loadAiStatus(): Promise<AiStatusResponse | null> {
    const seq = ++aiStatusRequestSeq;
    aiStatusLoading.value = true;
    try {
      const data = await getAiStatus();
      if (seq === aiStatusRequestSeq) {
        aiStatus.value = data;
      }
      return data;
    } catch {
      // 静默兜底：不抛出异常阻断登录或路由初始化，未获取时由 health 兜底
      return null;
    } finally {
      if (seq === aiStatusRequestSeq) {
        aiStatusLoading.value = false;
      }
    }
  }

  function resetAiStatus() {
    aiStatusRequestSeq += 1;
    aiStatus.value = null;
    aiStatusLoading.value = false;
  }

  return {
    health,
    healthLoading,
    healthError,
    aiStatus,
    aiStatusLoading,
    aiConfigured,
    loadHealth,
    loadAiStatus,
    resetAiStatus,
  };
});
