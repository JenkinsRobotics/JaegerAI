import { Component, createElement, Fragment, memo, useContext, useEffect, useId, useMemo, useRef, useState, type ErrorInfo, type ReactNode } from 'react';
import { createMarkdownStream, type PatchmarkStream } from '../../../../../packages/jaeger-ui-kit/src/patchmark/stream';
import type { BlockKind, InlineNode, MarkdownBlock as PatchmarkBlock } from '../../../../../packages/jaeger-ui-kit/src/patchmark/types';

import { BesideChat } from './BrowserPane.tsx';
import type { ReplyVisual } from './chat.ts';
export type { ReplyVisual };

export function parseSafeJson<T = unknown>(raw: unknown, fallback: T | null = null): T | null {
  if (typeof raw !== 'string') return fallback;
  const trimmed = raw.trim();
  if (!trimmed) return fallback;
  try { return JSON.parse(trimmed) as T; } catch { return fallback; }
}

type ErrorBoundaryProps = { children: ReactNode; label?: string; resetKeys?: readonly unknown[] };
type ErrorBoundaryState = { error: Error | null };

export class ErrorBoundary extends Component<ErrorBoundaryProps, ErrorBoundaryState> {
  state: ErrorBoundaryState = { error: null };
  static getDerivedStateFromError(error: Error): ErrorBoundaryState { return { error }; }
  componentDidCatch(_error: Error, _info: ErrorInfo) { /* captured for boundary recovery UI */ }
  componentDidUpdate(prevProps: ErrorBoundaryProps) {
    if (this.state.error && this.props.resetKeys && (!prevProps.resetKeys ||
      prevProps.resetKeys.length !== this.props.resetKeys.length ||
      this.props.resetKeys.some((k, i) => !Object.is(k, prevProps.resetKeys![i])))) {
      this.setState({ error: null });
    }
  }
  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div role="alert" style={{ padding: '10px 12px', margin: '6px 0', borderRadius: 10, border: '1px solid var(--aether-color-border, #344253)', background: 'var(--aether-color-bg-panel, #1b2532)', fontSize: 12.5, display: 'grid', gap: 6 }}>
        <strong>{this.props.label ? `${this.props.label} encountered a rendering issue` : 'This view encountered a rendering issue'}</strong>
        <span style={{ opacity: 0.78, overflowWrap: 'anywhere' }}>{this.state.error.message || 'Unexpected error'}</span>
        <div><button type="button" className="ghost" onClick={() => this.setState({ error: null })}>Retry view</button></div>
      </div>
    );
  }
}

function prefersReducedMotion(): boolean {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return false;
  try { return window.matchMedia('(prefers-reduced-motion: reduce)').matches; } catch { return false; }
}

const AUTHORIZED_MEDIA_PREFIXES = ['/v1/library/', '/workspace-api/v1/library/', '/agent/media/', '/agent/upload/'];

export function authorizedArtifactUrl(raw: string): string | null {
  const s = (raw || '').trim();
  if (!s || s.includes('..') || /[\r\n]/.test(s)) return null;
  for (const prefix of AUTHORIZED_MEDIA_PREFIXES) {
    if (s.startsWith(prefix)) return s;
  }
  return null;
}

