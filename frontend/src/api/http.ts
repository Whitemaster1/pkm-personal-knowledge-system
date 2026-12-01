import axios from "axios";

/**
 * 全局 HTTP 客户端，默认代理到后端 /api/。
 * JWT 鉴权与自动刷新拦截器将在 M1 接入。
 */
const http = axios.create({
  baseURL: "/api",
  timeout: 15000,
});

export default http;
