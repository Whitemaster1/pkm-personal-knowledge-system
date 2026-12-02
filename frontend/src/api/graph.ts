import http from "./http";

export interface GraphQueryParams {
  category?: number | "unclassified" | "null" | "0";
  include_isolated?: boolean;
}

export interface GraphNodeItem {
  id: number;
  title: string;
  category_id: number | null;
  category_name: string | null;
  degree: number;
  is_favorite: boolean;
  updated_at: string;
}

export interface GraphLinkItem {
  source: number;
  target: number;
}

export interface GraphResponse {
  nodes: GraphNodeItem[];
  links: GraphLinkItem[];
}

/**
 * 获取当前用户知识图谱节点与有效去重连线数据。
 */
export async function fetchGraphApi(params?: GraphQueryParams): Promise<GraphResponse> {
  const { data } = await http.get<GraphResponse>("/graph/", { params });
  return data;
}
