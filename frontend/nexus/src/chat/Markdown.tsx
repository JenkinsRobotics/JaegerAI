// Renders the parser's tree from markdown.ts with plain React elements. There is no HTML string anywhere in this
// module, so nothing from a reply can become markup. Code blocks get a language label and a Copy button.
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { Check, Copy } from 'lucide-react';
import { parseMarkdown, type MdBlock, type MdInline } from './markdown.ts';

export function Markdown({ text, className }: { text: string; className?: string }) {
  const blocks = useMemo(() => parseMarkdown(text), [text]);
  return <div className={className ?? 'nx-chat-markdown'}>{blocks.map((block, i) => <BlockView key={i} block={block} />)}</div>;
}

function BlockView({ block }: { block: MdBlock }) {
  switch (block.type) {
    case 'heading': {
      const Tag = (`h${Math.min(6, Math.max(1, block.level))}`) as 'h1';
      return <Tag><Inline nodes={block.children} /></Tag>;
    }
    case 'list': {
      const items = block.items.map((children, i) => <li key={i}><Inline nodes={children} /></li>);
      return block.ordered
        ? <ol className="nx-chat-list" start={block.start}>{items}</ol>
        : <ul className="nx-chat-list">{items}</ul>;
    }
    case 'code':
      return <CodeBlock lang={block.lang} code={block.code} />;
    case 'image':
      return <figure className="nx-chat-figure"><img src={block.src} alt={block.alt || 'image'} loading="lazy" referrerPolicy="no-referrer" /><figcaption>{block.alt}</figcaption></figure>;
    default:
      return <p><Inline nodes={block.children} /></p>;
  }
}

export function Inline({ nodes }: { nodes: MdInline[] }): ReactNode {
  return nodes.map((node, i) => {
    switch (node.type) {
      case 'text': return node.text;
      case 'code': return <code key={i} className="nx-chat-code-inline">{node.text}</code>;
      case 'strong': return <strong key={i}><Inline nodes={node.children} /></strong>;
      case 'em': return <em key={i}><Inline nodes={node.children} /></em>;
      case 'link':
        return (
          <a key={i} className="nx-chat-link" href={node.href} target="_blank" rel="noopener noreferrer nofollow">
            <Inline nodes={node.children} />
          </a>
        );
      case 'image': return <img key={i} className="nx-chat-image" src={node.src} alt={node.alt || 'image'} loading="lazy" referrerPolicy="no-referrer" />;
      case 'break': return <br key={i} />;
      default: return null;
    }
  });
}

/** Copy text to the clipboard with a fallback for pages without the Clipboard API (plain http). */
export async function copyText(text: string): Promise<boolean> {
  try {
    if (typeof navigator !== 'undefined' && navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall through to the old way
  }
  try {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.style.position = 'fixed';
    area.style.opacity = '0';
    document.body.appendChild(area);
    area.select();
    const ok = document.execCommand('copy');
    document.body.removeChild(area);
    return ok;
  } catch {
    return false;
  }
}

export function CodeBlock({ lang, code }: { lang: string; code: string }) {
  const [copied, setCopied] = useState<'idle' | 'ok' | 'failed'>('idle');
  useEffect(() => {
    if (copied === 'idle') return;
    const t = setTimeout(() => setCopied('idle'), 1500);
    return () => clearTimeout(t);
  }, [copied]);

  const onCopy = async () => setCopied(await copyText(code) ? 'ok' : 'failed');

  return (
    <div className="nx-chat-codeblock">
      <div className="nx-chat-codeblock-bar">
        <span className="nx-chat-codeblock-lang">{lang || 'text'}</span>
        <button type="button" className="nx-chat-codeblock-copy" onClick={onCopy} aria-label="Copy code">
          {copied === 'ok' ? <Check size={14} /> : <Copy size={14} />}
          <span>{copied === 'ok' ? 'Copied' : copied === 'failed' ? 'Press ⌘C' : 'Copy'}</span>
        </button>
      </div>
      <pre className="nx-chat-codeblock-pre"><code>{code}</code></pre>
    </div>
  );
}
