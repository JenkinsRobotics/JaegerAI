import { Bot, CheckCircle2, Clock, Cpu, MessageSquare, Plus, ScrollText, Send, Square } from "lucide-react";
import { OfficeScene } from "./OfficeScene";
import { LABELS, type ActorMotion, type MotionRules } from "./behavior";
import type { FloorPlan, Handoff } from "./floor";
import type { RenderStyle } from "./illustration";
import { hasObservatoryOfficer, type OfficeTheme } from "./theme";
import type { MotionMode, SceneDesk } from "./useSceneDesks";
import { ROOM_NAMES, relTime, type RosterDesk } from "./officeTypes";

type Props = {
  selected: RosterDesk | null;
  sceneDesks: SceneDesk[];
  renderStyle: RenderStyle;
  theme: OfficeTheme;
  rules: MotionRules;
  motions: Map<string, ActorMotion>;
  floor: FloorPlan;
  handoff?: Handoff;
  motion: MotionMode;
  busy: boolean;
  stopping: boolean;
  answerText: string;
  setAnswerText: (v: string) => void;
  steerText: string;
  setSteerText: (v: string) => void;
  assignText: string;
  setAssignText: (v: string) => void;
  onAnswerBlocked: () => void;
  onSteerActive: (kind: "steer" | "abort") => void;
  onSubmitTask: (title: string, forBot: string) => void;
  onOpenChat: () => void;
  onOpenWork: () => void;
  onOpenLogs: () => void;
};

