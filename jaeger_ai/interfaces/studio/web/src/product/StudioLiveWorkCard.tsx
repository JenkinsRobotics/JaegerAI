import { useEffect, useMemo, useState } from "react";
import {
  object,
  turns,
  type ActivityEvent,
  type NoteStep,
  type ToolStep,
} from "../activity/model";
import type { State } from "../types";

function formatElapsed(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return `${m}:${String(s).padStart(2, "0")}`;
}

function formatDuration(seconds?: number): string {
  if (typeof seconds !== "number" || Number.isNaN(seconds) || seconds <= 0) return "";
  const ms = seconds * 1000;
  if (ms < 1000) return `${Math.round(ms)}ms`;
  return `${seconds.toFixed(1)}s`;
}

function shortPath(raw: unknown): string {
  const str = String(raw ?? "").trim();
  if (!str) return "";
  const parts = str.split("/").filter(Boolean);
  return parts.length > 2 ? `…/${parts.slice(-2).join("/")}` : str;
}

function parseArgs(raw: unknown): Record<string, unknown> {
  if (typeof raw === "string") {
    const trimmed = raw.trim();
    if (trimmed.startsWith("{")) {
      try {
        const parsed = JSON.parse(trimmed);
        return parsed && typeof parsed === "object" && !Array.isArray(parsed)
          ? (parsed as Record<string, unknown>)
          : {};
      } catch {
        return {};
      }
    }
    return {};
  }
  return object(raw);
}

/** Human-friendly Nexus tool label & target summary for live task streams. */
export function describeStudioTool(step: ToolStep): { label: string; target: string } {
  const args = parseArgs(step.args);
  const name = (step.name || "tool").toLowerCase();
  const pick = (...keys: string[]) => {
    for (const k of keys) {
      const v = args[k];
      if (typeof v === "string" && v.trim()) return v.trim();
    }
    return "";
  };
  if (name === "shell" || name === "run_command") {
    const cmd = pick("command", "cmd").replace(/\s+/g, " ");
    return { label: "Running command", target: cmd.length > 72 ? `${cmd.slice(0, 70)}…` : cmd };
  }
  if (name === "read_file" || name === "file_read") return { label: "Reading file", target: shortPath(pick("path", "file_path")) };
  if (name === "edit_file" || /patch|append/.test(name)) return { label: "Editing file", target: shortPath(pick("path", "file_path")) };
  if (name === "write_file" || name === "file_write") return { label: "Writing file", target: shortPath(pick("path", "file_path")) };
  if (name === "execute_code" || name === "run_python" || name === "run_in_venv") return { label: "Running Python check", target: "" };
  if (name === "memory_recall" || name === "memory_list") return { label: "Checking memory", target: pick("query", "topic", "key") };
  if (name === "memory_remember") return { label: "Saving to memory", target: pick("key", "topic") };
  if (name === "apple_reminders") return { label: "Checking Apple Reminders", target: pick("action", "list_name", "query", "title") };
  if (name === "apple_notes") return { label: "Checking Apple Notes", target: pick("action", "folder", "query", "title") };
  if (name === "apple_calendar") return { label: "Checking Calendar", target: pick("action", "calendar", "query", "title") };
  if (name === "list_mailboxes" || name === "batch_move_mail" || name.includes("mail")) {
    return { label: name === "batch_move_mail" ? "Organizing Mail" : "Checking Apple Mail", target: pick("account", "mailbox", "destination", "query") };
  }
  if (name === "web_search") return { label: "Searching web", target: pick("query", "q") };
  if (name === "web_fetch") return { label: "Reading webpage", target: pick("url") };
  if (name === "open_in_browser") return { label: "Opening browser", target: pick("url") };
  if (name === "glob" || name === "grep" || name === "search_workspace") {
    return { label: "Searching workspace", target: pick("pattern", "query", "path") };
  }
  if (name === "index_workspace") return { label: "Indexing files", target: shortPath(pick("path", "root")) };
  if (name === "tool_search" || name === "tool_describe") return { label: "Finding tool", target: pick("query", "name", "tool") };
  if (name === "session_search") return { label: "Searching past chats", target: pick("query") };
  if (name.includes("delegate") || name.includes("assignment") || name.includes("bot")) {
    return { label: "Coordinating agent", target: pick("bot_id", "agent", "title", "goal", "task") };
  }
  if (name.startsWith("droid_")) return { label: "Checking Droid", target: name.replace("droid_", "").replaceAll("_", " ") };
  const pretty = name.replaceAll("_", " ").replace(/^\w/, ch => ch.toUpperCase());
  const hint = pick("query", "path", "url", "action", "name", "title", "command");
  return { label: pretty, target: hint.length > 72 ? `${hint.slice(0, 70)}…` : hint };
}

