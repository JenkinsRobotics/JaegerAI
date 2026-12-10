import { defineConfig } from "@playwright/test";

const port = Number(process.env.STUDIO_ACP_PORT || 18819);

export default defineConfig({
  testDir: "./acp-tests",
  workers: 1,
  retries: 0,
  timeout: 45_000,
  expect: { timeout: 15_000 },
  outputDir: process.env.STUDIO_ACP_RESULTS || "/tmp/jaeger-acp-browser-results",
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
    command: `${process.env.AGENT_PYTHON || "python3"} -B dev/scripts/canonical_acp_slice_host.py`,
    cwd: "../../../..",
    url: `http://127.0.0.1:${port}/health`,
    reuseExistingServer: false,
    timeout: 25_000,
  },
});
