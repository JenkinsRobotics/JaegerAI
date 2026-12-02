import { homedir } from "node:os";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The bundle ships inside the Python package: `python -m jaeger_agent.ui` serves it with no node present.
export default defineConfig({
  plugins: [react()],
  build: { outDir: process.env.JAEGER_STUDIO_DIST || `${homedir()}/.cache/jaeger/studio-ui/dist`, emptyOutDir: true },
  server: {
    proxy: Object.fromEntries(
      ["/api", "/events", "/say", "/health", "/interrupt", "/ui/config", "/agent", "/avatar", "/looks", "/players", "/settings", "/hardware", "/perform", "/texts", "/system", "/assets/file"].map((path) => [
        path,
        {
          target: "http://127.0.0.1:8791",
          changeOrigin: true,
          configure(proxy: {
            on: (
              event: string,
              cb: (request: {
                setHeader: (name: string, value: string) => void;
              }) => void,
            ) => void;
          }) {
            proxy.on("proxyReq", (request) =>
              request.setHeader("Origin", "http://127.0.0.1:8791"),
            );
          },
        },
      ]),
    ),
  },
  test: {
    environment: "jsdom",
    include: ["src/**/*.test.ts", "src/**/*.test.tsx"],
  },
});
