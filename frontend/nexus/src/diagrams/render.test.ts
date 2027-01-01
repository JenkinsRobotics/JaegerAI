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

test('preserves safe flowchart node colors from a completed browser turn', async () => {
  const source = [
    'flowchart TD', ' A["Observed station visibility"]', ' A --> D["Grove · 35 km"]',
    ' D --> G["SKY-42"]', '', ' style D fill:#166534,color:#fff',
    ' style G fill:#1d4ed8,stroke:#036,color:#FFF',
  ].join('\n');
  for (const dark of [false, true]) {
    const svg = decodeURIComponent((await diagramImage(source, dark)).src);
    assert.match(svg, /fill="#166534"/);
    assert.match(svg, /fill="#1d4ed8"/);
    assert.match(svg, />Grove · 35 km<\/text>/);
    assert.match(svg, />SKY-42<\/text>/);
  }
});

test('rejects non-color directives, remote resources and trailing commands alongside safe styles', async () => {
  for (const line of [
    'style A fill:url(https://example.org/pixel)', 'style A fill:#fff,opacity:0',
    'style A fill:#fff;click B "https://example.org"', 'style A fill:#fff,stroke:#aaa" onload="alert(1)',
    'style B color:#def; style A fill:var(--other)', 'style B fill:#abc\nclassDef x fill:#eee',
    'style B fill:#abc\nlinkStyle 0 stroke:#f00', 'style B fill:#abc\nclick B callback',
  ]) {
    await assert.rejects(diagramImage('flowchart TD\nA --> B\nstyle A color:#abc\n' + line, false));
  }
});
