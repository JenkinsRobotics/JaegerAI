import { defineConfig } from '@playwright/test';
const port = Number(process.env.STUDIO_TEST_PORT || 18797);
export default defineConfig({
  testDir: './product-tests',
  workers: 1,
  retries: process.env.CI ? 1 : 0,
  timeout: process.env.CI ? 90000 : 60000,
  expect: { timeout: process.env.CI ? 30000 : 15000 },
  outputDir: process.env.STUDIO_TEST_RESULTS || '/tmp/jaeger-ai-1.0.6-browser-results',
  use: {
    baseURL: `http://127.0.0.1:${port}`,
    viewport: { width: 1440, height: 980 },
    launchOptions: {
      args:
        process.platform === 'darwin' && !process.env.PLAYWRIGHT_FORCE_SWIFTSHADER
          ? ['--enable-webgl', '--use-angle=metal']
          : ['--enable-webgl', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'],
      ...(process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE
        ? { executablePath: process.env.PLAYWRIGHT_CHROMIUM_EXECUTABLE }
        : {}),
    },
  },
  webServer: {
    command: `${process.env.AGENT_PYTHON || 'python3'} -B -m jaeger_ai.interfaces.studio.tests.e2e_host`,
    cwd: '../../../..',
    url: `http://127.0.0.1:${port}/health`,
    reuseExistingServer: false,
    timeout: 30000,
  },
});
