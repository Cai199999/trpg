import { defineConfig } from "vite";

const apiTarget = process.env.VITE_API_TARGET || "http://127.0.0.1:8900";
const devPort = Number(process.env.VITE_PORT || 5190);

export default defineConfig(({ command }) => ({
  // 现有前端资源仍放在 app/static，Vite 直接以它为根目录：
  // - dev：/static/ 下提供 ES module 页面，/api 与 /ws 代理到 FastAPI；
  // - build：输出到 app/static/dist，由 FastAPI 在根路径优先托管。
  root: "app/static",
  base: command === "build" ? "/static/dist/" : "/static/",
  publicDir: false,
  build: {
    outDir: "dist",
    emptyOutDir: true,
    sourcemap: false,
  },
  server: {
    host: "127.0.0.1",
    port: devPort,
    strictPort: true,
    proxy: {
      "/api": {
        target: apiTarget,
        changeOrigin: true,
      },
      "/ws": {
        target: apiTarget,
        changeOrigin: true,
        ws: true,
      },
      "/health": {
        target: apiTarget,
        changeOrigin: true,
      },
    },
  },
  preview: {
    host: "127.0.0.1",
    port: devPort + 1,
    strictPort: true,
  },
}));
