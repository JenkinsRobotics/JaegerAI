import { defineConfig } from "@playwright/test";

const port = Number(process.env.STUDIO_CANONICAL_PORT || 18809);

export default defineConfig({
  testDir: "./canonical-tests",
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 15_000 },
  outputDir: process.env.STUDIO_CANONICAL_RESULTS || "/tmp/jaeger-canonical-browser-results",
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1280, height: 860 },
    launchOptions: {
      ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
        ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE }
        : {}),
    },
  },
  webServer: {
    command: `${process.env.AGENT_PYTHON || "python3"} -B dev/scripts/canonical_chat_browser_host.py`,
    cwd: "../../../..",
    url: `http://127.0.0.1:${port}/health`,
    reuseExistingServer: false,
    timeout: 20_000,
  },
});
