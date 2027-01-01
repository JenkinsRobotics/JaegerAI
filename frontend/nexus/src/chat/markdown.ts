// A small Markdown parser with no library, built for streaming replies. It produces a tree of plain nodes; React renders
// that tree, so raw HTML in the source is only ever text and no attribute or URL from the source is passed through
// unchecked: links must be https URLs, and images must be https URLs or raster image data URLs.
// Blocks: paragraphs, headings, bullet and numbered lists, fenced code blocks with a language label, images.
// Inline: bold, italic, inline code, links, images, hard line breaks. An unclosed fence or emphasis run is shown
// literally until its closing marker arrives.

export type MdInline =
  | { type: 'text'; text: string }
  | { type: 'code'; text: string }
  | { type: 'strong'; children: MdInline[] }
  | { type: 'em'; children: MdInline[] }
  | { type: 'link'; href: string; children: MdInline[] }
  | { type: 'image'; src: string; alt: string }
  | { type: 'break' };

export type MdBlock =
  | { type: 'table'; header: MdInline[][]; rows: MdInline[][][]; align: ('left' | 'right' | 'center')[] }
  | { type: 'paragraph'; children: MdInline[] }
  | { type: 'heading'; level: number; children: MdInline[] }
  | { type: 'list'; ordered: boolean; start: number; items: MdInline[][] }
  | { type: 'diagram'; code: string }
  | { type: 'code'; lang: string; code: string }
  | { type: 'image'; src: string; alt: string };

