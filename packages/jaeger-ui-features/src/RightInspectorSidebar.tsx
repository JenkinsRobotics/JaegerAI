import { useState, type Dispatch, type SetStateAction } from "react";
import { AvatarStage, type VisemeFrame } from "@jaeger/ui-avatar";
import { ErrorBoundary } from "@jaeger/ui-kit";
import { workspaceNavigation, type WorkspaceView } from "./AppRouter";
import type { LibraryCharacter } from "./characters";
import { MindAutonomyPanel } from "./MindAutonomyPanel";
import type { AvatarRecord } from "./avatarUpload";
import type { CognitionSnapshot, GatewayRuntimeSnapshot, ResourceSnapshot, WorkflowRow } from "./SessionControllersTypes";

const EMOTION_OPTIONS = ["warm", "focused", "happy", "curious", "calm", "concerned", "surprised"];

function characterLabel(character: LibraryCharacter) {
  return character.character_id === "truth-gate" ? `${character.name} (Gate)` : character.name;
}

export interface RightInspectorSidebarProps {
  baseUrl: string;
  rightSidebarOpen: boolean;
  setRightSidebarOpen: Dispatch<SetStateAction<boolean>>;
  rightSidebarTab: "inspector" | "avatar" | "mind";
  setRightSidebarTab: Dispatch<SetStateAction<"inspector" | "avatar" | "mind">>;
  sending: boolean;
  runStatus: string;
  historyState: "loading" | "ready" | "reconnecting";
  workflows: WorkflowRow[];
  recentToolTasks: Array<{ id: string; toolName: string; status: string; durationMs?: number; recordId?: number }>;
  health: GatewayRuntimeSnapshot;
  activeModel: string;
  resources: ResourceSnapshot;
  cognition: CognitionSnapshot;
  liveCogMode: string;
  droidSleeping: boolean;
  setDest: (view: WorkspaceView) => void;
  jumpToLatest: () => void;
  jumpToTopic: (id: number) => void;
  onSendSideQuestion: (text: string) => Promise<boolean>;
  characters: LibraryCharacter[];
  characterId: string;
  activeCharacter?: LibraryCharacter;
  characterPortrait?: string;
  identityLoaded: boolean;
  characterPending: boolean;
  characterError: string;
  selectCharacter: (id: string) => Promise<void>;
  avatarRec: AvatarRecord;
  avatarMode: "2d_character" | "3d_vrm" | "rive";
  avatarModelUrl: string | null;
  avatarImageUrl: string | null;
  truthClip: string | null;
  liveEmotion: string;
  visemes: VisemeFrame[];
  triggerAvatarVisemeTest: () => Promise<void>;
  setAvatarEmotion: (emotion: string) => Promise<void>;
}

