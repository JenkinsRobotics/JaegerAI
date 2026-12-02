import { defineConfig } from "@playwright/test";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
const state = mkdtempSync(join(tmpdir(), "jaeger-operator-ui-"));
const port = Number(process.env.AGENT_UI_TEST_PORT || 8793);
const python = process.env.AGENT_PYTHON || "python3";
export default defineConfig({
  testDir: "./tests",
  workers: 1,
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1440, height: 980 },
    launchOptions: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
      ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE }
      : {},
  },
  webServer: {
    command: `${python} -m jaeger_agent.ui --port ${port} --state-dir ${state} --no-open`,
    cwd: "..",
    url: `http://127.0.0.1:${port}/health`,
    reuseExistingServer: false,
    env: { JAEGER_AGENT_NO_SKILLS: "1" },
    timeout: 30000,
  },
});
