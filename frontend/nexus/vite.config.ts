import { defineConfig } from 'vite';
export default defineConfig({
  base: '/',
  build: { outDir: 'dist', emptyOutDir: true, copyPublicDir: false },
  plugins: [{ name: 'nexus-public-assets', async writeBundle(options) {
    const { cp } = await import('node:fs/promises');
    const { resolve } = await import('node:path');
    if (!options.dir) throw new Error('Missing Nexus output directory');
    for (const asset of ['fonts', 'office', 'jaeger-mark.svg', 'pixelarticons-LICENSE.txt']) {
      await cp(resolve('public', asset), resolve(options.dir, asset), { recursive: true });
    }
  } }],
  esbuild: { jsx: 'automatic' },
});
