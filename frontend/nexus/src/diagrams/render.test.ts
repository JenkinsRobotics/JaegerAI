import test from 'node:test';
import assert from 'node:assert/strict';
import { diagramImage } from './render.ts';

test('renders labeled diagrams locally as passive images for both themes', async () => {
  for (const dark of [true,false]) {
    for (const source of ['flowchart TD\n A[Owner] --> B[Gateway]\n B <--> C[Memory]', 'sequenceDiagram\nOwner->>Gateway: Hello']) {
      const image = await diagramImage(source, dark);
      const svg = decodeURIComponent(image.src);
      assert.match(svg, /^data:image\/svg\+xml.*<svg /);
      assert.match(svg, /Owner/);
      assert.match(svg, /Gateway/);
      if (source.startsWith('flowchart')) {
        assert.match(svg, /marker-start="url\(#arrowhead-start\)"/);
        assert.match(svg, /<marker id="arrowhead-start"[^>]+orient="auto"/);
      }
      assert.doesNotMatch(svg, /@import|fonts.googleapis|<script/);
      assert.ok(image.width > 0 && image.height > 0);
    }
  }
});

test('keeps unsupported, active and oversized content out of the image', async () => {
  for (const body of ['pie\n "A": 20','flowchart TD', 'flowchart LR\nA --> B\nclick A "https://example.com"',
    'graph TD\nA[<script>alert(1)</script>]','graph TD\nA --> B\n' + 'x'.repeat(16000)]) {
    await assert.rejects(diagramImage(body, false));
  }
});