export function OfficeInspector(props: Props) {
  const {
    selected,
    sceneDesks,
    renderStyle,
    theme,
    rules,
    motions,
    floor,
    handoff,
    motion,
    busy,
    stopping,
    answerText,
    setAnswerText,
    steerText,
    setSteerText,
    assignText,
    setAssignText,
    onAnswerBlocked,
    onSteerActive,
    onSubmitTask,
    onOpenChat,
    onOpenWork,
    onOpenLogs,
  } = props;

  if (!selected) {
    return (
      <div className="lo-inspector-inner">
        <p className="lo-empty">Connecting to Live Office…</p>
      </div>
    );
  }

  const sceneDesk = sceneDesks.find((desk) => desk.id === selected.id);
  const actionLabel = LABELS[sceneDesk?.sceneAction ?? "offline"];

  return (
    <div className="lo-inspector-inner" data-agent={selected.id}>
      <h2 className="lo-inspector-title">Selected agent</h2>
      <div className="lo-detail-card">
        <div className="lo-inspector-hero">
          <OfficeScene
            style={renderStyle}
            theme={theme}
            rules={rules}
            motions={motions}
            floor={floor}
            handoff={handoff}
            desks={sceneDesks.filter((d) => d.id === selected.id)}
            mode={motion}
            compact
          />
          <div className="lo-lab-scrim" />
          <span className={`lo-pill overlay state-${selected.state}`}>
            <span className={`lo-dot state-${selected.state}`} aria-hidden="true" />
            {actionLabel}
          </span>
          <div className="lo-lab-caption">
            <h3>{selected.name}</h3>
            <p>{hasObservatoryOfficer(theme, selected.botId) ? "Observatory archivist" : ROOM_NAMES[selected.botId] || selected.role}</p>
          </div>
        </div>

        <div className="lo-detail-body">
          {ROOM_NAMES[selected.botId] && selected.role && <p className="lo-selected-role">{selected.role}</p>}
          <div className="lo-meta-chips">
            <span>
              <Cpu size={12} aria-hidden="true" /> {selected.model || "JEV Hybrid"}
            </span>
            {selected.steps > 0 && <span>{selected.steps} steps</span>}
            {selected.state === "working" && <span>active {relTime(selected.startedAt)}</span>}
          </div>

          <div className="lo-current-box">
            <span className="lo-eyebrow">Current Focus</span>
            <p>{selected.currentTask || "No active task"}</p>
          </div>

          {selected.laterNote && (
            <div className="lo-current-box">
              <span className="lo-eyebrow">
                <Clock size={11} aria-hidden="true" /> Scheduled Check-Back
              </span>
              <p>{selected.laterNote}</p>
            </div>
          )}

          {selected.state === "needs_you" && selected.boardItemId && (
            <form
              className="lo-action-form needs-you"
              onSubmit={(e) => {
                e.preventDefault();
                onAnswerBlocked();
              }}
            >
              <span className="lo-eyebrow">Question for You</span>
              <p className="lo-question-text">{selected.question || "Input needed to continue."}</p>
              <div className="lo-inline-row">
                <input
                  aria-label={`Answer ${selected.name}`}
                  placeholder="Type your answer to resume…"
                  value={answerText}
                  onChange={(e) => setAnswerText(e.target.value)}
                />
                <button type="submit" className="lo-btn primary" disabled={busy || stopping || !answerText.trim()}>
                  <Send size={13} aria-hidden="true" /> Answer
                </button>
              </div>
            </form>
          )}

          {selected.state === "working" && selected.agentId && (
            <form
              className="lo-action-form"
              onSubmit={(e) => {
                e.preventDefault();
                onSteerActive("steer");
              }}
            >
              <span className="lo-eyebrow">Live Mid-Run Steering</span>
              <div className="lo-inline-row">
                <input
                  aria-label={`Steer ${selected.name}`}
                  placeholder={`Steer ${selected.name} mid-run…`}
                  value={steerText}
                  onChange={(e) => setSteerText(e.target.value)}
                />
                <button type="submit" className="lo-btn" disabled={busy || stopping || !steerText.trim()}>
                  <Send size={13} aria-hidden="true" /> Steer
                </button>
                <button
                  type="button"
                  className="lo-btn danger"
                  aria-label={`Stop ${selected.name}`}
                  disabled={stopping}
                  onClick={() => onSteerActive("abort")}
                >
                  <Square size={12} aria-hidden="true" />
                </button>
              </div>
            </form>
          )}

          {selected.botId !== "chief" && selected.state !== "working" && selected.state !== "needs_you" && (
            <form
              className="lo-action-form"
              onSubmit={(e) => {
                e.preventDefault();
                onSubmitTask(assignText, selected.botId);
              }}
            >
              <span className="lo-eyebrow">Assign Directly to {selected.name}</span>
              <div className="lo-inline-row">
                <input
                  aria-label={`Assign task to ${selected.name}`}
                  placeholder={`Give ${selected.name} a task…`}
                  value={assignText}
                  onChange={(e) => setAssignText(e.target.value)}
                />
                <button type="submit" className="lo-btn primary" disabled={busy || stopping || !assignText.trim()}>
                  <Plus size={13} aria-hidden="true" /> Run
                </button>
              </div>
            </form>
          )}

          <div className="lo-footer-actions">
            {selected.botId === "chief" ? (
              <button type="button" className="lo-btn primary" onClick={onOpenChat}>
                <MessageSquare size={13} aria-hidden="true" /> Open Chat
              </button>
            ) : (
              <button type="button" className="lo-btn" onClick={onOpenWork}>
                <Bot size={13} aria-hidden="true" /> Full Queue
              </button>
            )}
            <button type="button" className="lo-btn" onClick={onOpenLogs}>
              <ScrollText size={13} aria-hidden="true" /> Agent Logs
            </button>
          </div>
        </div>
      </div>

      {selected.upNext.length > 0 && (
        <div className="lo-sub-list">
          <span className="lo-eyebrow">Up Next ({selected.upNext.length})</span>
          <ul>
            {selected.upNext.map((it) => (
              <li key={it.itemId}>
                <span className="lo-dot state-up_next" aria-hidden="true" />
                <span>{it.title}</span>
              </li>
            ))}
          </ul>
        </div>
      )}

      {selected.recentOutputs.length > 0 && (
        <div className="lo-sub-list">
          <span className="lo-eyebrow">Recent results</span>
          <ul>
            {selected.recentOutputs.map((out, i) => (
              <li key={i} className="lo-recent-item">
                <div className="lo-recent-top">
                  {out.verification === "verified" && <CheckCircle2 size={12} aria-hidden="true" />}
                  <strong>{out.title}</strong>
                  <time>{relTime(out.at)}</time>
                </div>
                <p>
                  {out.verification === "verified"
                    ? "Files verified"
                    : out.status === "failed"
                      ? "Failed"
                      : out.status === "cancelled"
                        ? "Cancelled"
                        : "Not independently verified"}
                </p>
                {Boolean(out.verifiedFiles?.length) && <p>{out.verifiedFiles?.join(", ")}</p>}
                {out.summary && <p>{out.summary}</p>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}