const HTTPS_URL = /^https:\/\/[^\s<>"'`\\]+$/i;
const IMAGE_DATA_URL = /^data:image\/(?:png|jpeg|jpg|gif|webp|bmp);base64,[a-z0-9+/=\s]+$/i;

/** An https URL with nothing a browser could read as markup, or null. */
export function safeHref(url: string): string | null {
  const trimmed = url.trim();
  return HTTPS_URL.test(trimmed) ? trimmed : null;
}

/** An https image URL, or a base64 data URL of a raster picture (no SVG), or null. */
export function safeImageSrc(url: string): string | null {
  const trimmed = url.trim();
  if (HTTPS_URL.test(trimmed)) return trimmed;
  if (IMAGE_DATA_URL.test(trimmed)) return trimmed.replace(/\s/g, '');
  return null;
}

const FENCE = /^ {0,3}(`{3,}|~{3,})\s*([^`]*)$/;
const HEADING = /^ {0,3}(#{1,6})\s+(.*?)\s*#*\s*$/;
const ITEM = /^(\s*)([-*+]|\d{1,9}[.)])\s+(.*)$/;
const IMAGE_LINE = /^!\[([^\]]*)\]\(([^)\s]+)(?:\s+"[^"]*")?\)\s*$/;
const ESCAPABLE = /[\\`*_{}[\]()#+\-.!~|<>]/;

function isBlockStart(line: string): boolean {
  return FENCE.test(line) || HEADING.test(line) || ITEM.test(line) || IMAGE_LINE.test(line);
}

/** Split source into block nodes. */
function cells(line: string) {
  return line.trim().replace(/^\||(?<!\\)\|$/g, '').split(/(?<!\\)\|/).map(c => c.trim().replace(/\\\|/g, '|'));
}

function tableAt(lines: string[], i: number) {
  if (!lines[i]?.includes('|') || !lines[i+1]?.includes('|')) return false;
  const cols = cells(lines[i+1]);
  return cols.length <= 128 && cols.every(c => /^:?-+:?$/.test(c)) && cells(lines[i]).length === cols.length;
}

export function parseMarkdown(source: string, allowHttp = false, diagrams = false): MdBlock[] {
  const lines = source.replace(/\r\n?/g, '\n').split('\n');
  const blocks: MdBlock[] = [];
  let i = 0;

  const flushParagraph = (start: number, end: number) => {
    const children: MdInline[] = [];
    for (let k = start; k < end; k++) {
      const line = lines[k];
      const hard = /\s{2}$/.test(line);
      const childrenForLine = parseInline(line.trim(), allowHttp);
      if (childrenForLine.length) children.push(...childrenForLine);
      if (k < end - 1) children.push(hard ? { type: 'break' } : { type: 'text', text: ' ' });
    }
    if (children.length) blocks.push({ type: 'paragraph', children });
  };

  while (i < lines.length) {
    const line = lines[i];

    if (tableAt(lines, i)) {
      const header = cells(line).map(c => parseInline(c, allowHttp));
      const align = cells(lines[i+1]).map(c => c.endsWith(':') ? (c.startsWith(':') ? 'center' : 'right') : 'left');
      i += 2;
      const rows: MdInline[][][] = [];
      while (i < lines.length && lines[i].includes('|') && !FENCE.test(lines[i])) {
        const row = cells(lines[i++]);
        rows.push(header.map((_, j) => parseInline(row[j] ?? '', allowHttp)));
      }
      blocks.push({ type: 'table', header, align, rows });
      continue;
    }
    const fence = FENCE.exec(line);
    if (fence) {
      const marker = fence[1][0];
      const length = fence[1].length;
      const body: string[] = [];
      let k = i + 1;
      for (; k < lines.length; k++) {
        const close = /^ {0,3}(`{3,}|~{3,})\s*$/.exec(lines[k]);
        if (close && close[1][0] === marker && close[1].length >= length) break;
        body.push(lines[k]);
      }
      const closed = k < lines.length;
      const lang = cleanLang(fence[2]);
      const code = body.join('\n');
      blocks.push(diagrams && closed && fence[2].trim().toLowerCase() === 'mermaid'
        ? { type: 'diagram', code }
        : { type: 'code', lang, code });
      i = closed ? k + 1 : lines.length;
      continue;
    }

    if (!line.trim()) { i++; continue; }

    const heading = HEADING.exec(line);
    if (heading) {
      blocks.push({ type: 'heading', level: heading[1].length, children: parseInline(heading[2], allowHttp) });
      i++;
      continue;
    }

    if (ITEM.test(line)) {
      const first = ITEM.exec(line)!;
      const ordered = /\d/.test(first[2][0]);
      const start = ordered ? parseInt(first[2], 10) : 1;
      const items: MdInline[][] = [];
      let current: string[] = [first[3]];
      i++;
      for (; i < lines.length; i++) {
        const l = lines[i];
        const m = ITEM.exec(l);
        if (m && m[1].length <= first[1].length + 3) {   // the next item of this list
          items.push(parseInline(current.join(' '), allowHttp));
          current = [m[3]];
          continue;
        }
        if (!l.trim()) {
          // a blank line ends the list unless the next line is another item or an indented continuation
          const next = lines[i + 1] ?? '';
          if (ITEM.test(next) || /^\s{2,}\S/.test(next)) continue;
          break;
        }
        if (/^\s{2,}\S/.test(l)) { current.push(l.trim()); continue; }   // a continuation of the current item
        break;
      }
      items.push(parseInline(current.join(' '), allowHttp));
      blocks.push({ type: 'list', ordered, start, items });
      continue;
    }

    const image = IMAGE_LINE.exec(line);
    if (image) {
      const src = safeImageSrc(image[2]);
      if (src) { blocks.push({ type: 'image', src, alt: image[1] }); i++; continue; }
    }

    const start = i;
    for (i++; i < lines.length && lines[i].trim() && !isBlockStart(lines[i]) && !tableAt(lines, i); i++);
    flushParagraph(start, i);
  }
  return blocks;
}

