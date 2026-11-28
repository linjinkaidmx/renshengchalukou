import { defineConfig } from "vitest/config";
import react from "@vitejs/plugin-react";
import { fileURLToPath } from "node:url";

export default defineConfig({
  plugins: [react()],
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy: {
      // 新内核 v2 与 Story Weaver 后端可以分端口跑：/api/v2 单独指向内核
      ...(process.env.VITE_STORY_WEAVER_V2_API_TARGET
        ? {
            "/api/v2": {
              target: process.env.VITE_STORY_WEAVER_V2_API_TARGET,
              changeOrigin: true,
            },
          }
        : {}),
      "/api": {
        target: process.env.VITE_STORY_WEAVER_API_TARGET || "http://127.0.0.1:8000",
        changeOrigin: true,
      },
      "/music": {
        target: process.env.VITE_STORY_WEAVER_API_TARGET || "http://127.0.0.1:8000",
        changeOrigin: true,
      },
      // 文生图资产：开发时透传到后端静态挂载（生产由 nginx/同域处理）
      "/assets": {
        target: process.env.VITE_STORY_WEAVER_API_TARGET || "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
  build: {
    rolldownOptions: {
      input: {
        app: fileURLToPath(new URL("./index.html", import.meta.url)),
        cover: fileURLToPath(new URL("./life-crossroads/index.html", import.meta.url)),
      },
    },
    // /assets is served by the story engine in both dev and preview.
    assetsDir: "app-assets",
    // The 6.8 MB synthetic graph is lazy-loaded after Intent confirmation; gzip is ~338 KB.
    chunkSizeWarningLimit: 8000,
  },
  test: {
    environment: "jsdom",
    setupFiles: "./src/tests/setup.ts",
    css: true,
    restoreMocks: true,
    exclude: ["e2e/**", "node_modules/**", "dist/**"],
  },
});
