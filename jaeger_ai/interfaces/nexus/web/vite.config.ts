import { defineConfig } from 'vite';
// The built screen goes outside the repo (Jaeger AI's Golden Rule 1); serve.py serves it from there.
// `python -m jaeger_ai.interfaces.nexus --build` runs this with the same outDir.
import { homedir } from 'node:os';
export default defineConfig({
  base: './',
  esbuild: { jsx: 'automatic' },
  build: {
    outDir: `${homedir()}/.cache/jaeger/nexus-ui/dist`,
    emptyOutDir: true,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return undefined;
          if (id.includes('react-dom') || id.includes('/react/') || id.includes('scheduler')) return 'vendor-react';
          if (id.includes('three')) return 'vendor-three';
          if (id.includes('mermaid') || id.includes('cytoscape') || id.includes('elkjs') || id.includes('d3')) return 'vendor-diagrams';
          return undefined;
        },
      },
    },
  },
});
