/**
 * Zero-jitter Streaming Markdown renderer powered by Patchmark.
 * Persists PatchmarkStream in a useRef keyed by (messageKey, resetEpoch),
 * memoizes settled blocks by stable monotonic block.id, and renders pure React nodes
 * (never dangerouslySetInnerHTML) so text selection and <pre>/<table> scroll never reset.
 */

import { Fragment, createElement, memo, useMemo, useRef, type ReactNode } from "react";
import { parseSafeHref } from "./ErrorBoundary";
import {
  PatchmarkStream,
  type BlockKind,
  type InlineNode,
  type MarkdownBlock as PatchmarkBlock,
} from "./patchmark";

export interface StreamingMarkdownProps {
  text: string;
  streaming?: boolean;
  messageKey?: string;
  resetEpoch?: number;
  className?: string;
}

interface StreamEntry {
  key: string;
  stream: PatchmarkStream;
  lastText: string;
  lastStreaming: boolean;
  blocks: ReadonlyArray<PatchmarkBlock>;
}

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") return false;
  try {
    return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  } catch {
    return false;
  }
}

function renderInlines(nodes: ReadonlyArray<InlineNode>): ReactNode {
  return nodes.map((node, i) => {
    switch (node.type) {
      case "text":
        return <Fragment key={i}>{node.text}</Fragment>;
      case "strong":
        return <strong key={i}>{renderInlines(node.children)}</strong>;
      case "em":
        return <em key={i}>{renderInlines(node.children)}</em>;
      case "del":
        return <del key={i}>{renderInlines(node.children)}</del>;
      case "code":
        return <code key={i}>{node.text}</code>;
      case "math":
        return (
          <span
            key={i}
            className={`math-${node.display ? "display" : "inline"}`}
            data-math-delimiter={node.delimiter}
          >
            {node.source}
          </span>
        );
      case "link": {
        const safeHref = parseSafeHref(node.href, {
          allowedProtocols: ["http:", "https:", "mailto:", "tel:"],
        });
        if (!safeHref) {
          return <Fragment key={i}>{renderInlines(node.children)}</Fragment>;
        }
        return (
          <a key={i} href={safeHref} title={node.title || undefined} target="_blank" rel="noopener noreferrer">
            {renderInlines(node.children)}
          </a>
        );
      }
      case "image": {
        const safeSrc = parseSafeHref(node.src, {
          allowedProtocols: ["http:", "https:"],
          allowRelative: true,
        });
        if (!safeSrc) {
          return <Fragment key={i}>{node.alt}</Fragment>;
        }
        return (
          <img
            key={i}
            src={safeSrc}
            alt={node.alt}
            title={node.title || undefined}
            loading="lazy"
            style={{ maxWidth: "100%", minHeight: "48px", borderRadius: "var(--jg-radius-sm)" }}
          />
        );
      }
      case "html_inline":
        return <Fragment key={i}>{node.raw}</Fragment>;
      case "br":
        return <br key={i} />;
    }
  });
}

function renderBlockList(nodes: ReadonlyArray<BlockKind>, tight = false): ReactNode {
  return nodes.map((node, i) => (
    <Fragment key={i}>
      {tight && node.type === "paragraph" ? renderInlines(node.inlines) : renderBlockKind(node)}
    </Fragment>
  ));
}