export function RightInspectorSidebar({
  baseUrl,
  rightSidebarOpen,
  setRightSidebarOpen,
  rightSidebarTab,
  setRightSidebarTab,
  sending,
  runStatus,
  historyState,
  workflows,
  recentToolTasks,
  health,
  activeModel,
  resources,
  cognition,
  liveCogMode,
  droidSleeping,
  setDest,
  jumpToLatest,
  jumpToTopic,
  onSendSideQuestion,
  characters,
  characterId,
  activeCharacter,
  characterPortrait,
  identityLoaded,
  characterPending,
  characterError,
  selectCharacter,
  avatarRec,
  avatarMode,
  avatarModelUrl,
  avatarImageUrl,
  truthClip,
  liveEmotion,
  visemes,
  triggerAvatarVisemeTest,
  setAvatarEmotion,
}: RightInspectorSidebarProps) {
  const [rightSearch, setRightSearch] = useState("");
  const [sideQuestionOpen, setSideQuestionOpen] = useState(false);
  const [sideQuestionDraft, setSideQuestionDraft] = useState("");

  const rightQuery = rightSearch.trim().toLowerCase();
  const matchingDestinations = rightQuery
    ? workspaceNavigation.filter((item) => item.label.toLowerCase().includes(rightQuery) || item.id.includes(rightQuery))
    : [];
  const filteredWorkflows = rightQuery
    ? workflows.filter((w) => w.name.toLowerCase().includes(rightQuery) || w.status.toLowerCase().includes(rightQuery))
    : workflows;
  const filteredToolTasks = rightQuery
    ? recentToolTasks.filter((t) => t.toolName.toLowerCase().includes(rightQuery) || t.status.toLowerCase().includes(rightQuery))
    : recentToolTasks;
  const backgroundTaskCount = (sending ? 1 : 0) + filteredWorkflows.length + filteredToolTasks.length;

  return (
    <aside
      id="jg-right-sidebar"
      className="jg-ushell__right"
      aria-label="Workspace inspector"
      hidden={!rightSidebarOpen}
    >
      <button
        type="button"
        className="jg-ushell__drawer-close"
        aria-label="Close right sidebar"
        onClick={() => {
          setRightSidebarOpen(false);
          document.querySelector<HTMLButtonElement>('[aria-controls="jg-right-sidebar"]')?.focus();
        }}
      >
        ×
      </button>
      <div className="jg-tabs-inline" role="tablist" aria-label="Right sidebar panels">
        {(["inspector", "avatar", "mind"] as const).map((tab) => (
          <button
            key={tab}
            type="button"
            role="tab"
            aria-selected={rightSidebarTab === tab}
            data-active={rightSidebarTab === tab}
            onClick={() => setRightSidebarTab(tab)}
          >
            {tab === "inspector" ? "Inspector" : tab === "avatar" ? "Avatar" : "Mind"}
          </button>
        ))}
      </div>

      {rightSidebarTab === "inspector" && (
        <div className="jg-right-inspector">
          <label className="jg-ushell__search">
            <svg width="14" height="14" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
              <circle cx="8" cy="8" r="5" />
              <path d="M12 12l3.5 3.5" strokeLinecap="round" />
            </svg>
            <input
              type="search"
              aria-label="Search tabs, tools, tasks and more"
              placeholder="Search tabs, tools, tasks and more"
              value={rightSearch}
              onChange={(event) => setRightSearch(event.target.value)}
            />
          </label>

          {matchingDestinations.length > 0 && (
            <div className="jg-right-section">
              <div className="jg-right-section-head">
                <span>Matching Tabs</span>
                <span className="jg-pill">{matchingDestinations.length}</span>
              </div>
              <div className="jg-right-list">
                {matchingDestinations.map((item) => (
                  <button
                    key={item.id}
                    type="button"
                    className="jg-ushell__row"
                    onClick={() => { setDest(item.id); setRightSearch(""); }}
                  >
                    <span>{item.label}</span>
                  </button>
                ))}
              </div>
            </div>
          )}

          <div className="jg-right-section">
            <button type="button" className="jg-right-action" aria-expanded={sideQuestionOpen} onClick={() => setSideQuestionOpen((o) => !o)}>
              <svg width="15" height="15" viewBox="0 0 18 18" fill="none" stroke="currentColor" strokeWidth="1.5" aria-hidden="true">
                <path d="M3 4.5A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5v6A1.5 1.5 0 0 1 13.5 12H7l-3 2.5V12H4.5A1.5 1.5 0 0 1 3 10.5v-6Z" />
              </svg>
              <span>Side Question</span>
            </button>
            {sideQuestionOpen && (
              <form
                className="jg-right-side-question"
                onSubmit={(event) => {
                  event.preventDefault();
                  const text = sideQuestionDraft.trim();
                  if (!text) return;
                  setDest("chat");
                  setSideQuestionDraft("");
                  setSideQuestionOpen(false);
                  void onSendSideQuestion(text);
                }}
              >
                <input
                  className="jg-input"
                  aria-label="Ask a side question"
                  placeholder="Ask Jaeger a quick side question…"
                  value={sideQuestionDraft}
                  onChange={(event) => setSideQuestionDraft(event.target.value)}
                />
                <button type="submit" className="jg-btn jg-btn-primary" disabled={!sideQuestionDraft.trim() || sending || historyState !== "ready"}>
                  Ask
                </button>
              </form>
            )}
          </div>

          <div className="jg-right-section">
            <div className="jg-right-section-head">
              <span>Background Tasks</span>
              <span className="jg-pill">{backgroundTaskCount}</span>
            </div>
            <div className="jg-right-list">
              {sending && (
                <button type="button" className="jg-right-task-row" onClick={() => { setDest("chat"); jumpToLatest(); }}>
                  <span className="jg-right-task-icon is-running" aria-hidden="true" />
                  <span className="jg-right-task-name">Active conversation turn ({runStatus})</span>
                </button>
              )}
              {filteredWorkflows.map((wf) => (
                <button key={wf.run_id} type="button" className="jg-right-task-row" onClick={() => setDest("tasks")}>
                  <span className="jg-right-task-icon" aria-hidden="true" />
                  <span className="jg-right-task-name">{wf.name}</span>
                  <span className="jg-pill">{wf.status}</span>
                </button>
              ))}
              {filteredToolTasks.map((task) => (
                <button
                  key={task.id}
                  type="button"
                  className="jg-right-task-row"
                  onClick={() => { setDest("chat"); if (task.recordId !== undefined) jumpToTopic(task.recordId); }}
                >
                  <span className={`jg-right-task-icon ${task.status === "running" ? "is-running" : ""}`} aria-hidden="true" />
                  <span className="jg-right-task-name">{task.toolName}</span>
                  <span className="jg-muted">{task.durationMs !== undefined ? `${task.durationMs}ms` : task.status}</span>
                </button>
              ))}
              {backgroundTaskCount === 0 && (
                <p className="jg-muted" style={{ margin: "4px 6px" }}>
                  {rightQuery ? "No matching background tasks." : "No recent background tasks yet."}
                </p>
              )}
            </div>
          </div>

          <div className="jg-card jg-right-summary">
            <div className="jg-right-summary-row">
              <span className="jg-muted">Model</span>
              <strong>{health.model || activeModel || "—"}</strong>
            </div>
            <div className="jg-right-summary-row">
              <span className="jg-muted">Memory</span>
              <strong>
                {resources.host_available_gb !== undefined && resources.host_total_gb !== undefined
                  ? `${resources.host_available_gb.toFixed(1)}/${resources.host_total_gb.toFixed(0)} GB free`
                  : "—"}
              </strong>
            </div>
            <div className="jg-right-summary-row">
              <span className="jg-muted">Mind Loop</span>
              <strong>{liveCogMode}</strong>
            </div>
            <div className="jg-right-summary-row">
              <span className="jg-muted">Droid</span>
              <button type="button" className="jg-btn-ghost" onClick={() => setDest("droid")}>
                {droidSleeping ? "Asleep (Parked)" : "Awake"}
              </button>
            </div>
          </div>
        </div>
      )}

      {rightSidebarTab === "avatar" && (
        <>
          <label>
            Character
            <select
              className="jg-input"
              value={characterId}
              disabled={!identityLoaded || characterPending}
              onChange={(event) => void selectCharacter(event.target.value)}
            >
              <option value="">Default identity</option>
              {characters.map((character) => (
                <option key={character.character_id} value={character.character_id}>{characterLabel(character)}</option>
              ))}
            </select>
          </label>
          {characterError && <div role="alert">{characterError}</div>}
          <ErrorBoundary label="Avatar stage">
            <AvatarStage
              name={activeCharacter?.name || avatarRec.avatar?.display_name || "Jaeger"}
              mode={avatarMode}
              modelUrl={avatarModelUrl}
              imageUrl={characterPortrait || avatarImageUrl}
              videoUrl={truthClip}
              emotion={liveEmotion}
              cognitiveMode={liveCogMode}
              focusText={cognition.focus || "Aware & standing by"}
              amplitude={avatarRec.live?.amplitude ?? 0}
              visemes={visemes}
            />
          </ErrorBoundary>
          <div className="jg-card" style={{ display: "flex", flexDirection: "column", gap: 8 }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong style={{ fontSize: 12.5 }}>Expression & Lip-Sync</strong>
              <button type="button" className="jg-btn-ghost" onClick={() => void triggerAvatarVisemeTest()}>
                Test Lip-Sync
              </button>
            </div>
            <div style={{ display: "flex", flexWrap: "wrap", gap: 5 }}>
              {EMOTION_OPTIONS.map((em) => (
                <button key={em} type="button" className="jg-btn-ghost" onClick={() => void setAvatarEmotion(em)}>
                  {em}
                </button>
              ))}
            </div>
          </div>
        </>
      )}

      {rightSidebarTab === "mind" && (
        <ErrorBoundary label="Mind autonomy">
          <MindAutonomyPanel
            baseUrl={baseUrl}
            liveCogMode={liveCogMode}
            focusText={cognition.focus || "Observing"}
            tickCount={cognition.tick_count ?? 0}
            idleLifeStatus={resources.idle_life_status || "ready"}
            preemptionCount={resources.preemption_count ?? 0}
            estopActive={Boolean(resources.estop_active)}
            onOpenTasks={() => setDest("tasks")}
            onOpenGoals={() => setDest("goals")}
          />
        </ErrorBoundary>
      )}
    </aside>
  );
}
