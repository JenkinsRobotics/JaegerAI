// Adapted from JaegerAI Nexus 822a3437; Apache-2.0. No raw model HTML is executed.
import { createElement, Fragment, memo, useEffect, useId, useMemo, useRef, useState, type ReactNode } from 'react';
import { ErrorBoundary, parseSafeUrl } from './ErrorBoundary';
import { PatchmarkStream } from './vendor/patchmark/stream';
import type { BlockKind, InlineNode, MarkdownBlock as PatchmarkBlock } from './vendor/patchmark/types';

export type ReplyVisual = {
  kind: 'mermaid' | 'artifact' | 'chart' | 'table';
  title?: string;
  caption?: string;
  source?: string;
  url?: string;
  fallback_text?: string;
  unit?: string;
  series?: Array<{ label: string; value: number }>;
};

const AUTHORIZED_MEDIA_PREFIXES = ['/v1/library/', '/workspace-api/v1/library/', '/agent/media/', '/agent/upload/'];

function authorizedArtifactUrl(raw: string): string | null {
  const s = (raw || '').trim();
  if (!s || s.includes('..') || /[\r\n]/.test(s)) return null;
  for (const prefix of AUTHORIZED_MEDIA_PREFIXES) {
    if (s.startsWith(prefix)) return s;
  }
  return null;
}

function sanitizeMermaidSource(src: string): string {
  return (src || '').replace(/(\b[A-Za-z0-9_-]+)\[([^\]"\n]*\([^\]"\n]*\)[^\]"\n]*)\]/g, '$1["$2"]');
}

let mermaidInitDone = false;

function MermaidDiagram({ source, streaming, title, caption }: { source: string; streaming: boolean; title?: string; caption?: string }) {
  const reactId = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const [svg, setSvg] = useState<string>('');
  const [showSource, setShowSource] = useState(false);

  useEffect(() => {
    if (streaming || !source.trim()) return;
    let alive = true;
    void (async () => {
      try {
        const mod = await import('mermaid');
        const mermaid = mod.default || mod;
        if (!mermaidInitDone) {
          mermaid.initialize({ startOnLoad: false, theme: 'dark', securityLevel: 'strict' });
          mermaidInitDone = true;
        }
        const { svg: rendered } = await mermaid.render(`mmd_${reactId}_${Date.now()}`, sanitizeMermaidSource(source));
        if (alive) setSvg(rendered);
      } catch {
        if (alive) setSvg('');
      }
    })();
    return () => { alive = false; };
  }, [source, streaming, reactId]);

  return (
    <figure
      className="reply-mermaid"
      style={{
        margin: '10px 0',
        padding: 12,
        minHeight: 140,
        borderRadius: 10,
        border: '1px solid rgba(255,255,255,0.1)',
        background: 'rgba(10,14,22,0.72)',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 8, fontSize: 12, opacity: 0.78 }}>
        <strong>{title || (streaming ? 'Building diagram…' : 'Diagram')}</strong>
        {!streaming && svg ? (
          <button type="button" style={{ padding: '2px 8px', fontSize: 11 }} onClick={() => setShowSource(v => !v)}>
            {showSource ? 'Show diagram' : 'View source'}
          </button>
        ) : null}
      </div>
      {svg && !showSource && !streaming ? (
        <div className="reply-mermaid-svg" style={{ overflowX: 'auto', display: 'flex', justifyContent: 'center' }} dangerouslySetInnerHTML={{ __html: svg }} />
      ) : (
        <pre style={{ margin: 0 }}><code>{source}</code></pre>
      )}
      {caption ? <figcaption style={{ fontSize: 12, opacity: 0.72, marginTop: 6 }}>{caption}</figcaption> : null}
    </figure>
  );
}

function AuthorizedMediaPreview({ href, alt }: { href: string; alt: string }) {
  const [failed, setFailed] = useState(false);
  const safe = authorizedArtifactUrl(href);
  if (!safe || failed) return <Fragment>{alt}</Fragment>;
  const low = safe.toLowerCase();
  if (/\.(mp4|webm|mov)(\?|$)/.test(low)) {
    return <video src={safe} controls preload="metadata" style={{ maxWidth: '100%', borderRadius: 8 }} onError={() => setFailed(true)} />;
  }
  if (/\.(mp3|wav|m4a|ogg|aac)(\?|$)/.test(low)) {
    return <audio src={safe} controls preload="metadata" onError={() => setFailed(true)} />;
  }
  return <img src={safe} alt={alt} loading="lazy" style={{ maxWidth: '100%', maxHeight: 360, borderRadius: 8 }} onError={() => setFailed(true)} />;
}

function webLink(href: string): string | undefined {
  const url = parseSafeUrl(href, { allowedProtocols: ['http:', 'https:'] });
  return url ? url.href : undefined;
}

function inlines(nodes: InlineNode[]): ReactNode {
  return nodes.map((node, i) => {
    switch (node.type) {
      case 'text': return <Fragment key={i}>{node.text}</Fragment>;
      case 'strong': return <strong key={i}>{inlines(node.children)}</strong>;
      case 'em': return <em key={i}>{inlines(node.children)}</em>;
      case 'del': return <del key={i}>{inlines(node.children)}</del>;
      case 'code': return <code key={i}>{node.text}</code>;
      case 'math': return <code key={i}>{node.source}</code>;
      case 'link': {
        const href = webLink(node.href);
        return href ? <a key={i} href={href} target="_blank" rel="noopener noreferrer">{inlines(node.children)}</a>
          : <Fragment key={i}>{inlines(node.children)}</Fragment>;
      }
      case 'image': return <AuthorizedMediaPreview key={i} href={node.src} alt={node.alt} />;
      case 'html_inline': return <Fragment key={i}>{node.raw}</Fragment>;
      case 'br': return <br key={i} />;
    }
  });
}

function blocks(nodes: BlockKind[], streaming: boolean, tight = false) {
  return nodes.map((node, i) => <Fragment key={i}>{tight && node.type === 'paragraph' ? inlines(node.inlines) : block(node, streaming)}</Fragment>);
}

function block(node: BlockKind, streaming: boolean): ReactNode {
  switch (node.type) {
    case 'paragraph': return <p>{inlines(node.inlines)}</p>;
    case 'heading': return createElement(`h${node.level}`, undefined, inlines(node.inlines));
    case 'mermaid':
      if (!node.complete && !node.source.trim()) return null;
      return (
        <ErrorBoundary label="Diagram" resetKeys={[node.source]}>
          <MermaidDiagram source={node.source} streaming={streaming && !node.complete} />
        </ErrorBoundary>
      );
    case 'code':
      if (!node.complete && !node.source.trim()) return null;
      return <pre data-complete={node.complete ? 'true' : 'false'}><code>{node.source}</code></pre>;
    case 'math':
      return <pre><code>{node.source}</code></pre>;
    case 'group': return blocks(node.blocks, streaming);
    case 'blockquote': return <blockquote>{blocks(node.blocks, streaming)}</blockquote>;
    case 'html_block': return <pre>{node.raw}</pre>;
    case 'hr': return <hr />;
    case 'list': {
      const items = node.items.map((item, i) => <li key={i}>
        {typeof item.checked === 'boolean' ? <input aria-label="Task completed" type="checkbox" checked={item.checked} disabled /> : null}
        {blocks(item.blocks, streaming, node.tight)}
      </li>);
      return node.ordered ? <ol start={node.start}>{items}</ol> : <ul>{items}</ul>;
    }
    case 'table': return <div className="reply-table"><table>
      <thead><tr>{node.headers.map((cell, i) => <th key={i} scope="col" style={{ textAlign: node.align[i] ?? undefined }}>{inlines(cell)}</th>)}</tr></thead>
      <tbody>{node.rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j} style={{ textAlign: node.align[j] ?? undefined }}>{inlines(cell)}</td>)}</tr>)}</tbody>
    </table></div>;
  }
}

