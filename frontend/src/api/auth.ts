import http from "./http";

export interface UserProfile {
  id: number;
  username: string;
  email: string;
  nickname: string;
  bio: string;
  auto_tag_on_save: boolean;
  date_joined: string;
}

export interface AuthResponse {
  access: string;
  refresh: string;
  user: UserProfile;
}

export interface LoginPayload {
  username: string;
  password: string;
}

export interface RegisterPayload {
  username: string;
  email?: string;
  nickname?: string;
  password: string;
  password_confirm: string;
}

export interface UpdateProfilePayload {
  email?: string;
  nickname?: string;
  bio?: string;
  auto_tag_on_save?: boolean;
}

export interface ChangePasswordPayload {
  old_password: string;
  new_password: string;
  new_password_confirm: string;
}

export async function loginApi(payload: LoginPayload): Promise<AuthResponse> {
  const { data } = await http.post<AuthResponse>("/auth/login/", payload);
  return data;
}

export async function registerApi(payload: RegisterPayload): Promise<AuthResponse> {
  const { data } = await http.post<AuthResponse>("/auth/register/", payload);
  return data;
}

export async function fetchMeApi(): Promise<UserProfile> {
  const { data } = await http.get<UserProfile>("/auth/me/");
  return data;
}

export async function updateMeApi(payload: UpdateProfilePayload): Promise<UserProfile> {
  const { data } = await http.patch<UserProfile>("/auth/me/", payload);
  return data;
}

export async function changePasswordApi(payload: ChangePasswordPayload): Promise<{ detail: string }> {
  const { data } = await http.post<{ detail: string }>("/auth/change-password/", payload);
  return data;
}
