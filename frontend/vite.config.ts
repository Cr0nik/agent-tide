import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";

export default defineConfig(({ mode }) => {
  const procEnv =
    (globalThis as { process?: { env?: Record<string, string | undefined> } }).process?.env ?? {};
  const env = { ...loadEnv(mode, ".", ""), ...procEnv };

  const backendPort = env.AGENT_TIDE_BACKEND_PORT || env.BACKEND_PORT || "8420";
  const backendTarget = env.AGENT_TIDE_BACKEND_URL || `http://127.0.0.1:${backendPort}`;
  const frontendPort = Number(env.AGENT_TIDE_FRONTEND_PORT || env.FRONTEND_PORT || "5173") || 5173;

  const apiProxy = {
    "/api": {
      target: backendTarget,
      changeOrigin: true,
      ws: true,
      timeout: 0,
      proxyTimeout: 0,
    },
  };

  return {
    plugins: [react()],
    server: {
      host: "127.0.0.1",
      port: frontendPort,
      strictPort: false,
      proxy: apiProxy,
    },
    preview: {
      host: "127.0.0.1",
      port: frontendPort,
      strictPort: false,
      proxy: apiProxy,
    },
  };
});