const MarkdownBlock = memo(function MarkdownBlock({ item, streaming }: { item: PatchmarkBlock; streaming: boolean }) {
  return <Fragment>{block(item.kind, streaming)}</Fragment>;
});

interface StreamEntry {
  key: string;
  stream: PatchmarkStream;
  lastText: string;
  lastStreaming: boolean;
  blocks: ReadonlyArray<PatchmarkBlock>;
}

// Persist PatchmarkStream per (messageKey, resetEpoch) and memoize settled blocks without injecting untrusted HTML.
export const ReplyMarkdown = memo(function ReplyMarkdown({
  text,
  streaming,
  messageKey = 'default',
  resetEpoch = 0,
}: {
  text: string;
  streaming: boolean;
  messageKey?: string;
  resetEpoch?: number;
}) {
  const entryRef = useRef<StreamEntry | null>(null);
  const scopeKey = `${messageKey}:${resetEpoch}`;
  const normalized = text || '';

  const renderedBlocks = useMemo(() => {
    let entry = entryRef.current;
    if (!entry || entry.key !== scopeKey) {
      entry = {
        key: scopeKey,
        stream: new PatchmarkStream({ heal: true, holdPendingMarkers: true }),
        lastText: '',
        lastStreaming: true,
        blocks: [],
      };
      entryRef.current = entry;
    } else if (entry.lastText === normalized && entry.lastStreaming === streaming) {
      return entry.blocks;
    }

    const frame = entry.stream.update(normalized, { streaming });
    const snapshot = frame.blocks.slice();
    entry.lastText = normalized;
    entry.lastStreaming = streaming;
    entry.blocks = snapshot;
    return snapshot;
  }, [normalized, streaming, scopeKey]);

  return (
    <div className="reply-markdown" data-streaming={streaming ? 'true' : 'false'}>
      {renderedBlocks.map(item =>
        item.status === 'settled' ? (
          <MarkdownBlock key={item.id} item={item} streaming={false} />
        ) : (
          <MarkdownBlock key={item.id} item={item} streaming={streaming} />
        ),
      )}
    </div>
  );
});
