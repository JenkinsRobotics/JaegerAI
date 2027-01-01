import { test } from 'node:test';
import assert from 'node:assert/strict';
import { parseMarkdown, parseInline, safeHref, safeImageSrc, type MdBlock, type MdInline } from './markdown.ts';

const para = (src: string) => parseMarkdown(src)[0];
const inline = (src: string) => parseInline(src);
const T = (text: string): MdInline => ({ type: 'text', text });

test('paragraphs: one per blank-line-separated group, soft breaks become spaces, hard breaks stay', () => {
  const blocks = parseMarkdown('First line\nsecond line\n\nThird *para*');
  assert.equal(blocks.length, 2);
  assert.deepEqual(blocks[0], { type: 'paragraph', children: [T('First line'), T(' '), T('second line')] });
  assert.equal(blocks[1].type, 'paragraph');
  const hard = para('line one  \nline two');
  assert.deepEqual(hard, { type: 'paragraph', children: [T('line one'), { type: 'break' }, T('line two')] });
});

test('headings carry their level and inline markup', () => {
  assert.deepEqual(parseMarkdown('# Title\n\n### Small **thing** ###'), [
    { type: 'heading', level: 1, children: [T('Title')] },
    { type: 'heading', level: 3, children: [T('Small '), { type: 'strong', children: [T('thing')] }] },
  ]);
});

test('bold and italic', () => {
  assert.deepEqual(inline('**bold** and *italic* and __under__ and _em_'), [
    { type: 'strong', children: [T('bold')] }, T(' and '), { type: 'em', children: [T('italic')] }, T(' and '),
    { type: 'strong', children: [T('under')] }, T(' and '), { type: 'em', children: [T('em')] },
  ]);
  assert.deepEqual(inline('**bold with *nested* em**'), [{ type: 'strong', children: [T('bold with '), { type: 'em', children: [T('nested')] }, T(' em')] }]);
  // not emphasis: arithmetic, snake_case, and an unclosed run mid-stream
  assert.deepEqual(inline('5 * 3 = 15'), [T('5 * 3 = 15')]);
  assert.deepEqual(inline('snake_case_name stays'), [T('snake_case_name stays')]);
  assert.deepEqual(inline('still **open'), [T('still **open')]);
  assert.deepEqual(inline('** spaced ** out'), [T('** spaced ** out')]);
});

test('inline code keeps its content literal', () => {
  assert.deepEqual(inline('use `x < y` and ``a ` b`` now'), [T('use '), { type: 'code', text: 'x < y' }, T(' and '), { type: 'code', text: 'a ` b' }, T(' now')]);
  assert.deepEqual(inline('`<b>not bold</b>`'), [{ type: 'code', text: '<b>not bold</b>' }]);
});

test('links: https only, with the label as inline content', () => {
  assert.deepEqual(inline('see [the **docs**](https://example.com/a?b=1) now'), [
    T('see '), { type: 'link', href: 'https://example.com/a?b=1', children: [T('the '), { type: 'strong', children: [T('docs')] }] }, T(' now'),
  ]);
  assert.deepEqual(inline('[nested [brackets]](https://example.com)'), [{ type: 'link', href: 'https://example.com', children: [T('nested [brackets]')] }]);
  assert.deepEqual(inline('<https://example.com/x>'), [{ type: 'link', href: 'https://example.com/x', children: [T('https://example.com/x')] }]);
  for (const bad of ['http://example.com', 'javascript:alert(1)', 'data:text/html,x', '//example.com', 'ftp://example.com']) {
    assert.equal(safeHref(bad), null, bad);
  }
  assert.equal(safeHref(' https://example.com/p '), 'https://example.com/p');
  assert.equal(safeHref('HTTPS://EXAMPLE.COM'), 'HTTPS://EXAMPLE.COM');
  // an unsafe link is shown as its literal text, never as a link
  assert.deepEqual(inline('[x](javascript:alert(1))'), [T('[x](javascript:alert(1))')]);
});

test('lists: bullets and numbers, items keep inline markup, a blank line between items does not end the list', () => {
  assert.deepEqual(parseMarkdown('- one\n- two **bold**\n* three'), [
    { type: 'list', ordered: false, start: 1, items: [[T('one')], [T('two '), { type: 'strong', children: [T('bold')] }], [T('three')]] },
  ]);
  assert.deepEqual(parseMarkdown('1. first\n2) second\n\n3. third\n\nAfter'), [
    { type: 'list', ordered: true, start: 1, items: [[T('first')], [T('second')], [T('third')]] },
    { type: 'paragraph', children: [T('After')] },
  ]);
  assert.deepEqual(parseMarkdown('3. third\n4. fourth')[0], { type: 'list', ordered: true, start: 3, items: [[T('third')], [T('fourth')]] });
  assert.deepEqual(parseMarkdown('- item\n  continued line'), [{ type: 'list', ordered: false, start: 1, items: [[T('item continued line')]] }]);
});