function sanitizeMermaidSource(src: string): string {
  // Quote unquoted bracket labels containing parentheses so local models don't trip Mermaid parser
  return (src || '').replace(/(\b[A-Za-z0-9_-]+)\[([^\]"\n]*\([^\]"\n]*\)[^\]"\n]*)\]/g, '$1["$2"]');
}

let mermaidInitDone = false;

function MermaidDiagram({ source, streaming, title, caption }: { source: string; streaming: boolean; title?: string; caption?: string }) {
  const reactId = useId().replace(/[^a-zA-Z0-9_-]/g, '');
  const [svg, setSvg] = useState<string>('');
  const [err, setErr] = useState<string>('');
  const [showSource, setShowSource] = useState(false);

  useEffect(() => {
    if (streaming || !source.trim()) return;
    let alive = true;
    void (async () => {
      try {
        const mod = await import('mermaid');
        const mermaid = mod.default || mod;
        if (!mermaidInitDone) {
          mermaid.initialize({
            startOnLoad: false,
            theme: 'dark',
            securityLevel: 'strict',
            fontFamily: '-apple-system, BlinkMacSystemFont, Inter, sans-serif',
          });
          mermaidInitDone = true;
        }
        const cleaned = sanitizeMermaidSource(source);
        const { svg: rendered } = await mermaid.render(`mmd_${reactId}_${Date.now()}`, cleaned);
        if (alive) {
          setSvg(rendered);
          setErr('');
        }
      } catch (e) {
        if (alive) {
          setSvg('');
          setErr(e instanceof Error ? e.message : 'Diagram syntax fallback');
        }
      }
    })();
    return () => { alive = false; };
  }, [source, streaming, reactId]);

  return (
    <figure className="reply-mermaid" style={{ minHeight: 140, margin: '10px 0', padding: 12, borderRadius: 10, border: '1px solid rgba(255,255,255,0.1)', background: 'rgba(10,14,22,0.72)' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 8, fontSize: 12, opacity: 0.78 }}>
        <strong>{title || (streaming ? 'Building diagram…' : 'Diagram')}</strong>
        {!streaming && svg ? (
          <button type="button" className="ghost" style={{ padding: '2px 8px', fontSize: 11 }} onClick={() => setShowSource(v => !v)}>
            {showSource ? 'Show diagram' : 'View source'}
          </button>
        ) : null}
      </div>
      {svg && !showSource && !streaming ? (
        <div
          className="reply-mermaid-svg"
          style={{ overflowX: 'auto', display: 'flex', justifyContent: 'center' }}
          dangerouslySetInnerHTML={{ __html: svg }}
        />
      ) : (
        <pre style={{ margin: 0 }}><code>{source}</code></pre>
      )}
      {err && !streaming ? <div style={{ fontSize: 11, opacity: 0.65, marginTop: 6 }}>Rendered as source ({err.slice(0, 90)})</div> : null}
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
    return (
      <figure style={{ margin: '8px 0' }}>
        <video src={safe} controls preload="metadata" style={{ maxWidth: '100%', borderRadius: 8 }} onError={() => setFailed(true)} />
        {alt ? <figcaption style={{ fontSize: 12, opacity: 0.72 }}>{alt}</figcaption> : null}
      </figure>
    );
  }
  if (/\.(mp3|wav|m4a|ogg|aac)(\?|$)/.test(low)) {
    return (
      <figure style={{ margin: '8px 0' }}>
        <audio src={safe} controls preload="metadata" onError={() => setFailed(true)} />
        {alt ? <figcaption style={{ fontSize: 12, opacity: 0.72 }}>{alt}</figcaption> : null}
      </figure>
    );
  }
  return (
    <figure style={{ margin: '8px 0' }}>
      <img src={safe} alt={alt} loading="lazy" style={{ maxWidth: '100%', maxHeight: 360, borderRadius: 8 }} onError={() => setFailed(true)} />
      {alt ? <figcaption style={{ fontSize: 12, opacity: 0.72 }}>{alt}</figcaption> : null}
    </figure>
  );
}

function InlineVisualCard({ visual }: { visual: ReplyVisual }) {
  if (visual.kind === 'mermaid' && visual.source) {
    return <MermaidDiagram source={visual.source} streaming={false} title={visual.title} caption={visual.caption} />;
  }
  if (visual.kind === 'artifact' && visual.url) {
    return <AuthorizedMediaPreview href={visual.url} alt={visual.title || visual.caption || visual.fallback_text || 'Artifact'} />;
  }
  if (visual.kind === 'chart' && Array.isArray(visual.series) && visual.series.length > 0) {
    const maxVal = Math.max(...visual.series.map(s => Math.abs(Number(s.value) || 0)), 1);
    return (
      <figure style={{ margin: '10px 0', padding: 12, borderRadius: 10, border: '1px solid rgba(255,255,255,0.1)', background: 'rgba(10,14,22,0.72)' }}>
        <strong style={{ fontSize: 12.5 }}>{visual.title || 'Measured comparison'}{visual.unit ? ` (${visual.unit})` : ''}</strong>
        <div style={{ display: 'grid', gap: 6, marginTop: 8 }}>
          {visual.series.map((row, idx) => {
            const pct = Math.max(3, Math.round((Math.abs(Number(row.value) || 0) / maxVal) * 100));
            return (
              <div key={`${row.label}_${idx}`} style={{ display: 'grid', gridTemplateColumns: '130px 1fr 64px', alignItems: 'center', gap: 8, fontSize: 12 }}>
                <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>{row.label}</span>
                <div style={{ height: 10, borderRadius: 5, background: 'rgba(255,255,255,0.08)', overflow: 'hidden' }}>
                  <div style={{ width: `${pct}%`, height: '100%', background: '#38bdf8', borderRadius: 5 }} />
                </div>
                <span style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{row.value}{visual.unit ? ` ${visual.unit}` : ''}</span>
              </div>
            );
          })}
        </div>
        {visual.caption ? <figcaption style={{ fontSize: 11.5, opacity: 0.72, marginTop: 6 }}>{visual.caption}</figcaption> : null}
      </figure>
    );
  }
  if (visual.fallback_text) {
    return <p style={{ fontSize: 12.5, opacity: 0.8 }}>{visual.fallback_text}</p>;
  }
  return null;
}

function BesideLink({ href, children }: { href: string; children: ReactNode }) {
  const open = useContext(BesideChat);
  return <><a href={href} target="_blank" rel="noopener noreferrer">{children}</a>
    {open && <button className="beside-link" title="Open beside chat" aria-label={'Open beside chat: '+href} onClick={()=>open(href)}>◧</button>}</>;
}

function webLink(href: string) {
  try {
    const url = new URL(href);
    if ((url.protocol === 'http:' || url.protocol === 'https:') && !url.username && !url.password) return url.href;
  } catch { /* An incomplete or non-web link stays plain text. */ }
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
        return href ? <BesideLink key={i} href={href}>{inlines(node.children)}</BesideLink>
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
    case 'mermaid': return <ErrorBoundary label="Diagram"><MermaidDiagram source={node.source} streaming={streaming} /></ErrorBoundary>;
    case 'code': case 'math': return <pre><code>{node.source}</code></pre>;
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

type StreamEntry = {
  key: string;
  stream: PatchmarkStream;
  lastText: string;
  lastStreaming: boolean;
  blocks: ReadonlyArray<PatchmarkBlock>;
};

const SettledMarkdownBlock = memo(function SettledMarkdownBlock({ kind }: { kind: BlockKind }) {
  return <Fragment>{block(kind, false)}</Fragment>;
});

// Keep the streaming parser without injecting untrusted model HTML; render Mermaid and authorized Library previews inline.
export function ReplyMarkdown({
  text,
  streaming,
  visuals,
  messageKey = 'default',
  resetEpoch = 0,
}: {
  text: string;
  streaming: boolean;
  visuals?: ReplyVisual[];
  messageKey?: string;
  resetEpoch?: number;
}) {
  const streamEntryRef = useRef<StreamEntry | null>(null);
  const scopeKey = `${messageKey}:${resetEpoch}`;
  const normalizedText = text || '';

  const parsedBlocks = useMemo(() => {
    let entry = streamEntryRef.current;
    if (!entry || entry.key !== scopeKey) {
      entry = {
        key: scopeKey,
        stream: createMarkdownStream({ heal: true, holdPendingMarkers: true }),
        lastText: '',
        lastStreaming: true,
        blocks: [],
      };
      streamEntryRef.current = entry;
    } else if (entry.lastText === normalizedText && entry.lastStreaming === streaming) {
      return entry.blocks;
    }
    const frame = entry.stream.update(normalizedText, { streaming });
    const snapshot = frame.blocks.slice();
    entry.lastText = normalizedText;
    entry.lastStreaming = streaming;
    entry.blocks = snapshot;
    return snapshot;
  }, [normalizedText, streaming, scopeKey]);

  const inlineMermaidSources = useMemo(
    () => new Set(parsedBlocks.filter(b => b.kind.type === 'mermaid').map(b => (b.kind as { source: string }).source.trim())),
    [parsedBlocks],
  );
  const extraVisuals = (visuals || []).filter(v => {
    if (v.kind === 'mermaid' && v.source && inlineMermaidSources.has(v.source.trim())) return false;
    if (v.kind === 'artifact' && v.url && normalizedText.includes(v.url)) return false;
    return true;
  });
  const reducedMotion = prefersReducedMotion();
  return (
    <div className="reply-markdown" data-streaming={streaming ? 'true' : 'false'} data-reduced-motion={reducedMotion ? 'true' : 'false'}>
      {parsedBlocks.map(item =>
        item.status === 'settled'
          ? <SettledMarkdownBlock key={item.id} kind={item.kind} />
          : <Fragment key={item.id}>{block(item.kind, streaming)}</Fragment>,
      )}
      {extraVisuals.map((v, i) => <ErrorBoundary key={`vis_${i}`} label="Visual"><InlineVisualCard visual={v} /></ErrorBoundary>)}
    </div>
  );
}
