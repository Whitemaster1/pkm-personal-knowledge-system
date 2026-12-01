import http from "./http";

export interface HealthResponse {
  status: string;
  version: string;
  database: string;
  ai_configured: boolean;
  ocr_available: boolean;
}

/**
 * 获取后端系统健康检查状态。
 */
export async function fetchHealth(): Promise<HealthResponse> {
  const { data } = await http.get<HealthResponse>("/health/");
  return data;
}
