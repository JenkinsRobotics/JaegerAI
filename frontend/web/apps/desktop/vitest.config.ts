import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import type { TestProjectInlineConfiguration } from 'vitest/config'
import { configDefaults, defineConfig } from 'vitest/config'

const DESKTOP_ROOT = path.dirname(fileURLToPath(import.meta.url))
// Match Vitest's `@vitest-environment jsdom` / `@jest-environment jsdom` comment directive
// anywhere in the file so a long leading header never hides a directive Vitest would honor.
const JSDOM_DIRECTIVE_RE = /(?:^|\r?\n)\s*(?:\/\/|\/\*+|\*)\s*@(?:vitest|jest)-environment\s+jsdom\b/

// Pure TypeScript unit tests (`src/**/*.test.ts`) default to plain `node` (`ui-node`) so they
// skip jsdom construction and @testing-library/react setup. Any `.test.ts` file that touches
// DOM/window/document/localStorage opts into `ui` via `// @vitest-environment jsdom`,
// keeping the partition self-maintaining with zero config edits.
export function discoverJsdomTsFiles(desktopRoot = DESKTOP_ROOT): string[] {
  const srcRoot = path.join(desktopRoot, 'src')
  const jsdomFiles: string[] = []

  for (const entry of fs.readdirSync(srcRoot, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile() || !entry.name.endsWith('.test.ts')) {
      continue
    }

    const abs = path.join(entry.parentPath, entry.name)
    if (JSDOM_DIRECTIVE_RE.test(fs.readFileSync(abs, 'utf8'))) {
      jsdomFiles.push(path.relative(desktopRoot, abs).replaceAll('\\', '/'))
    }
  }

  return jsdomFiles.sort()
}

export function createUiTestProjects(
  desktopRoot = DESKTOP_ROOT
): [TestProjectInlineConfiguration, TestProjectInlineConfiguration] {
  const jsdomTsFiles = discoverJsdomTsFiles(desktopRoot)

  // Exercise the retained policy branches without exposing a layout switch to users.
  // Explicit .ts imports still exercise the shipped single-shell module directly.
  const alias = [{
    find: /^(?:@\/store\/|\.\/)shell-variant$/,
    replacement: path.join(desktopRoot, 'src/test/shell-choice.ts')
  }]

  const reactUi: TestProjectInlineConfiguration = {
    extends: './vite.config.ts',
    test: {
      alias,
      name: 'ui',
      environment: 'jsdom',
      isolate: false,
      sequence: { shuffle: true },
      // Keep padding and wrapping regressions observable instead of mocking the stylesheets away.
      css: { include: [/status-stack\.css$/, /github-pr-link\.css$/, /linear-issue-link\.css$/] },
      setupFiles: ['./vitest.setup.ts'],
      include: ['src/**/*.test.tsx', ...jsdomTsFiles],
      globals: true,
      // React 19.1+ stubs `react`.act to undefined in the production build;
      // @testing-library/react's act() delegates to it and throws
      // "React.act is not a function" when NODE_ENV=production. Force the
      // development build for the test worker so `act` resolves to a real
      // function, regardless of any ambient NODE_ENV (e.g. a shell that
      // inherited NODE_ENV=production from a desktop launch).
      env: { NODE_ENV: 'development' },
      testTimeout: 30_000,
      hookTimeout: 30_000
    }
  }

  const uiNode: TestProjectInlineConfiguration = {
    extends: './vite.config.ts',
    test: {
      alias,
      name: 'ui-node',
      environment: 'node',
      isolate: false,
      sequence: { shuffle: true },
      setupFiles: ['./vitest.node-setup.ts'],
      include: ['src/**/*.test.ts'],
      exclude: [...configDefaults.exclude, ...jsdomTsFiles],
      globals: true,
      env: { NODE_ENV: 'development' },
      testTimeout: 30_000,
      hookTimeout: 30_000
    }
  }

  return [reactUi, uiNode]
}

const [reactUi, uiNode] = createUiTestProjects()

export default defineConfig({
  test: {
    maxWorkers: 2,
    globalSetup: ['./vitest.run-tmp.ts'],
    projects: [reactUi, uiNode]
  }
})