function cleanLang(info: string): string {
  const word = info.trim().split(/\s+/)[0] ?? '';
  return word.replace(/[^a-zA-Z0-9_+#.-]/g, '').slice(0, 30);
}

type LinkMatch = { label: string; href: string; end: number };

/** `[label](url "title")` starting at the `[`; balanced brackets in the label, escaped brackets allowed. */
function matchLink(src: string, open: number): LinkMatch | null {
  let depth = 1;
  let i = open + 1;
  for (; i < src.length; i++) {
    const ch = src[i];
    if (ch === '\\') { i++; continue; }
    if (ch === '[') depth++;
    else if (ch === ']') { if (--depth === 0) break; }
  }
  if (i >= src.length || src[i] !== ']' || src[i + 1] !== '(') return null;
  const label = src.slice(open + 1, i);
  let j = i + 2;
  let parenDepth = 1;
  for (; j < src.length; j++) {
    const ch = src[j];
    if (ch === '\\') { j++; continue; }
    if (ch === '(') parenDepth++;
    else if (ch === ')') { if (--parenDepth === 0) break; }
  }
  if (j >= src.length || src[j] !== ')') return null;
  const inside = src.slice(i + 2, j);
  const href = inside.match(/^(<[^>]*>|[^\s()]*)/)?.[0]?.replace(/^<|>$/g, '') ?? '';
  return { label, href, end: j + 1 };
}

/** Find the closing run of `marker` after `from`: the same length as the opener, not preceded by whitespace, as in `**x**`. */
function findClosing(src: string, from: number, marker: string, run: number): number {
  for (let i = from; i < src.length; i++) {
    if (src[i] !== marker) continue;
    let n = 0;
    while (src[i + n] === marker) n++;
    if (n === run && !/\s/.test(src[i - 1] ?? '')) return i;
    i += n - 1;
  }
  return -1;
}

function pushText(out: MdInline[], pending: { text: string }) {
  if (pending.text) out.push({ type: 'text', text: pending.text });
  pending.text = '';
}

/** Parse one run of inline markup (no line breaks). */
export function parseInline(src: string, allowHttp = false): MdInline[] {
  const out: MdInline[] = [];
  const pending = { text: '' };
  let i = 0;
  while (i < src.length) {
    const ch = src[i];

    if (ch === '\\' && i + 1 < src.length && ESCAPABLE.test(src[i + 1])) {
      pending.text += src[i + 1];
      i += 2;
      continue;
    }

    if (ch === '`') {
      let run = 0;
      while (src[i + run] === '`') run++;
      const close = findRun(src, i + run, '`', run);
      if (close >= 0) {
        pushText(out, pending);
        out.push({ type: 'code', text: src.slice(i + run, close) });
        i = close + run;
        continue;
      }
      pending.text += '`'.repeat(run);
      i += run;
      continue;
    }

    if (ch === '!' && src[i + 1] === '[') {
      const m = matchLink(src, i + 1);
      if (m) {
        pushText(out, pending);
        const safe = safeImageSrc(m.href);
        if (safe) out.push({ type: 'image', src: safe, alt: m.label });
        else out.push({ type: 'text', text: m.label || m.href });
        i = m.end;
        continue;
      }
    }

    if (ch === '[') {
      const m = matchLink(src, i);
      if (m) {
        pushText(out, pending);
        const safe = safeHref(m.href) ?? (allowHttp && /^http:\/\//i.test(m.href) && safeHref('https:' + m.href.slice(5)) ? m.href : null);
        if (safe) out.push({ type: 'link', href: safe, children: parseInline(m.label, allowHttp) });
        else out.push({ type: 'text', text: src.slice(i, m.end) }); // shown exactly as written
        i = m.end;
        continue;
      }
    }

    if (ch === '<') {
      const auto = /^<((?:https:\/\/)[^\s<>]+)>/i.exec(src.slice(i));
      if (auto) {
        pushText(out, pending);
        out.push({ type: 'link', href: auto[1], children: [{ type: 'text', text: auto[1] }] });
        i += auto[0].length;
        continue;
      }
    }

    if (ch === '*' || ch === '_') {
      let run = 0;
      while (src[i + run] === ch) run++;
      const after = src[i + run] ?? '';
      const before = src[i - 1] ?? '';
      const canOpen = (run === 1 || run === 2) && after !== '' && !/\s/.test(after);
      // an underscore only opens at a word boundary, so snake_case names stay literal
      if (canOpen && (ch !== '_' || !/\w/.test(before))) {
        const close = findClosing(src, i + run, ch, run);
        if (close >= 0) {
          pushText(out, pending);
          const children = parseInline(src.slice(i + run, close), allowHttp);
          out.push(run === 2 ? { type: 'strong', children } : { type: 'em', children });
          i = close + run;
          continue;
        }
      }
      pending.text += ch.repeat(run);
      i += run;
      continue;
    }

    pending.text += ch;
    i++;
  }
  pushText(out, pending);
  return out;
}

function findRun(src: string, from: number, marker: string, run: number): number {
  for (let i = from; i < src.length; i++) {
    if (src[i] === '\\') { i++; continue; }
    if (src[i] !== marker) continue;
    let n = 0;
    while (src[i + n] === marker) n++;
    if (n === run) return i;
    i += n - 1;
  }
  return -1;
}

export { isBlockStart as startsBlock };
