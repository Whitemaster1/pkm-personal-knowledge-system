import { computed, ref } from "vue";
import { defineStore } from "pinia";
import { ACCESS_TOKEN_KEY, REFRESH_TOKEN_KEY } from "@/api/http";
import { clearAllNoteDrafts } from "@/utils/noteDraftStorage";
import {
  fetchMeApi,
  loginApi,
  registerApi,
  updateMeApi,
  type LoginPayload,
  type RegisterPayload,
  type UpdateProfilePayload,
  type UserProfile,
} from "@/api/auth";
import { useAppStore } from "./app";

export const useAuthStore = defineStore("auth", () => {
  const accessToken = ref<string>(localStorage.getItem(ACCESS_TOKEN_KEY) ?? "");
  const refreshToken = ref<string>(localStorage.getItem(REFRESH_TOKEN_KEY) ?? "");
  const user = ref<UserProfile | null>(null);

  const isAuthenticated = computed(() => Boolean(accessToken.value));
  const displayName = computed(
    () => user.value?.nickname || user.value?.username || "用户",
  );

  function setSession(access: string, refresh: string, profile: UserProfile) {
    accessToken.value = access;
    refreshToken.value = refresh;
    user.value = profile;
    localStorage.setItem(ACCESS_TOKEN_KEY, access);
    localStorage.setItem(REFRESH_TOKEN_KEY, refresh);
  }

  async function login(payload: LoginPayload) {
    const res = await loginApi(payload);
    setSession(res.access, res.refresh, res.user);
    void useAppStore().loadAiStatus();
    return res.user;
  }

  async function register(payload: RegisterPayload) {
    const res = await registerApi(payload);
    setSession(res.access, res.refresh, res.user);
    void useAppStore().loadAiStatus();
    return res.user;
  }

  async function fetchMe() {
    if (!accessToken.value) return null;
    user.value = await fetchMeApi();
    void useAppStore().loadAiStatus();
    return user.value;
  }

  async function updateMe(payload: UpdateProfilePayload) {
    user.value = await updateMeApi(payload);
    return user.value;
  }

  function logout() {
    accessToken.value = "";
    refreshToken.value = "";
    user.value = null;
    localStorage.removeItem(ACCESS_TOKEN_KEY);
    localStorage.removeItem(REFRESH_TOKEN_KEY);
    clearAllNoteDrafts();
    useAppStore().resetAiStatus();
  }

  return {
    accessToken,
    refreshToken,
    user,
    isAuthenticated,
    displayName,
    login,
    register,
    fetchMe,
    updateMe,
    logout,
  };
});
