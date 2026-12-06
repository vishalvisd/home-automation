import { defineConfig, loadEnv } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig(({ mode }) => {
  const environment = loadEnv(mode, process.cwd(), "");

  const backendTarget =
    environment.VITE_BACKEND_TARGET || "http://192.168.1.31:8000";

  return {
    plugins: [
      react(),
      tailwindcss(),
    ],
    server: {
      proxy: {
        // xfwd marks the request as passed on, as Tailscale does. So a
        // backend on this Mac asks the preview for the admin password
        // like any visitor, instead of taking it for "the Pi itself".
        "/api": {
          target: backendTarget,
          changeOrigin: true,
          xfwd: true,
        },
        "/health": {
          target: backendTarget,
          changeOrigin: true,
          xfwd: true,
        },
      },
    },
  };
});