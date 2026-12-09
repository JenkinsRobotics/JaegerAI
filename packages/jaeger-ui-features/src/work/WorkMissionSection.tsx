import type { Dispatch, ReactNode, SetStateAction } from "react";
import { Bot, Check, CircleDot, ListChecks, Rocket, Send, Square, Target } from "lucide-react";
import {
  DossierPanel,
  Status,
  WorkflowRow,
  humanWorkerTitle,
  relTime,
  shortAgentTag,
  type AutonomyBoardState,
  type BoardCard,
  type Goal,
  type GoalDossier,
  type Source,
  type SubagentInboxItem,
  type SubagentRecord,
  type Task,
  type Workflow,
  type WorkPlan,
} from "./workTypes";

export interface WorkMissionSectionProps {
  plans: WorkPlan[];
  planBusy: string;
  planNotice: string;
  readySources: ReadonlySet<string>;
  failures: string[];
  moveWorkPlan: (id: string, move: "run" | "dismiss" | "pause" | "resume") => Promise<void>;
  chatLink: (source?: Source) => ReactNode;
  boardState: AutonomyBoardState | null;
  boardTitle: string;
  setBoardTitle: Dispatch<SetStateAction<string>>;
  boardBot: string;
  setBoardBot: Dispatch<SetStateAction<string>>;
  dispatchBusy: boolean;
  addBoardTask: () => Promise<void>;
  answerDrafts: Record<string, string>;
  setAnswerDrafts: Dispatch<SetStateAction<Record<string, string>>>;
  pendingBoardMoves: ReadonlySet<string>;
  moveBoardTask: (itemId: string, move: string, text?: string) => Promise<void>;
  actionsPending: ReadonlySet<string>;
  cancelCheckBack: (checkId: string) => Promise<void>;
  newBotName: string;
  setNewBotName: Dispatch<SetStateAction<string>>;
  newBotSpec: string;
  setNewBotSpec: Dispatch<SetStateAction<string>>;
  addSpecialistBot: () => Promise<void>;
  runningWorkers: number;
  liveAgents: SubagentRecord[];
  dispatchTask: string;
  setDispatchTask: Dispatch<SetStateAction<string>>;
  dispatchRole: string;
  setDispatchRole: Dispatch<SetStateAction<string>>;
  dispatchWorker: (payload: { task?: string; goal_id?: string; card_id?: string; role?: string; priority?: number }, label?: string) => Promise<void>;
  steerDrafts: Record<string, string>;
  setSteerDrafts: Dispatch<SetStateAction<Record<string, string>>>;
  steerWorker: (agentId: string, kind: "steer" | "abort") => Promise<void>;
  workerInbox: SubagentInboxItem[];
  goals: Goal[];
  goalFilter: "active" | "paused" | "completed" | "all";
  setGoalFilter: Dispatch<SetStateAction<"active" | "paused" | "completed" | "all">>;
  title: string;
  setTitle: Dispatch<SetStateAction<string>>;
  domain: string;
  setDomain: Dispatch<SetStateAction<string>>;
  priority: number;
  setPriority: Dispatch<SetStateAction<number>>;
  saving: boolean;
  saveError: string;
  addGoal: () => Promise<void>;
  setGoalStatus: (goal: Goal, status: "active" | "paused" | "completed") => Promise<void>;
  dossiers: Record<string, GoalDossier>;
  workflows: Workflow[];
  activeCards: BoardCard[];
  moveCard: (card: BoardCard, column: "todo" | "in_progress" | "done") => Promise<void>;
  tasks: Task[];
  standalone: Workflow[];
}

