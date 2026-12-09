import { homedir } from 'node:os';
import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';

// The built screen goes outside the repo (Jaeger AI's Golden Rule 1); serve.py serves it from there.
// `python -m jaeger_ai.interfaces.nexus --build` runs this with the same outDir.
const here = (rel: string) => fileURLToPath(new URL(rel, import.meta.url));

export default defineConfig({
  base: './',
  esbuild: { jsx: 'automatic' },
  resolve: {
    dedupe: ['react', 'react-dom'],
    alias: [
      { find: /^lucide-react$/, replacement: here('./node_modules/lucide-react/dist/esm/lucide-react.mjs') },
      { find: /^react\/jsx-runtime$/, replacement: here('./node_modules/react/jsx-runtime.js') },
      { find: /^react\/jsx-dev-runtime$/, replacement: here('./node_modules/react/jsx-dev-runtime.js') },
      { find: /^react$/, replacement: here('./node_modules/react/index.js') },
      { find: /^react-dom$/, replacement: here('./node_modules/react-dom/index.js') },
      { find: /^three$/, replacement: here('./node_modules/three/build/three.module.js') },
      { find: /^three\/addons\/(.*)$/, replacement: `${here('./node_modules/three/examples/jsm')}/$1` },
      { find: /^three\/(.*)$/, replacement: `${here('./node_modules/three')}/$1` },
      { find: /^@pixiv\/three-vrm$/, replacement: here('./node_modules/@pixiv/three-vrm/lib/three-vrm.module.js') },
      { find: /^@jaeger\/ui-kit\/tokens\.css$/, replacement: here('../../../../packages/jaeger-ui-kit/src/tokens.css') },
      { find: /^@jaeger\/ui-kit\/glass\.css$/, replacement: here('../../../../packages/jaeger-ui-kit/src/glass.css') },
      { find: /^@jaeger\/ui-kit\/adaptive\.css$/, replacement: here('../../../../packages/jaeger-ui-kit/src/adaptive.css') },
      { find: /^@jaeger\/ui-kit\/useVisualViewport$/, replacement: here('../../../../packages/jaeger-ui-kit/src/useVisualViewport.ts') },
      { find: /^@jaeger\/ui-kit\/useViewportSegments$/, replacement: here('../../../../packages/jaeger-ui-kit/src/useViewportSegments.ts') },
      { find: /^@jaeger\/ui-kit\/(.+)$/, replacement: `${here('../../../../packages/jaeger-ui-kit/src')}/$1` },
      { find: /^@jaeger\/ui-kit$/, replacement: here('../../../../packages/jaeger-ui-kit/src/index.ts') },
      { find: /^@jaeger\/ui-protocol\/(.+)$/, replacement: `${here('../../../../packages/jaeger-ui-protocol/src')}/$1` },
      { find: /^@jaeger\/ui-protocol$/, replacement: here('../../../../packages/jaeger-ui-protocol/src/index.ts') },
      { find: /^@jaeger\/ui-sdk\/(.+)$/, replacement: `${here('../../../../packages/jaeger-ui-sdk/src')}/$1` },
      { find: /^@jaeger\/ui-sdk$/, replacement: here('../../../../packages/jaeger-ui-sdk/src/index.ts') },
      { find: /^@jaeger\/ui-avatar\/(.+)$/, replacement: `${here('../../../../packages/jaeger-ui-avatar/src')}/$1` },
      { find: /^@jaeger\/ui-avatar$/, replacement: here('../../../../packages/jaeger-ui-avatar/src/index.ts') },
      { find: /^@jaeger\/ui-office\/(.+)$/, replacement: `${here('../../../../packages/jaeger-ui-office/src')}/$1` },
      { find: /^@jaeger\/ui-office$/, replacement: here('../../../../packages/jaeger-ui-office/src/index.ts') },
      { find: /^@jaeger\/ui-features\/(.+)$/, replacement: `${here('../../../../packages/jaeger-ui-features/src')}/$1` },
      { find: /^@jaeger\/ui-features$/, replacement: here('../../../../packages/jaeger-ui-features/src/index.ts') },
    ],
  },
  server: {
    fs: { allow: [here('.'), here('../../../../packages')] },
  },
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
