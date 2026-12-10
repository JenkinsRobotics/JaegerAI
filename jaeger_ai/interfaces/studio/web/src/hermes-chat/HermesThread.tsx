import { useEffect, useMemo, useState } from "react";
import { Check, ChevronDown, Copy, Mic, RotateCcw, ShieldAlert } from "lucide-react";
import type { ApprovalDecision, PendingPromptEntry } from "@jaeger/ui-protocol";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { useStickToBottom } from "../useStickToBottom";
import type { HermesMessage, HermesSessionSlice, HermesToolStep } from "./hermesChatStore";

interface HermesThreadProps {
  slice: HermesSessionSlice;
  hideRoutines: boolean;
  approvals: PendingPromptEntry[];
  onToggleHideRoutines: () => void;
  onReusePrompt: (text: string) => void;
  onRespondApproval: (entry: PendingPromptEntry, decision: ApprovalDecision) => void;
}

function formatTime(ts: number): string {
  try {
    return new Date(ts).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  } catch {
    return "";
  }
}

function formatDuration(ms?: number): string {
  if (typeof ms !== "number" || !Number.isFinite(ms)) return "";
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

function previewLine(text: string, maxLen = 84): string {
  const first = (text || "").replace(/\s+/g, " ").trim();
  if (!first) return "Background routine update";
  return first.length > maxLen ? `${first.slice(0, maxLen - 1)}…` : first;
}

function ToolGroupDisclosure({
  tools,
  live = false,
}: {
  tools: HermesToolStep[];
  live?: boolean;
}) {
  if (!tools.length) return null;
  const running = tools.find((t) => t.status === "running");
  const failedCount = tools.filter((t) => t.status === "failed").length;
  const label = running
    ? `Running ${running.name} (${tools.length} ${tools.length === 1 ? "tool" : "tools"})`
    : failedCount > 0
      ? `Explored ${tools.length} ${tools.length === 1 ? "tool" : "tools"} · ${failedCount} failed`
      : `Explored ${tools.length} ${tools.length === 1 ? "tool" : "tools"}`;

  return (
    <details className="hc-disclosure" open={live && Boolean(running)}>
      <summary>
        <span>{label}</span>
        <ChevronDown size={13} />
      </summary>
      <div className="hc-disclosure-body">
        <div className="hc-tool-list">
          {tools.map((tool) => (
            <div key={tool.callId} className="hc-tool-item">
              <div className="hc-tool-head">
                <span>
                  {tool.name}
                  {tool.summary ? ` · ${tool.summary}` : ""}
                </span>
                <span className="hc-tool-state" data-status={tool.status}>
                  {tool.status}
                  {tool.durationMs ? ` · ${formatDuration(tool.durationMs)}` : ""}
                </span>
              </div>
              {(tool.error || tool.output) && (
                <div className="hc-tool-preview">
                  {(tool.error || tool.output || "").slice(0, 600)}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>
    </details>
  );
}

function CopyButton({ text }: { text: string }) {
  const [copied, setCopied] = useState(false);
  const handleCopy = () => {
    void navigator.clipboard?.writeText(text).then(() => {
      setCopied(true);
      setTimeout(() => setCopied(false), 1400);
    });
  };
  return (
    <button type="button" onClick={handleCopy} title="Copy message" aria-label="Copy message">
      {copied ? <Check size={12} /> : <Copy size={12} />} {copied ? "Copied" : "Copy"}
    </button>
  );
}

function renderMedia(msg: HermesMessage) {
  if (!msg.media?.length) return null;
  return (
    <div style={{ display: "flex", flexWrap: "wrap", gap: 8, marginTop: 4 }}>
      {msg.media.map((m, idx) => {
        const url = m.url;
        if (!url) return null;
        if (m.kind === "video") {
          return (
            <video
              key={`${msg.id}_m_${idx}`}
              src={url}
              controls
              preload="metadata"
              style={{ maxWidth: "100%", maxHeight: 320, borderRadius: 8 }}
            />
          );
        }
        if (m.kind === "audio") {
          return <audio key={`${msg.id}_m_${idx}`} src={url} controls preload="metadata" />;
        }
        return (
          <img
            key={`${msg.id}_m_${idx}`}
            src={url}
            alt={m.caption || "Attachment"}
            loading="lazy"
            style={{ maxWidth: "100%", maxHeight: 320, borderRadius: 8, border: "1px solid var(--hc-border)" }}
          />
        );
      })}
    </div>
  );
}

export function HermesThread({
  slice,
  hideRoutines,
  approvals,
  onToggleHideRoutines,
  onReusePrompt,
  onRespondApproval,
}: HermesThreadProps) {
  const stick = useStickToBottom({ thresholdPx: 28, initialPinned: true });
  const [elapsedSec, setElapsedSec] = useState(0);

  useEffect(() => {
    if (!slice.busy || !slice.turnStartedAt) {
      setElapsedSec(0);
      return;
    }
    const update = () => setElapsedSec(Math.max(0, Math.floor((Date.now() - (slice.turnStartedAt ?? Date.now())) / 1000)));
    update();
    const timer = setInterval(update, 1000);
    return () => clearInterval(timer);
  }, [slice.busy, slice.turnStartedAt]);

  useEffect(() => {
    stick.notifyContentAppended();
  }, [slice.messages.length, slice.streamingText.length, slice.streamingTools.length, slice.busy, stick]);

  const { visibleMessages, hiddenRoutineCount } = useMemo(() => {
    let hidden = 0;
    const list: HermesMessage[] = [];
    for (const msg of slice.messages) {
      const isRoutine = msg.source === "routine" || Boolean(msg.routineId);
      if (isRoutine && hideRoutines) {
        hidden += 1;
        continue;
      }
      list.push(msg);
    }
    return { visibleMessages: list, hiddenRoutineCount: hidden };
  }, [slice.messages, hideRoutines]);

  const sessionApprovals = useMemo(
    () => approvals.filter((a) => !a.session_id || a.session_id === slice.sessionId),
    [approvals, slice.sessionId],
  );

  return (
    <div className="hc-thread-shell">
      <div className="hc-thread-scroll" ref={stick.scrollRef} role="log" aria-live="polite">
        <div className="hc-thread-col" ref={stick.contentRef}>
          {hiddenRoutineCount > 0 && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                padding: "6px 11px",
                borderRadius: 8,
                border: "1px dashed var(--hc-border)",
                fontSize: 12,
                color: "var(--hc-text-dim)",
              }}
            >
              <span>
                {hiddenRoutineCount} background routine {hiddenRoutineCount === 1 ? "report" : "reports"} hidden
              </span>
              <button
                type="button"
                className="hc-pill-toggle"
                onClick={onToggleHideRoutines}
              >
                Show routines
              </button>
            </div>
          )}

          {visibleMessages.map((msg) => {
            const isRoutine = msg.source === "routine" || Boolean(msg.routineId);

            if (isRoutine) {
              return (
                <details key={msg.id} className="hc-routine-card">
                  <summary>
                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                      <strong>Routine</strong> · {previewLine(msg.content)}
                    </span>
                    <span style={{ flexShrink: 0, display: "inline-flex", alignItems: "center", gap: 4 }}>
                      {formatTime(msg.createdAt)} <ChevronDown size={13} />
                    </span>
                  </summary>
                  <div className="hc-routine-card-body">
                    <ReplyMarkdown text={msg.content} streaming={false} messageKey={msg.id} />
                  </div>
                </details>
              );
            }

            if (msg.role === "user") {
              return (
                <article key={msg.id} className="hc-msg-user">
                  <div className="hc-msg-user-body">{msg.content}</div>
                  {renderMedia(msg)}
                  <div className="hc-msg-user-meta">
                    <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                      <span>{formatTime(msg.createdAt)}</span>
                      {msg.channel === "voice" && (
                        <span className="hc-badge">
                          <Mic size={10} /> Voice
                        </span>
                      )}
                    </span>
                    <span className="hc-msg-actions">
                      <button
                        type="button"
                        onClick={() => onReusePrompt(msg.content)}
                        title="Edit in composer"
                      >
                        <RotateCcw size={12} /> Reuse
                      </button>
                      <CopyButton text={msg.content} />
                    </span>
                  </div>
                </article>
              );
            }

            return (
              <article key={msg.id} className="hc-msg-assistant">
                {msg.reasoning && (
                  <details className="hc-disclosure">
                    <summary>
                      <span>Thought · {msg.reasoning.length} chars</span>
                      <ChevronDown size={13} />
                    </summary>
                    <div className="hc-disclosure-body">{msg.reasoning}</div>
                  </details>
                )}

                <ToolGroupDisclosure tools={msg.tools} />

                {msg.content && (
                  <div className="hc-msg-assistant-prose">
                    <ReplyMarkdown text={msg.content} streaming={false} messageKey={msg.id} />
                  </div>
                )}

                {renderMedia(msg)}

                {msg.error && (
                  <div className="hc-error-bar" style={{ margin: 0, width: "100%" }}>
                    {msg.error}
                  </div>
                )}

                <div className="hc-msg-actions">
                  <span>{formatTime(msg.createdAt)}</span>
                  {msg.verdict &&
                    !["complete", "completed", "ok", "success"].includes(msg.verdict.toLowerCase()) && (
                      <span className="hc-badge">{msg.verdict}</span>
                    )}
                  {msg.content && <CopyButton text={msg.content} />}
                </div>
              </article>
            );
          })}

          {slice.busy && (
            <article className="hc-msg-assistant" aria-busy="true">
              <div className="hc-streaming-status">
                <span className="hc-pulse" />
                <span>
                  {slice.streamingTools.some((t) => t.status === "running")
                    ? `Running ${slice.streamingTools.find((t) => t.status === "running")?.name}…`
                    : slice.streamingText
                      ? "Responding…"
                      : "Thinking…"}
                </span>
                {elapsedSec > 0 && <span style={{ opacity: 0.7 }}>{elapsedSec}s</span>}
              </div>

              {slice.streamingReasoning && (
                <details className="hc-disclosure">
                  <summary>
                    <span>Thinking… ({slice.streamingReasoning.length} chars)</span>
                    <ChevronDown size={13} />
                  </summary>
                  <div className="hc-disclosure-body">{slice.streamingReasoning}</div>
                </details>
              )}

              <ToolGroupDisclosure tools={slice.streamingTools} live />

              {slice.streamingText && (
                <div className="hc-msg-assistant-prose">
                  <ReplyMarkdown
                    text={slice.streamingText}
                    streaming={true}
                    messageKey={`stream_${slice.activeRequestId || slice.sessionId}`}
                  />
                </div>
              )}
            </article>
          )}
        </div>
      </div>

      {stick.showJumpButton && (
        <button
          type="button"
          className="hc-jump-btn"
          onClick={() => stick.scrollToBottom("smooth")}
        >
          ↓ Jump to latest
        </button>
      )}

      {sessionApprovals.map((entry) => {
        const title = entry.approval?.tool_name || entry.kind || "Action";
        const detail = entry.approval?.summary || entry.approval?.command || entry.clarify?.question || "";
        return (
          <div key={entry.prompt_id} className="hc-approval-bar" role="alertdialog" aria-label="Tool approval required">
            <div className="hc-approval-head">
              <span style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
                <ShieldAlert size={15} />
                Approval needed: {title}
              </span>
            </div>
            {detail && (
              <div style={{ fontSize: 12.5, color: "var(--hc-text-muted)" }}>{detail}</div>
            )}
            <div className="hc-approval-actions">
              <button type="button" className="allow" onClick={() => onRespondApproval(entry, "approve")}>
                Allow once
              </button>
              <button type="button" className="allow" onClick={() => onRespondApproval(entry, "allow_always")}>
                Always allow
              </button>
              <button type="button" className="deny" onClick={() => onRespondApproval(entry, "deny")}>
                Deny
              </button>
            </div>
          </div>
        );
      })}
    </div>
  );
}
