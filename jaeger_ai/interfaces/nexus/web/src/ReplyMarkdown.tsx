import { createElement, Fragment, useContext, useMemo, type ReactNode } from 'react';
import { createMarkdownStream } from '../../../../../packages/jaeger-ui-kit/src/patchmark/stream';
import type { BlockKind, InlineNode } from '../../../../../packages/jaeger-ui-kit/src/patchmark/types';

import { BesideChat } from './BrowserPane.tsx';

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
      case 'image': return <Fragment key={i}>{node.alt}</Fragment>;
      case 'html_inline': return <Fragment key={i}>{node.raw}</Fragment>;
      case 'br': return <br key={i} />;
    }
  });
}

function blocks(nodes: BlockKind[], tight = false) {
  return nodes.map((node, i) => <Fragment key={i}>{tight && node.type === 'paragraph' ? inlines(node.inlines) : block(node)}</Fragment>);
}

function block(node: BlockKind): ReactNode {
  switch (node.type) {
    case 'paragraph': return <p>{inlines(node.inlines)}</p>;
    case 'heading': return createElement(`h${node.level}`, undefined, inlines(node.inlines));
    case 'code': case 'mermaid': case 'math': return <pre><code>{node.source}</code></pre>;
    case 'group': return blocks(node.blocks);
    case 'blockquote': return <blockquote>{blocks(node.blocks)}</blockquote>;
    case 'html_block': return <pre>{node.raw}</pre>;
    case 'hr': return <hr />;
    case 'list': {
      const items = node.items.map((item, i) => <li key={i}>
        {typeof item.checked === 'boolean' ? <input aria-label="Task completed" type="checkbox" checked={item.checked} disabled /> : null}
        {blocks(item.blocks, node.tight)}
      </li>);
      return node.ordered ? <ol start={node.start}>{items}</ol> : <ul>{items}</ul>;
    }
    case 'table': return <div className="reply-table"><table>
      <thead><tr>{node.headers.map((cell, i) => <th key={i} scope="col" style={{ textAlign: node.align[i] ?? undefined }}>{inlines(cell)}</th>)}</tr></thead>
      <tbody>{node.rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j} style={{ textAlign: node.align[j] ?? undefined }}>{inlines(cell)}</td>)}</tr>)}</tbody>
    </table></div>;
  }
}

// Keep the old chat's streaming parser without injecting model output as HTML.
export function ReplyMarkdown({ text, streaming }: { text: string; streaming: boolean }) {
  const frame = useMemo(() => createMarkdownStream({ heal: streaming }).update(text, { streaming }), [text, streaming]);
  return <div className="reply-markdown">{frame.blocks.map(item => <Fragment key={item.id}>{block(item.kind)}</Fragment>)}</div>;
}