export function WorkMissionSection(p: WorkMissionSectionProps) {
  const {
    plans, planBusy, planNotice, readySources, failures, moveWorkPlan, chatLink, boardState, boardTitle, setBoardTitle,
    boardBot, setBoardBot, dispatchBusy, addBoardTask, answerDrafts, setAnswerDrafts, pendingBoardMoves, moveBoardTask,
    actionsPending, cancelCheckBack, newBotName, setNewBotName, newBotSpec, setNewBotSpec, addSpecialistBot,
    runningWorkers, liveAgents, dispatchTask, setDispatchTask, dispatchRole, setDispatchRole, dispatchWorker,
    steerDrafts, setSteerDrafts, steerWorker, workerInbox, goals, goalFilter, setGoalFilter, title, setTitle,
    domain, setDomain, priority, setPriority, saving, saveError, addGoal, setGoalStatus, dossiers, workflows,
    activeCards, moveCard, tasks, standalone,
  } = p;

  const activeGoalCount = goals.filter((g) => g.status === "active").length;
  const pausedGoalCount = goals.filter((g) => g.status === "paused").length;
  const completedGoalCount = goals.filter((g) => g.status === "completed").length;
  const visibleGoals = goalFilter === "all" ? goals : goals.filter((g) => g.status === goalFilter);
  const allItems = boardState?.items || [];
  const needsYou = allItems.filter((it) => it.state === "needs_person");
  const openItems = allItems.filter((it) => it.state === "working" || it.state === "ready" || it.state === "waiting");
  const settledItems = allItems.filter((it) => it.state === "done" || it.state === "failed" || it.state === "cancelled");

  return (
    <>
      <section className="work-card work-fleet work-plans" aria-labelledby="work-plan-title">
        <div className="work-section-head">
          <h2 id="work-plan-title"><ListChecks size={17} aria-hidden="true" /> Work plans</h2>
          <span className="work-pill">{plans.filter((pl) => pl.state === "suggested").length} suggested</span>
        </div>
        {planNotice && <p className="work-notice" role="status">{planNotice}</p>}
        <p className="work-plan-help">Review the steps, outputs and checks before approving a plan. Suggested work cannot start on its own.</p>
        {!readySources.has("Work plans") && <p>Loading work plans…</p>}
        {failures.includes("Work plans") && <p>Work plans could not be refreshed.</p>}
        {readySources.has("Work plans") && !failures.includes("Work plans") && !plans.some((pl) => pl.state !== "dismissed") && <p>No work plans to review yet.</p>}
        {plans.filter((pl) => pl.state !== "dismissed").map((plan) => (
          <details key={plan.id} className="work-card work-plan-detail">
            <summary className="work-card-sum"><span className="work-card-title">{plan.title}</span><Status value={plan.state} /></summary>
            <p>{plan.reason}</p>
            {plan.source.excerpt && (
              <p className="work-plan-help">
                {plan.source.kind === "requested" ? "Requested in chat" : "Inferred from chat"} · message {plan.source.message_id}
                <br />{plan.source.excerpt} {chatLink(plan.source)}
              </p>
            )}
            <ol className="work-plan-steps">
              {plan.items.map((item, index) => (
                <li key={item.key}>
                  <div><strong>{item.title}</strong>{plan.item_states[plan.item_ids[index]] ? <> <Status value={plan.item_states[plan.item_ids[index]]} /></> : null}</div>
                  <div>{item.brief}</div>
                  {!!item.needs?.length && <small>After {item.needs.map((k) => plan.items.find((i) => i.key === k)?.title || k).join(", ")}</small>}
                  <div>Output {item.completion.artifacts.map((path) => <code key={path}>{path}</code>)}</div>
                  {item.completion.checks?.length ? <ul>{item.completion.checks.map((c, i) => <li key={i}>Verify <code>{c.path}{c.pointer}</code> equals <code>{JSON.stringify(c.equals)}</code></li>)}</ul> : <small>Gateway checks the file, not the accuracy of its contents.</small>}
                </li>
              ))}
            </ol>
            <div className="work-actions" aria-busy={planBusy === plan.id}>
              {plan.state === "suggested" && <>
                <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, "run")}>Approve &amp; queue</button>
                <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, "dismiss")}>Dismiss suggestion</button>
              </>}
              {(plan.state === "active" || (plan.state === "blocked" && Object.values(plan.item_states || {}).some((s) => !["done", "failed", "cancelled"].includes(s)))) && (
                <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, "pause")}>Pause new steps</button>
              )}
              {plan.state === "paused" && <button disabled={!!planBusy} onClick={() => void moveWorkPlan(plan.id, "resume")}>Resume plan</button>}
            </div>
          </details>
        ))}
      </section>

      <section className="work-card work-fleet" aria-labelledby="work-board-title">
        <div className="work-section-head">
          <h2 id="work-board-title"><ListChecks size={17} aria-hidden="true" /> Specialist Team &amp; Live Task Queue</h2>
          <span className="work-pill">Event-driven · auto-continue · check-back</span>
        </div>
        {(boardState?.workers?.length ?? 0) > 0 && (
          <div className="work-roster-strip">
            {boardState!.workers.map((bot) => (
              <div key={bot.bot_id} className={`work-bot-chip${bot.busy ? " busy" : ""}`} title={bot.specialty}>
                <span className={`work-dot${bot.busy ? " live" : ""}`} aria-hidden="true" />
                <strong>{bot.name}</strong>
                <span className="work-bot-spec">{bot.busy ? "Working" : bot.specialty.split(",")[0]}</span>
              </div>
            ))}
          </div>
        )}
        <form className="work-dispatch-bar" onSubmit={(e) => { e.preventDefault(); void addBoardTask(); }}>
          <input aria-label="Add task to live queue" placeholder="Add a concrete task — dispatches immediately to a free specialist (no 5m wait)…" value={boardTitle} onChange={(e) => setBoardTitle(e.target.value)} maxLength={300} />
          <select aria-label="Assign specialist" value={boardBot} onChange={(e) => setBoardBot(e.target.value)}>
            <option value="">Auto specialist</option>
            {(boardState?.workers || []).map((bot) => <option key={bot.bot_id} value={bot.bot_id}>{bot.name}</option>)}
          </select>
          <button type="submit" className="ghost" disabled={dispatchBusy || !boardTitle.trim()}><Rocket size={13} aria-hidden="true" /> Queue &amp; Run</button>
        </form>
        {needsYou.map((it) => (
          <article key={it.item_id} className="work-queue-row needs-you">
            <div className="work-queue-top"><span className="work-status" data-status="needs_person">Needs you</span><strong>{it.title}</strong>{it.holder ? <span className="work-pill">{it.holder}</span> : null}</div>
            {it.question && <p className="work-queue-note">{it.question}</p>}
            <form className="work-steer-bar" onSubmit={(e) => { e.preventDefault(); if ((answerDrafts[it.item_id] || "").trim()) void moveBoardTask(it.item_id, "answer", answerDrafts[it.item_id]); }}>
              <input aria-label={`Answer ${it.title}`} placeholder="Reply to unblock and resume this worker immediately…" value={answerDrafts[it.item_id] || ""} onChange={(e) => setAnswerDrafts((prev) => ({ ...prev, [it.item_id]: e.target.value }))} />
              <button type="submit" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id) || !(answerDrafts[it.item_id] || "").trim()}><Send size={11} aria-hidden="true" /> Answer &amp; Resume</button>
              <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} onClick={() => void moveBoardTask(it.item_id, "cancel")}>Cancel</button>
            </form>
          </article>
        ))}
        {openItems.length > 0 && (
          <div className="work-queue-list">
            {openItems.map((it) => (
              <div key={it.item_id} className={`work-queue-row${it.state === "working" && !it.later_at ? " live" : ""}`}>
                <div className="work-queue-top">
                  <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span>
                  <strong>{it.title}</strong>
                  {it.for_bot && !it.holder ? <span className="work-pill">{it.for_bot}</span> : null}
                  {(it.needs?.length ?? 0) > 0 && it.state === "waiting" ? <span className="work-pill">waiting on {it.needs!.length}</span> : null}
                  <div className="work-actions" style={{ marginInlineStart: "auto" }}>
                    <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} onClick={() => void moveBoardTask(it.item_id, "done", "Marked done by owner")}>Done</button>
                    <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} onClick={() => void moveBoardTask(it.item_id, "cancel")}>Stop</button>
                  </div>
                </div>
                {it.later_note && <p className="work-queue-note">Check-back note: {it.later_note}</p>}
              </div>
            ))}
          </div>
        )}
        {!boardState && !failures.includes("Specialist queue") && <p className="work-empty">Loading the specialist queue…</p>}
        {boardState && !failures.includes("Specialist queue") && openItems.length === 0 && needsYou.length === 0 && (
          <p className="work-empty" style={{ margin: "4px 0 6px" }}>Queue is clear. Add a task above or tell Jaeger in chat to split a project across specialists.</p>
        )}
        {settledItems.length > 0 && (
          <details className="work-subblock" style={{ marginTop: 8 }}>
            <summary>Settled tasks ({settledItems.length})</summary>
            <div className="work-queue-list" style={{ marginTop: 6 }}>
              {settledItems.slice(0, 12).map((it) => (
                <div key={it.item_id} className="work-queue-row">
                  <div className="work-queue-top">
                    <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span><strong>{it.title}</strong>
                    <button type="button" className="work-mini-btn" disabled={pendingBoardMoves.has(it.item_id)} style={{ marginInlineStart: "auto" }} onClick={() => void moveBoardTask(it.item_id, "reopen")}>Reopen</button>
                  </div>
                  {it.result && <p className="work-queue-note">{it.result.slice(0, 260)}</p>}
                </div>
              ))}
            </div>
          </details>
        )}
        {(boardState?.check_backs?.length ?? 0) > 0 && (
          <div className="work-subblock" style={{ marginTop: 8 }}>
            <div className="work-recent-label">Scheduled Check-Backs ({boardState!.check_backs.length})</div>
            {boardState!.check_backs.map((cb) => (
              <div key={cb.check_id} className="work-queue-row"><div className="work-queue-top"><span className="work-pill">{cb.when_text}</span><span>{cb.note}</span><button type="button" className="work-mini-btn" disabled={actionsPending.has(`check-back:${cb.check_id}`)} style={{ marginInlineStart: "auto" }} onClick={() => void cancelCheckBack(cb.check_id)}>Cancel</button></div></div>
            ))}
          </div>
        )}
        {(boardState?.agent_messages?.length ?? 0) > 0 && (
          <details className="work-subblock" style={{ marginTop: 8 }}>
            <summary>Internal Agent-to-Agent Session ({boardState!.agent_messages!.length}) · kept out of Main Chat</summary>
            <ul className="work-activity-list" style={{ marginTop: 6 }}>
              {boardState!.agent_messages!.slice().reverse().slice(0, 15).map((m, i) => (
                <li key={m.id ?? i}><span className="work-pill">{m.metadata?.sender || m.metadata?.kind || "agent"}</span><span className="work-act-text">{m.content.slice(0, 260)}</span><span className="work-act-time">{relTime(m.created_at)}</span></li>
              ))}
            </ul>
          </details>
        )}
        <details className="work-subblock" style={{ marginTop: 8 }}>
          <summary>+ Add custom specialist to roster</summary>
          <form className="work-dispatch-bar" style={{ marginTop: 8 }} onSubmit={(e) => { e.preventDefault(); void addSpecialistBot(); }}>
            <input aria-label="Specialist name" placeholder="Name (e.g. Video Engineer)" value={newBotName} onChange={(e) => setNewBotName(e.target.value)} maxLength={60} disabled={actionsPending.has("new-specialist")} />
            <input aria-label="Specialist specialty" placeholder="Specialty (e.g. Wan 2.1, LTX-2.5 & ComfyUI renders)" value={newBotSpec} onChange={(e) => setNewBotSpec(e.target.value)} maxLength={200} disabled={actionsPending.has("new-specialist")} />
            <button type="submit" className="ghost" disabled={actionsPending.has("new-specialist") || !newBotName.trim() || !newBotSpec.trim()}>{actionsPending.has("new-specialist") ? "Adding Specialist…" : "Add Specialist"}</button>
          </form>
        </details>
      </section>

      <section className="work-card work-fleet" aria-labelledby="work-fleet-title">
        <div className="work-section-head">
          <h2 id="work-fleet-title"><Bot size={17} aria-hidden="true" /> Live Subagent Workers ({runningWorkers} running · {liveAgents.length} recent)</h2>
          <span className="work-pill">Continuous fleet · live steering</span>
        </div>
        <form className="work-dispatch-bar" onSubmit={(e) => { e.preventDefault(); if (dispatchTask.trim()) void dispatchWorker({ task: dispatchTask.trim(), role: dispatchRole, priority: 1 }, dispatchTask.trim().slice(0, 50)); }}>
          <input aria-label="Dispatch worker mission" placeholder="Spin up a background worker now (e.g. Run LTX-2.5 calibration on Mac Studio & report FPS)…" value={dispatchTask} onChange={(e) => setDispatchTask(e.target.value)} maxLength={4000} />
          <select aria-label="Worker role" value={dispatchRole} onChange={(e) => setDispatchRole(e.target.value)}>
            <option value="autonomous_worker">Auto Worker</option>
            {(boardState?.workers || []).map((bot) => <option key={bot.bot_id} value={bot.bot_id}>{bot.name}</option>)}
          </select>
          <button type="submit" className="ghost" disabled={dispatchBusy || !dispatchTask.trim()}><Rocket size={13} aria-hidden="true" /> {dispatchBusy ? "Launching…" : "Dispatch Worker"}</button>
        </form>
        {liveAgents.length === 0 ? !failures.includes("Live workers") && <p className="work-empty" style={{ margin: "8px 0 2px" }}>No workers spawned yet since Gateway boot. Click <strong>Run Worker</strong> on any Goal or Board card below, or dispatch one above.</p> : (
          <>
            {liveAgents.filter((a) => a.status === "running").length > 0 && (
              <div className="work-fleet-grid">
                {liveAgents.filter((a) => a.status === "running").map((agent) => (
                  <article key={agent.agent_id} className="work-worker running">
                    <header><span className="work-dot live" aria-hidden="true" /><strong className="work-worker-title">{humanWorkerTitle(agent)}</strong><Status value="running" /></header>
                    <div className="work-meta"><span>{agent.role.replaceAll("_", " ")} · <code>{shortAgentTag(agent.agent_id)}</code> · started {relTime(agent.started_at)}</span></div>
                    <form className="work-steer-bar" onSubmit={(e) => { e.preventDefault(); void steerWorker(agent.agent_id, "steer"); }}>
                      <input aria-label={`Steer ${agent.agent_id}`} placeholder="Send live mid-run instruction to this worker…" value={steerDrafts[agent.agent_id] || ""} onChange={(e) => setSteerDrafts((prev) => ({ ...prev, [agent.agent_id]: e.target.value }))} />
                      <button type="submit" className="work-mini-btn" disabled={actionsPending.has(`worker:${agent.agent_id}:steer`) || actionsPending.has(`worker:${agent.agent_id}:abort`) || !(steerDrafts[agent.agent_id] || "").trim()}><Send size={11} aria-hidden="true" /> Steer</button>
                      <button type="button" className="work-mini-btn" disabled={actionsPending.has(`worker:${agent.agent_id}:abort`)} onClick={() => void steerWorker(agent.agent_id, "abort")}><Square size={11} aria-hidden="true" /> Stop</button>
                    </form>
                  </article>
                ))}
              </div>
            )}
            {liveAgents.filter((a) => a.status !== "running").length > 0 && (
              <div className="work-recent-runs">
                <div className="work-recent-label">Recent Worker Runs ({liveAgents.filter((a) => a.status !== "running").length})</div>
                {liveAgents.filter((a) => a.status !== "running").slice(0, 6).map((agent) => (
                  <details key={agent.agent_id} className="work-run-row">
                    <summary><span className={`work-dot${agent.status === "completed" ? " live" : ""}`} aria-hidden="true" /><span className="work-run-title">{humanWorkerTitle(agent)}</span><span className="work-pill">{agent.role.replaceAll("_", " ")}</span>{agent.steps ? <span className="work-act-time">{agent.steps} steps</span> : null}<span className="work-act-time">{relTime(agent.finished_at || agent.started_at)}</span><Status value={agent.status} /></summary>
                    <div className="work-run-detail">{agent.summary && <p>{agent.summary}</p>}{agent.error && <p className="work-flag">{agent.error}</p>}{!agent.summary && !agent.error && <p className="work-empty">No detailed output recorded.</p>}</div>
                  </details>
                ))}
              </div>
            )}
          </>
        )}
        {workerInbox.length > 0 && (
          <details className="work-subblock">
            <summary>Worker messages &amp; inbox ({workerInbox.length})</summary>
            <ul className="work-activity-list">{workerInbox.slice().reverse().slice(0, 10).map((item) => <li key={item.id}><span className="work-pill">{item.sender}</span><span className="work-act-text">{String(item.payload?.message || item.payload?.result?.content || item.payload?.result?.verdict || "").slice(0, 220)}</span><span className="work-act-time">{relTime(item.created_at)}</span></li>)}</ul>
          </details>
        )}
      </section>

      <div className="work-grid">
        <section aria-labelledby="work-goals">
          <div className="work-section-head">
            <h2 id="work-goals"><Target size={18} aria-hidden="true" /> Persistent Goals</h2>
            <div className="work-tabs" role="tablist" aria-label="Filter goals">
              {([["active", `Active (${activeGoalCount})`], ["paused", `Paused (${pausedGoalCount})`], ["completed", `Done (${completedGoalCount})`], ["all", `All (${goals.length})`]] as const).map(([k, lbl]) => (
                <button key={k} type="button" role="tab" aria-selected={goalFilter === k} className={`work-tab${goalFilter === k ? " on" : ""}`} onClick={() => setGoalFilter(k)}>{lbl}</button>
              ))}
            </div>
          </div>
          <form className="work-add" onSubmit={(e) => { e.preventDefault(); void addGoal(); }}>
            <input value={title} onChange={(e) => setTitle(e.target.value)} maxLength={400} placeholder="Add a persistent autonomous goal…" aria-label="Goal outcome" />
            <select value={domain} onChange={(e) => setDomain(e.target.value)} aria-label="Goal domain"><option value="general">General</option><option value="engineering">Engineering</option><option value="personal">Personal</option><option value="youtube">YouTube</option><option value="business">Business</option><option value="minecraft">Minecraft</option></select>
            <select value={String(priority)} onChange={(e) => setPriority(Number(e.target.value))} aria-label="Goal priority"><option value="1">P1 High</option><option value="2">P2 Normal</option><option value="3">P3 Low</option></select>
            <button className="ghost" type="submit" disabled={!title.trim() || saving}>{saving ? "Saving…" : "Add goal"}</button>
          </form>
          {saveError && <p role="alert">{saveError}</p>}
          {readySources.has("Goals") && !visibleGoals.length && !failures.includes("Goals") && <p className="work-empty">No {goalFilter === "all" ? "" : `${goalFilter} `}goals yet. Add one above or use <code>/goal</code> in chat.</p>}
          {visibleGoals.map((goal) => (
            <article className="work-card" key={goal.goal_id}>
              <header><span className="work-prio" data-prio={goal.priority}>P{goal.priority}</span><h3>{goal.title}</h3><Status value={goal.status} /></header>
              <div className="work-meta">
                <span>{goal.domain}{goal.checkpoint?.source === "auto_promoted" ? " · Old suggestion, not auto-queued" : ""}{goal.checkpoint?.last_auto_at ? ` · stepped ${relTime(goal.checkpoint.last_auto_at)}` : ""}</span>
                <div className="work-actions">
                  {goal.status !== "completed" && <button type="button" className="work-mini-btn work-run-btn" disabled={dispatchBusy || actionsPending.has(`goal:${goal.goal_id}`)} onClick={() => void dispatchWorker({ goal_id: goal.goal_id, priority: goal.priority }, goal.title.slice(0, 50))}><Rocket size={11} aria-hidden="true" /> Run Worker</button>}
                  {chatLink(goal.checkpoint)}
                  {goal.status === "active" ? <button type="button" className="work-mini-btn" disabled={actionsPending.has(`goal:${goal.goal_id}`)} onClick={() => void setGoalStatus(goal, "paused")}>Pause</button>
                    : <button type="button" className="work-mini-btn" disabled={actionsPending.has(`goal:${goal.goal_id}`)} onClick={() => void setGoalStatus(goal, "active")}>Resume</button>}
                  {goal.status !== "completed" && <button type="button" className="work-mini-btn" disabled={actionsPending.has(`goal:${goal.goal_id}`)} onClick={() => void setGoalStatus(goal, "completed")}><Check size={12} aria-hidden="true" /> Done</button>}
                </div>
              </div>
              {goal.checkpoint?.needs_owner_decision && <p className="work-flag">Needs your decision or a concrete write step in Chat.</p>}
              {goal.notes && <p>{goal.notes}</p>}
              <DossierPanel dossier={dossiers[goal.goal_id]} />
              {workflows.filter((item) => item.context?.goal_id === goal.goal_id).map((item) => <WorkflowRow key={item.run_id} item={item} />)}
            </article>
          ))}
        </section>
        <section aria-labelledby="work-tasks">
          <h2 id="work-tasks"><ListChecks size={18} aria-hidden="true" /> Work Board ({activeCards.length} open)</h2>
          {activeCards.map((card) => (
            <details key={card.card_id} className="work-card">
              <summary className="work-card-sum">{card.priority ? <span className="work-prio" data-prio={card.priority}>P{card.priority}</span> : null}<span className="work-card-title">{card.title}</span><Status value={card.column} /></summary>
              {card.notes && <p style={{ whiteSpace: "pre-wrap" }}>{card.notes}</p>}
              <DossierPanel dossier={dossiers[`card:${card.card_id}`]} />
              <div className="work-actions" style={{ marginTop: 8 }}>
                <button type="button" className="work-mini-btn work-run-btn" disabled={dispatchBusy} onClick={() => void dispatchWorker({ card_id: card.card_id, priority: card.priority || 1 }, card.title.slice(0, 50))}><Rocket size={11} aria-hidden="true" /> Run Worker</button>
                {card.column !== "in_progress" && <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, "in_progress")}>In progress</button>}
                <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, "done")}><Check size={12} aria-hidden="true" /> Done</button>
              </div>
            </details>
          ))}
          {["Task board", "Chat tasks", "Workflows"].every((s) => readySources.has(s) && !failures.includes(s)) && !activeCards.length && !tasks.length && !standalone.length && <p className="work-empty">No open tasks or workflows yet.</p>}
          {tasks.slice(0, 8).map((task) => <article className="work-card work-task" key={task.request_id}><header><CircleDot size={14} aria-hidden="true" /><h3>{task.title}</h3><Status value={task.status === "completed" && task.verdict && task.verdict !== "complete" ? task.verdict : task.status} /></header>{chatLink(task)}</article>)}
          {standalone.map((item) => <div className="work-card" key={item.run_id}><WorkflowRow item={item} /></div>)}
        </section>
      </div>
    </>
  );
}