function useElapsed(active: boolean, resetKey: string): number {
  const [sec, setSec] = useState(0);
  useEffect(() => {
    if (!active) {
      setSec(0);
      return;
    }
    const start = Date.now();
    setSec(0);
    const id = window.setInterval(() => setSec(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => window.clearInterval(id);
  }, [active, resetKey]);
  return sec;
}

function SpinnerIcon({ size = 14, className = "" }: { size?: number; className?: string }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" className={`spin ${className}`.trim()} aria-hidden="true">
      <path d="M21 12a9 9 0 1 1-6.219-8.56" />
    </svg>
  );
}

function CheckIcon() {
  return (
    <svg width={13} height={13} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="10" />
      <path d="m9 12 2 2 4-4" />
    </svg>
  );
}

function ErrorIcon() {
  return (
    <svg width={13} height={13} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <circle cx="12" cy="12" r="10" />
      <path d="m15 9-6 6" />
      <path d="m9 9 6 6" />
    </svg>
  );
}

/**
 * Nexus-style live task & tool stream card folded directly into Studio Chat.
 * Displays live spinner, active tool/phase headline, step progress pill, elapsed timer,
 * streaming tool steps (with targets & durations), and live reasoning snippet.
 */
export function StudioLiveWorkCard({
  state,
  events,
  requestId,
  hasAnswer,
  onDetails,
}: {
  state: State;
  events: ActivityEvent[];
  requestId?: string;
  hasAnswer?: boolean;
  onDetails?: () => void;
}) {
  const activeId = requestId || state.current_request || "";
  const elapsed = useElapsed(true, activeId);

  const { actionSteps, runningStep, latestStage, thoughtSnippet } = useMemo(() => {
    const scoped = activeId ? events.filter(e => e.request_id === activeId) : [];
    const turn = activeId ? turns(scoped)[0] : undefined;
    const steps = turn?.steps ?? [];
    const tools = steps.filter((s): s is ToolStep => s.kind === "tool");
    const running = [...tools].reverse().find(t => t.status === "running");

    // Merge consecutive thinking deltas into a clean live thought snippet.
    const notes = steps.filter((s): s is NoteStep => s.kind === "note");
    const modelStages = notes.filter(n => n.event === "model_step" && n.text.trim());
    const stage = modelStages.at(-1)?.text.trim() || "";

    const thinkingChunks = notes
      .filter(n => n.event === "thinking" && n.text)
      .map(n => n.text)
      .filter(chunk => chunk.trim() !== "Thinking…");
    const mergedThought = thinkingChunks.join("").replace(/\s+/g, " ").trim();
    const snippet = mergedThought.length > 150 ? `…${mergedThought.slice(-148)}` : mergedThought;

    return {
      actionSteps: tools,
      runningStep: running,
      latestStage: stage,
      thoughtSnippet: snippet,
    };
  }, [events, activeId]);

  const completedCount = actionSteps.filter(
    t => t.status === "completed" || t.status === "reused",
  ).length;

  let headline = "Thinking…";
  if (runningStep) {
    const desc = describeStudioTool(runningStep);
    headline = desc.target ? `${desc.label} · ${desc.target}` : `${desc.label}…`;
  } else if (hasAnswer) {
    headline = state.phase === "speaking" ? "Speaking…" : "Drafting reply…";
  } else if (latestStage) {
    headline = latestStage;
  } else if (actionSteps.length > 0) {
    headline = "Synthesizing answer…";
  } else if (state.phase === "listening") {
    headline = "Listening…";
  } else if (state.phase === "speaking") {
    headline = "Speaking…";
  }

  const recentSteps = actionSteps.slice(-5);
  const hiddenCount = Math.max(0, actionSteps.length - recentSteps.length);

  return (
    <div className="live-work-card" role="status" aria-live="polite" aria-label="Live task stream">
      <div className="live-work-head">
        <span className="live-work-lead">
          <SpinnerIcon size={14} className="live-work-spin" />
          <strong className="live-work-title">{headline}</strong>
        </span>
        <span className="live-work-meta">
          {actionSteps.length > 0 ? (
            <span className="live-work-pill">
              {completedCount}/{actionSteps.length} {actionSteps.length === 1 ? "step" : "steps"}
            </span>
          ) : null}
          <span className="live-work-timer">{formatElapsed(elapsed)}</span>
          {onDetails && actionSteps.length > 0 ? (
            <button type="button" className="live-work-details-btn" onClick={onDetails} title="Open full Activity inspector">
              Details
            </button>
          ) : null}
        </span>
      </div>
      {recentSteps.length > 0 ? (
        <ul className="live-work-steps">
          {hiddenCount > 0 ? (
            <li className="live-work-more">
              +{hiddenCount} earlier {hiddenCount === 1 ? "step" : "steps"}
            </li>
          ) : null}
          {recentSteps.map((step, idx) => {
            const desc = describeStudioTool(step);
            const dur = formatDuration(step.elapsed);
            const phase =
              step.status === "completed" || step.status === "reused"
                ? "completed"
                : step.status === "failed" || step.status === "interrupted"
                  ? "failed"
                  : "running";
            return (
              <li key={step.id || idx} data-phase={phase}>
                <span className="live-step-icon">
                  {phase === "completed" ? (
                    <CheckIcon />
                  ) : phase === "failed" ? (
                    <ErrorIcon />
                  ) : (
                    <SpinnerIcon size={13} />
                  )}
                </span>
                <span className="live-step-label">{desc.label}</span>
                {desc.target ? <code className="live-step-target">{desc.target}</code> : null}
                {dur ? <small className="live-step-dur">{dur}</small> : null}
              </li>
            );
          })}
        </ul>
      ) : null}
      {thoughtSnippet && !hasAnswer ? (
        <div className="live-work-thought">{thoughtSnippet}</div>
      ) : null}
    </div>
  );
}