function renderBlockKind(kind: BlockKind): ReactNode {
  switch (kind.type) {
    case "paragraph":
      return <p>{renderInlines(kind.inlines)}</p>;
    case "heading":
      return createElement(`h${kind.level}`, undefined, renderInlines(kind.inlines));
    case "code": {
      const langClass = kind.language
        ? kind.language.startsWith("language-")
          ? kind.language
          : `language-${kind.language}`
        : undefined;
      const defaultBody = kind.source
        ? kind.source.endsWith("\n") && !kind.complete
          ? kind.source
          : `${kind.source}\n`
        : "";
      const body = kind.htmlLiteral !== undefined ? kind.htmlLiteral : defaultBody;
      return (
        <pre data-complete={kind.complete ? "true" : "false"}>
          <code className={langClass}>{body}</code>
        </pre>
      );
    }
    case "mermaid": {
      const defaultBody = kind.source
        ? kind.source.endsWith("\n") && !kind.complete
          ? kind.source
          : `${kind.source}\n`
        : "";
      const body = kind.htmlLiteral !== undefined ? kind.htmlLiteral : defaultBody;
      return (
        <div
          className="jg-mermaid-container"
          data-complete={kind.complete ? "true" : "false"}
          style={{ minHeight: "140px" }}
        >
          <pre>
            <code className="language-mermaid">{body}</code>
          </pre>
        </div>
      );
    }
    case "math":
      return (
        <div className="math-block" data-math-delimiter={kind.delimiter} style={{ minHeight: "28px" }}>
          {kind.source}
        </div>
      );
    case "blockquote":
      return <blockquote>{renderBlockList(kind.blocks)}</blockquote>;
    case "list": {
      const items = kind.items.map((item, idx) => (
        <li key={idx}>
          {typeof item.checked === "boolean" ? (
            <input type="checkbox" checked={item.checked} disabled readOnly aria-label="Task item" />
          ) : null}
          {renderBlockList(item.blocks, kind.tight)}
        </li>
      ));
      return kind.ordered ? (
        <ol start={kind.start !== undefined && kind.start !== 1 ? kind.start : undefined}>{items}</ol>
      ) : (
        <ul>{items}</ul>
      );
    }
    case "table":
      return (
        <div className="jg-table-scroll" style={{ overflowX: "auto" }}>
          <table>
            <thead>
              <tr>
                {kind.headers.map((cell, c) => (
                  <th key={c} scope="col" style={kind.align[c] ? { textAlign: kind.align[c]! } : undefined}>
                    {renderInlines(cell)}
                  </th>
                ))}
              </tr>
            </thead>
            {kind.rows.length > 0 ? (
              <tbody>
                {kind.rows.map((row, r) => (
                  <tr key={r}>
                    {kind.headers.map((_, c) => (
                      <td key={c} style={kind.align[c] ? { textAlign: kind.align[c]! } : undefined}>
                        {renderInlines(row[c] ?? [])}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            ) : null}
          </table>
        </div>
      );
    case "html_block":
      return <pre className="jg-html-block">{kind.raw}</pre>;
    case "hr":
      return <hr />;
    case "group":
      return <Fragment>{renderBlockList(kind.blocks)}</Fragment>;
  }
}

export interface MarkdownBlockProps {
  block: PatchmarkBlock;
}

export const MarkdownBlockView = memo(function MarkdownBlockView({ block }: MarkdownBlockProps) {
  return <Fragment>{renderBlockKind(block.kind)}</Fragment>;
});

export const MarkdownBlock = MarkdownBlockView;

export function StreamingMarkdown({
  text,
  streaming = false,
  messageKey = "default",
  resetEpoch = 0,
  className,
}: StreamingMarkdownProps) {
  const streamEntryRef = useRef<StreamEntry | null>(null);
  const scopeKey = `${messageKey}:${resetEpoch}`;
  const normalizedText = text || "";

  const blocks = useMemo(() => {
    let entry = streamEntryRef.current;
    if (!entry || entry.key !== scopeKey) {
      entry = {
        key: scopeKey,
        stream: new PatchmarkStream({ heal: true, holdPendingMarkers: true }),
        lastText: "",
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

  const reducedMotion = prefersReducedMotion();

  return (
    <div
      className={className ? `jg-markdown ${className}` : "jg-markdown"}
      data-streaming={streaming ? "true" : "false"}
      data-reduced-motion={reducedMotion ? "true" : "false"}
    >
      {blocks.map((block) =>
        block.status === "settled" ? (
          <MarkdownBlock key={block.id} block={block} />
        ) : (
          <div key={block.id} className="jg-markdown-tail" data-block-status="streaming">
            {renderBlockKind(block.kind)}
          </div>
        ),
      )}
    </div>
  );
}
