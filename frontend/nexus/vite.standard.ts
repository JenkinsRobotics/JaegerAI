import { cp } from 'node:fs/promises';
import { resolve } from 'node:path';
import { defineConfig } from 'vite';

export default defineConfig({
  envDir: false,
  esbuild: { jsx: 'automatic' },
  build: {
    outDir: 'dist-standard', emptyOutDir: true, copyPublicDir: false, modulePreload: false,
    rollupOptions: { input: 'standard.html' },
  },
  plugins: [{ name: 'standard-assets', async writeBundle(options) {
    for (const asset of ['jaeger-mark.svg', 'fonts']) {
      await cp(resolve('public', asset), resolve(options.dir!, asset), { recursive: true });
    }
  } }],
});