test('fenced code blocks keep their text verbatim with a language label; an unclosed fence runs to the end', () => {
  const src = 'Before\n```ts\nconst x = "<b>" * 2;\n# not a heading\n```\nAfter';
  const blocks = parseMarkdown(src);
  assert.equal(blocks.length, 3);
  assert.deepEqual(blocks[1], { type: 'code', lang: 'ts', code: 'const x = "<b>" * 2;\n# not a heading' });
  assert.equal(blocks[2].type, 'paragraph');
  assert.deepEqual(parseMarkdown('```'), [{ type: 'code', lang: '', code: '' }]);
  assert.deepEqual(parseMarkdown('```python title=x\nprint(1)'), [{ type: 'code', lang: 'python', code: 'print(1)' }]);
  assert.deepEqual(parseMarkdown('~~~md\n``` nested\n~~~'), [{ type: 'code', lang: 'md', code: '``` nested' }]);
  assert.deepEqual(parseMarkdown('```\nline\n```'), [{ type: 'code', lang: '', code: 'line' }]);
});

test('markdown images: on their own line as a block, inline otherwise; https or raster data URLs only', () => {
  const png = 'data:image/png;base64,iVBORw0KGgo=';
  assert.deepEqual(parseMarkdown('![chart](https://example.com/chart.png "Chart")'), [{ type: 'image', src: 'https://example.com/chart.png', alt: 'chart' }]);
  assert.deepEqual(parseMarkdown(`![pic](${png})`), [{ type: 'image', src: png, alt: 'pic' }]);
  assert.deepEqual(inline('a ![x](https://example.com/x.png) b'), [T('a '), { type: 'image', src: 'https://example.com/x.png', alt: 'x' }, T(' b')]);
  for (const bad of ['http://example.com/a.png', 'javascript:alert(1)', 'data:image/svg+xml;base64,PHN2Zz4=', 'data:text/html;base64,PGI+', '//x.png']) {
    assert.equal(safeImageSrc(bad), null, bad);
  }
  // an unsafe image is its alt text, never an element
  assert.deepEqual(inline('![x](http://evil.example/x.png)'), [T('x')]);
});

test('raw HTML never passes through: it is only ever text, in every position', () => {
  const src = '<img src=x onerror="alert(1)">\n\n<script>alert(2)</script>\n\n[link](https://example.com "x") <a href="javascript:alert(3)">click</a>\n\n<div onclick="x">**bold**</div>\n\n```html\n<b>in code</b>\n```\n\n[<img src=x onerror=alert(4)>](https://example.com/page)';
  const blocks: MdBlock[] = parseMarkdown(src);
  const flat = JSON.stringify(blocks);
  assert.ok(!flat.includes('"type":"html"'));
  const types = new Set<string>();
  const walk = (n: unknown) => { if (Array.isArray(n)) n.forEach(walk); else if (n && typeof n === 'object') { const o = n as { type: string; children?: unknown }; types.add(o.type); if (o.children) walk(o.children); } };
  walk(blocks);
  assert.deepEqual([...types].sort(), ['code', 'link', 'paragraph', 'strong', 'text']);
  assert.deepEqual(blocks[0], { type: 'paragraph', children: [T('<img src=x onerror="alert(1)">')] });
  // a link label that contains HTML stays text inside the link
  const linkBlock = blocks[blocks.length - 1] as { children: MdInline[] };
  const link = linkBlock.children.find((c) => c.type === 'link') as { href: string; children: MdInline[] };
  assert.equal(link.href, 'https://example.com/page');
  assert.deepEqual(link.children, [T('<img src=x onerror=alert(4)>')]);
  // attributes cannot ride in through a URL: quotes, spaces and angle brackets make it not a URL
  assert.equal(safeHref('https://example.com" onclick="alert(1)'), null);
  assert.equal(safeHref('https://example.com/"><script>'), null);
  assert.deepEqual(parseMarkdown('[x](https://example.com/"><script>)'), [{ type: 'paragraph', children: [T('[x](https://example.com/"><script>)')] }]);
});

test('escapes and empty input', () => {
  assert.deepEqual(inline('\\*not italic\\*'), [T('*not italic*')]);
  assert.deepEqual(parseMarkdown(''), []);
  assert.deepEqual(parseMarkdown('\n\n'), []);
});

test('only completed Mermaid fences become diagrams, preserving source and ordinary code', () => {
  const para = (text: string) => parseMarkdown(text, false, true)[0];
  const src = 'flowchart TD\nA --> B';
  const start = '```Mermaid\n' + src;
  assert.equal(para(start).type, 'code');
  assert.deepEqual(para(start+'\n```'), {type:'diagram', code:src});
  assert.equal(para('```js\n'+src+'\n```').type, 'code');
  assert.deepEqual(para('  ~~~~ Mermaid\n'+src+'\n  ~~~~'), {type:'diagram', code:src});
  assert.equal(parseMarkdown(start+'\n```\n'+start+'\n```').length, 2);
});
