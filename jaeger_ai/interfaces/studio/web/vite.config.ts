import { homedir } from "node:os";
import { fileURLToPath } from "node:url";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const fromHere = (rel: string) => fileURLToPath(new URL(rel, import.meta.url));

// The bundle ships inside the Python package: `python -m jaeger_agent.ui` serves it with no node present.
export default defineConfig({
  plugins: [react()],
  resolve: {
    dedupe: ["react", "react-dom"],
    alias: [
      { find: /^lucide-react$/, replacement: fromHere("./node_modules/lucide-react/dist/esm/lucide-react.mjs") },
      { find: /^react\/jsx-runtime$/, replacement: fromHere("./node_modules/react/jsx-runtime.js") },
      { find: /^react\/jsx-dev-runtime$/, replacement: fromHere("./node_modules/react/jsx-dev-runtime.js") },
      { find: /^react$/, replacement: fromHere("./node_modules/react/index.js") },
      { find: /^react-dom$/, replacement: fromHere("./node_modules/react-dom/index.js") },
      { find: /^three$/, replacement: fromHere("./node_modules/three/build/three.module.js") },
      { find: /^three\/(.*)$/, replacement: `${fromHere("./node_modules/three")}/$1` },
      { find: /^@pixiv\/three-vrm$/, replacement: fromHere("./node_modules/@pixiv/three-vrm/lib/three-vrm.module.js") },
      { find: /^@jaeger\/ui-kit\/tokens\.css$/, replacement: fromHere("../../../../packages/jaeger-ui-kit/src/tokens.css") },
      { find: /^@jaeger\/ui-kit\/glass\.css$/, replacement: fromHere("../../../../packages/jaeger-ui-kit/src/glass.css") },
      { find: /^@jaeger\/ui-kit\/adaptive\.css$/, replacement: fromHere("../../../../packages/jaeger-ui-kit/src/adaptive.css") },
      { find: /^@jaeger\/ui-kit\/useVisualViewport$/, replacement: fromHere("../../../../packages/jaeger-ui-kit/src/useVisualViewport.ts") },
      { find: /^@jaeger\/ui-kit\/useViewportSegments$/, replacement: fromHere("../../../../packages/jaeger-ui-kit/src/useViewportSegments.ts") },
      { find: /^@jaeger\/ui-kit\/(.+)$/, replacement: `${fromHere("../../../../packages/jaeger-ui-kit/src")}/$1` },
      { find: /^@jaeger\/ui-kit$/, replacement: fromHere("../../../../packages/jaeger-ui-kit/src/index.ts") },
      { find: /^@jaeger\/ui-protocol\/(.+)$/, replacement: `${fromHere("../../../../packages/jaeger-ui-protocol/src")}/$1` },
      { find: /^@jaeger\/ui-protocol$/, replacement: fromHere("../../../../packages/jaeger-ui-protocol/src/index.ts") },
      { find: /^@jaeger\/ui-sdk\/(.+)$/, replacement: `${fromHere("../../../../packages/jaeger-ui-sdk/src")}/$1` },
      { find: /^@jaeger\/ui-sdk$/, replacement: fromHere("../../../../packages/jaeger-ui-sdk/src/index.ts") },
      { find: /^@jaeger\/ui-avatar\/(.+)$/, replacement: `${fromHere("../../../../packages/jaeger-ui-avatar/src")}/$1` },
      { find: /^@jaeger\/ui-avatar$/, replacement: fromHere("../../../../packages/jaeger-ui-avatar/src/index.ts") },
      { find: /^@jaeger\/ui-office\/(.+)$/, replacement: `${fromHere("../../../../packages/jaeger-ui-office/src")}/$1` },
      { find: /^@jaeger\/ui-office$/, replacement: fromHere("../../../../packages/jaeger-ui-office/src/index.ts") },
      { find: /^@jaeger\/ui-features\/(.+)$/, replacement: `${fromHere("../../../../packages/jaeger-ui-features/src")}/$1` },
      { find: /^@jaeger\/ui-features$/, replacement: fromHere("../../../../packages/jaeger-ui-features/src/index.ts") },
    ],
  },
  build: { outDir: process.env.JAEGER_STUDIO_DIST || `${homedir()}/.cache/jaeger/studio-ui/dist`, emptyOutDir: true },
  server: {
    fs: { allow: [fromHere("."), fromHere("../../../../packages")] },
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
