import { config } from "md-editor-v3";
import hljs from "highlight.js";
import katex from "katex";
import "md-editor-v3/lib/style.css";
import "katex/dist/katex.min.css";
import "highlight.js/styles/github.min.css";

interface LocalScreenfullShim {
  readonly isEnabled: boolean;
  readonly isFullscreen: boolean;
  request: (element?: Element) => Promise<void>;
  exit: () => Promise<void>;
  on: (event: string, callback: () => void) => void;
  off: (event: string, callback: () => void) => void;
}

const fullscreenListeners = new Set<() => void>();
let fullscreenBound = false;

function handleFullscreenChange(): void {
  fullscreenListeners.forEach((cb) => {
    try {
      cb();
    } catch {
      // 忽略单个监听器异常，避免影响其他全屏状态同步
    }
  });
}

/**
 * 基于浏览器原生 Fullscreen API 的轻量 screenfull 适配器。
 * 注入到 md-editor-v3 的 editorExtensions.screenfull.instance，
 * 避免编辑器在 onMounted 时向 unpkg.com 请求 screenfull.js。
 */
const localScreenfullShim: LocalScreenfullShim = {
  get isEnabled() {
    return typeof document !== "undefined" && Boolean(document.fullscreenEnabled);
  },
  get isFullscreen() {
    return typeof document !== "undefined" && Boolean(document.fullscreenElement);
  },
  async request(element?: Element) {
    if (typeof document === "undefined" || !document.fullscreenEnabled) return;
    const target = element ?? document.documentElement;
    if (typeof target.requestFullscreen === "function") {
      try {
        await target.requestFullscreen();
      } catch {
        // 浏览器拒绝全屏（如非用户手势触发）时静默降级
      }
    }
  },
  async exit() {
    if (typeof document === "undefined" || !document.fullscreenElement) return;
    if (typeof document.exitFullscreen === "function") {
      try {
        await document.exitFullscreen();
      } catch {
        // 退出全屏异常时静默降级
      }
    }
  },
  on(event: string, callback: () => void) {
    if (event !== "change" || typeof document === "undefined") return;
    fullscreenListeners.add(callback);
    if (!fullscreenBound) {
      document.addEventListener("fullscreenchange", handleFullscreenChange);
      fullscreenBound = true;
    }
  },
  off(event: string, callback: () => void) {
    if (event !== "change" || typeof document === "undefined") return;
    fullscreenListeners.delete(callback);
  },
};

let initialized = false;

/**
 * 全局初始化 md-editor-v3 本地扩展（幂等调用）。
 * 使用本地打包的 highlight.js、katex 与原生 screenfull 适配器，确保零外网 CDN 依赖。
 */
export function setupMdEditor(): void {
  if (initialized) return;
  initialized = true;

  config({
    editorExtensions: {
      highlight: {
        instance: hljs,
      },
      katex: {
        instance: katex,
      },
      screenfull: {
        instance: localScreenfullShim,
      },
    },
  });
}
