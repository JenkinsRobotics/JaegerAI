import type { BoardView } from './useWork.tsx';
import { WorkReview } from '../WorkReview.tsx';
import { Activity, Bot, Check, CircleDot, ListChecks, Pause, Rocket, Send, ShieldCheck, Square, Target } from 'lucide-react';
import { type Goal, type Task, Status, relTime, shortAgentTag, humanWorkerTitle, BackgroundJob, WorkflowRow, DossierPanel } from './boardRecords.tsx';
export function Specialists({view}: {view: BoardView}) {
  const {
    section, tasks, title, boardState, boardTitle, setBoardTitle,
    boardBot, setBoardBot, answerDrafts, setAnswerDrafts, newBotName, setNewBotName,
    newBotSpec, setNewBotSpec, dispatchBusy, project, addBoardTask, moveBoardTask,
    addSpecialistBot, cancelCheckBack,
  } = view;
  return <>
      <section className="work-card work-fleet" aria-labelledby="work-board-title">
        <div className="work-section-head">
          <h2 id="work-board-title"><ListChecks size={17} aria-hidden="true" /> Specialist Team &amp; Live Task Queue</h2>

        </div>

        {(boardState?.workers?.length ?? 0) > 0 && (
          <div className="work-roster-strip">
            {boardState!.workers.map(bot => (
              <div key={bot.bot_id} className={`work-bot-chip${bot.busy ? ' busy' : ''}`} title={bot.specialty}>
                <span className={`work-dot${bot.busy ? ' live' : ''}`} aria-hidden="true" />
                <strong>{bot.name}</strong>
                <span className="work-bot-spec">{bot.busy ? 'Working' : bot.specialty.split(',')[0]}</span>
              </div>
            ))}
          </div>
        )}

        <form
          className="work-dispatch-bar"
          onSubmit={e => {
            e.preventDefault();
            void addBoardTask();
          }}
        >
          <input
            aria-label="Add task to live queue"
            placeholder="Add a concrete task — dispatches immediately to a free specialist (no 5m wait)…"
            value={boardTitle}
            onChange={e => setBoardTitle(e.target.value)}
            maxLength={300}
          />
          <select aria-label="Assign specialist" value={boardBot} onChange={e => setBoardBot(e.target.value)}>
            <option value="">Auto specialist</option>
            {(boardState?.workers || []).map(bot => (
              <option key={bot.bot_id} value={bot.bot_id}>{bot.name}</option>
            ))}
          </select>
          <button type="submit" className="ghost" disabled={dispatchBusy || !boardTitle.trim()}>
            <Rocket size={13} aria-hidden="true" /> Queue &amp; Run
          </button>
        </form>

        {(() => {
          const allItems = boardState?.items || [];
          const needsYou = allItems.filter(it => it.state === 'needs_person');
          const openItems = allItems.filter(it => it.state === 'working' || it.state === 'ready' || it.state === 'waiting');
          const settledItems = allItems.filter(it => it.state === 'done' || it.state === 'failed' || it.state === 'cancelled');
          return (
            <>
              {needsYou.map(it => (
                <article key={it.item_id} className="work-queue-row needs-you">
                  <div className="work-queue-top">
                    <span className="work-status" data-status="needs_person">Needs you</span>
                    <strong>{it.title}</strong>
                    {it.holder ? <span className="work-pill">{it.holder}</span> : null}
                  </div>
                  {it.question && <p className="work-queue-note">{it.question}</p>}
                  <form
                    className="work-steer-bar"
                    onSubmit={e => {
                      e.preventDefault();
                      if ((answerDrafts[it.item_id] || '').trim()) void moveBoardTask(it.item_id, 'answer', answerDrafts[it.item_id]);
                    }}
                  >
                    <input
                      aria-label={`Answer ${it.title}`}
                      placeholder="Reply to unblock and resume this worker immediately…"
                      value={answerDrafts[it.item_id] || ''}
                      onChange={e => setAnswerDrafts(prev => ({ ...prev, [it.item_id]: e.target.value }))}
                    />
                    <button type="submit" className="work-mini-btn" disabled={!(answerDrafts[it.item_id] || '').trim()}>
                      <Send size={11} aria-hidden="true" /> Answer &amp; Resume
                    </button>
                    <button type="button" className="work-mini-btn" onClick={() => void moveBoardTask(it.item_id, 'cancel')}>Cancel</button>
                  </form>
                </article>
              ))}

              {openItems.length > 0 && (
                <div className="work-queue-list">
                  {openItems.map(it => (
                    <div key={it.item_id} className={`work-queue-row${it.state === 'working' && !it.later_at ? ' live' : ''}`}>
                      <div className="work-queue-top">
                        <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span>
                        <strong>{it.title}</strong>
                        {it.holder || it.for_bot ? <span className="work-pill">{it.holder || it.for_bot}</span> : null}
                        {(it.needs?.length ?? 0) > 0 && it.state === 'waiting' ? <span className="work-pill">waiting on {it.needs!.length}</span> : null}
                        <div className="work-actions" style={{ marginInlineStart: 'auto' }}>
                          <button type="button" className="work-mini-btn" onClick={() => void moveBoardTask(it.item_id, 'done', 'Marked done by owner')}>Done</button>
                          <button type="button" className="work-mini-btn" onClick={() => void moveBoardTask(it.item_id, 'cancel')}>Stop</button>
                        </div>
                      </div>
                      {it.needs?.map(id => {
                        const dep = allItems.find(row => row.item_id === id);
                        return <p key={id} className="work-queue-note" style={{overflowWrap:'anywhere'}}>
                          Depends on: {dep ? `${dep.title} · ${dep.holder || dep.for_bot || 'Unassigned'} · ${dep.human_status || dep.state}` : id}
                        </p>;
                      })}
                      {it.later_note && <p className="work-queue-note">Check-back note: {it.later_note}</p>}
                    </div>
                  ))}
                </div>
              )}

              {boardState && openItems.length === 0 && needsYou.length === 0 && (
                <p className="work-empty" style={{ margin: '4px 0 6px' }}>
                  Specialist queue is clear. Add a task above or tell Jaeger in chat to split a project across specialists.
                </p>
              )}

              {settledItems.length > 0 && (
                <details className="work-subblock" style={{ marginTop: 8 }}>
                  <summary>Settled tasks ({settledItems.length})</summary>
                  <div className="work-queue-list" style={{ marginTop: 6 }}>
                    {settledItems.slice(0, 12).map(it => (
                      <div key={it.item_id} className="work-queue-row">
                        <div className="work-queue-top">
                          <span className="work-status" data-status={it.state}>{it.human_status || it.state}</span>
                          <strong>{it.title}</strong>
                          <button type="button" className="work-mini-btn" style={{ marginInlineStart: 'auto' }} onClick={() => void moveBoardTask(it.item_id, 'reopen')}>Reopen</button>
                        </div>
                        {it.result && <p className="work-queue-note">{it.result.slice(0, 260)}</p>}
                      </div>
                    ))}
                  </div>
                </details>
              )}
            </>
          );
        })()}

        {(boardState?.check_backs?.length ?? 0) > 0 && (
          <div className="work-subblock" style={{ marginTop: 8 }}>
            <div className="work-recent-label">Scheduled Check-Backs ({boardState!.check_backs.length})</div>
            {boardState!.check_backs.map(cb => (
              <div key={cb.check_id} className="work-queue-row">
                <div className="work-queue-top">
                  <span className="work-pill">{cb.when_text}</span>
                  <span>{cb.note}</span>
                  <button type="button" className="work-mini-btn" style={{ marginInlineStart: 'auto' }} onClick={() => void cancelCheckBack(cb.check_id)}>Cancel</button>
                </div>
              </div>
            ))}
          </div>
        )}

        {(boardState?.agent_messages?.length ?? 0) > 0 && (
          <details className="work-subblock" style={{ marginTop: 8 }}>
            <summary>Internal Agent-to-Agent Session ({boardState!.agent_messages!.length}) · kept out of Main Chat</summary>
            <ul className="work-activity-list" style={{ marginTop: 6 }}>
              {boardState!.agent_messages!.slice().reverse().slice(0, 15).map((m, i) => (
                <li key={m.id ?? i}>
                  <span className="work-pill">{m.metadata?.sender || m.metadata?.kind || 'agent'}</span>
                  <span className="work-act-text">{m.content.slice(0, 260)}</span>
                  <span className="work-act-time">{relTime(m.created_at)}</span>
                </li>
              ))}
            </ul>
          </details>
        )}

        <details className="work-subblock" style={{ marginTop: 8 }}>
          <summary>+ Add custom specialist to roster</summary>
          <form
            className="work-dispatch-bar"
            style={{ marginTop: 8 }}
            onSubmit={e => { e.preventDefault(); void addSpecialistBot(); }}
          >
            <input aria-label="Specialist name" placeholder="Name (e.g. Video Engineer)" value={newBotName} onChange={e => setNewBotName(e.target.value)} maxLength={60} />
            <input aria-label="Specialist specialty" placeholder="Specialty (e.g. Wan 2.1, LTX-2.5 & ComfyUI renders)" value={newBotSpec} onChange={e => setNewBotSpec(e.target.value)} maxLength={200} />
            <button type="submit" className="ghost" disabled={!newBotName.trim() || !newBotSpec.trim()}>Add Specialist</button>
          </form>
        </details>
      </section>
  </>;
}

export function Workers({view}: {view: BoardView}) {
  const {
    section, title, priority, subagents, boardState, dispatchTask,
    setDispatchTask, dispatchRole, setDispatchRole, dispatchBusy, steerDrafts, setSteerDrafts,
    instruction, dispatchWorker, steerWorker, liveAgents, runningWorkers, workerInbox,
  } = view;
  return <>
      <section className="work-card work-fleet" aria-labelledby="work-fleet-title">
        <div className="work-section-head">
          <h2 id="work-fleet-title"><Bot size={17} aria-hidden="true" /> Live Subagent Workers {subagents ? '(' + runningWorkers + ' running · ' + liveAgents.length + ' recent)' : '· Status unknown'}</h2>

        </div>

        <form
          className="work-dispatch-bar"
          onSubmit={e => {
            e.preventDefault();
            if (dispatchTask.trim()) void dispatchWorker({ task: dispatchTask.trim(), role: dispatchRole, priority: 1 }, dispatchTask.trim().slice(0, 50));
          }}
        >
          <input
            aria-label="Dispatch worker mission"
            placeholder="Spin up a background worker now (e.g. Run LTX-2.5 calibration on Mac Studio & report FPS)…"
            value={dispatchTask}
            onChange={e => setDispatchTask(e.target.value)}
            maxLength={4000}
          />
          <select aria-label="Worker role" value={dispatchRole} onChange={e => setDispatchRole(e.target.value)}>
            <option value="autonomous_worker">Auto Worker</option>
            {(boardState?.workers || []).map(bot => (
              <option key={bot.bot_id} value={bot.bot_id}>{bot.name}</option>
            ))}
          </select>
          <button type="submit" className="ghost" disabled={dispatchBusy || !dispatchTask.trim()}>
            <Rocket size={13} aria-hidden="true" /> {dispatchBusy ? 'Launching…' : 'Dispatch Worker'}
          </button>
        </form>

        {subagents && liveAgents.length === 0 ? (
          <p className="work-empty" style={{ margin: '8px 0 2px' }}>
            No workers spawned yet since Gateway boot. Click <strong>Run Worker</strong> on any Goal or Board card below, or dispatch one above.
          </p>
        ) : (
          <>
            {liveAgents.filter(a => a.status === 'running').length > 0 && (
              <div className="work-fleet-grid">
                {liveAgents.filter(a => a.status === 'running').map(agent => (
                  <article key={agent.agent_id} className="work-worker running">
                    <header>
                      <span className="work-dot live" aria-hidden="true" />
                      <strong className="work-worker-title">{humanWorkerTitle(agent)}</strong>
                      <Status value="running" />
                    </header>
                    <div className="work-meta">
                      <span>
                        {agent.role.replaceAll('_', ' ')} · <code>{shortAgentTag(agent.agent_id)}</code> · started {relTime(agent.started_at)}
                      </span>
                    </div>
                    <form
                      className="work-steer-bar"
                      onSubmit={e => { e.preventDefault(); void steerWorker(agent.agent_id, 'steer'); }}
                    >
                      <input
                        aria-label={`Steer ${agent.agent_id}`}
                        placeholder="Send live mid-run instruction to this worker…"
                        value={steerDrafts[agent.agent_id] || ''}
                        onChange={e => setSteerDrafts(prev => ({ ...prev, [agent.agent_id]: e.target.value }))}
                      />
                      <button type="submit" className="work-mini-btn" disabled={!(steerDrafts[agent.agent_id] || '').trim()}>
                        <Send size={11} aria-hidden="true" /> Steer
                      </button>
                      <button type="button" className="work-mini-btn" onClick={() => void steerWorker(agent.agent_id, 'abort')}>
                        <Square size={11} aria-hidden="true" /> Stop
                      </button>
                    </form>
                  </article>
                ))}
              </div>
            )}

            {liveAgents.filter(a => a.status !== 'running').length > 0 && (
              <div className="work-recent-runs">
                <div className="work-recent-label">Recent Worker Runs ({liveAgents.filter(a => a.status !== 'running').length})</div>
                {liveAgents.filter(a => a.status !== 'running').slice(0, 6).map(agent => (
                  <details key={agent.agent_id} className="work-run-row">
                    <summary>
                      <span className={`work-dot${agent.status === 'completed' ? ' live' : ''}`} aria-hidden="true" />
                      <span className="work-run-title">{humanWorkerTitle(agent)}</span>
                      <span className="work-pill">{agent.role.replaceAll('_', ' ')}</span>
                      {agent.steps ? <span className="work-act-time">{agent.steps} steps</span> : null}
                      <span className="work-act-time">{relTime(agent.finished_at || agent.started_at)}</span>
                      <Status value={agent.status} />
                    </summary>
                    <div className="work-run-detail">
                      {agent.summary && <p>{agent.summary}</p>}
                      {agent.error && <p className="work-flag">{agent.error}</p>}
                      {!agent.summary && !agent.error && <p className="work-empty">No detailed output recorded.</p>}
                    </div>
                  </details>
                ))}
              </div>
            )}
          </>
        )}

        {workerInbox.length > 0 && (
          <details className="work-subblock">
            <summary>Worker messages &amp; inbox ({workerInbox.length})</summary>
            <ul className="work-activity-list">
              {workerInbox.slice().reverse().slice(0, 10).map(item => {
                const txt = item.payload?.message || item.payload?.result?.content || item.payload?.result?.verdict || '';
                return <li key={item.id}>
                  <span className="work-pill">{item.sender}</span>
                  <span className="work-act-text">{String(txt).slice(0, 220)}</span>
                  <span className="work-act-time">{relTime(item.created_at)}</span>
                </li>;
              })}
            </ul>
          </details>
        )}
      </section>
  </>;
}

export function Objectives({view}: {view: BoardView}) {
  const {
    section, goals, goalFilter, setGoalFilter, tasks, workflows,
    failures, loaded, title, setTitle, domain, setDomain,
    priority, setPriority, saving, saveError, dispatchBusy, disabledBoard, boardLoaded,
    addGoal, setGoalStatus, dispatchWorker, moveCard, chatLink, activeGoalCount,
    pausedGoalCount, completedGoalCount, visibleGoals, activeCards, standalone, dossiers,
  } = view;
  return <>
      <div className="work-grid">
        <section aria-labelledby="work-goals">
          <div className="work-section-head">
            <h2 id="work-goals"><Target size={18} aria-hidden="true" /> Persistent Goals</h2>
            <div className="work-tabs" role="group" aria-label="Filter goals">
              {([
                ['active', `Active (${activeGoalCount})`],
                ['paused', `Paused (${pausedGoalCount})`],
                ['completed', `Done (${completedGoalCount})`],
                ['all', `All (${goals.length})`],
              ] as const).map(([key, label]) => (
                <button
                  key={key}
                  type="button"
                  aria-pressed={goalFilter === key}
                  className={`work-tab${goalFilter === key ? ' on' : ''}`}
                  onClick={() => setGoalFilter(key)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
          <form className="work-add" onSubmit={event => { event.preventDefault(); void addGoal(); }}>
            <input value={title} onChange={event => setTitle(event.target.value)} maxLength={400} placeholder="Add a persistent autonomous goal…" aria-label="Goal outcome" />
            <select value={domain} onChange={event => setDomain(event.target.value)} aria-label="Goal domain">
              <option value="general">General</option>
              <option value="engineering">Engineering</option>
              <option value="personal">Personal</option>
              <option value="youtube">YouTube</option>
              <option value="business">Business</option>
              <option value="minecraft">Minecraft</option>
            </select>
            <select value={String(priority)} onChange={event => setPriority(Number(event.target.value))} aria-label="Goal priority">
              <option value="1">P1 High</option>
              <option value="2">P2 Normal</option>
              <option value="3">P3 Low</option>
            </select>
            <button className="ghost" type="submit" disabled={!title.trim() || saving}>{saving ? 'Saving…' : 'Add goal'}</button>
          </form>
          {saveError && <p role="alert">{saveError}</p>}
          {loaded && !visibleGoals.length && !failures.includes('Goals') && (
            <p className="work-empty">No {goalFilter === 'all' ? '' : `${goalFilter} `}goals yet. Add one above or use <code>/goal</code> in chat.</p>
          )}
          {visibleGoals.map(goal => <article className="work-card" key={goal.goal_id}>
            <header>
              <span className="work-prio" data-prio={goal.priority}>P{goal.priority}</span>
              <h3>{goal.title}</h3>
              <Status value={goal.status} />
            </header>
            <div className="work-meta">
              <span>
                {goal.domain}
                {goal.checkpoint?.source === 'auto_promoted' ? ' · Auto' : ''}
                {goal.checkpoint?.last_auto_at ? ` · stepped ${relTime(goal.checkpoint.last_auto_at)}` : ''}
              </span>
              <div className="work-actions">
                {goal.status !== 'completed' && (
                  <button
                    type="button"
                    className="work-mini-btn work-run-btn"
                    disabled={dispatchBusy}
                    onClick={() => void dispatchWorker({ goal_id: goal.goal_id, priority: goal.priority }, goal.title.slice(0, 50))}
                  >
                    <Rocket size={11} aria-hidden="true" /> Run Worker
                  </button>
                )}
                {chatLink(goal.checkpoint)}
                {goal.status === 'active' ? (
                  <button type="button" className="work-mini-btn" onClick={() => void setGoalStatus(goal, 'paused')}>Pause</button>
                ) : (
                  <button type="button" className="work-mini-btn" onClick={() => void setGoalStatus(goal, 'active')}>Resume</button>
                )}
                {goal.status !== 'completed' && (
                  <button type="button" className="work-mini-btn" onClick={() => void setGoalStatus(goal, 'completed')}>
                    <Check size={12} aria-hidden="true" /> Done
                  </button>
                )}
              </div>
            </div>
            {goal.checkpoint?.needs_owner_decision && (
              <p className="work-flag">Needs your decision or a concrete write step in Chat.</p>
            )}
            {goal.notes && <p>{goal.notes}</p>}
            <DossierPanel dossier={dossiers[goal.goal_id]} />
            {workflows.filter(item => item.context?.goal_id === goal.goal_id).map(item => <WorkflowRow key={item.run_id} item={item} />)}
          </article>)}
        </section>

        <section aria-labelledby="work-tasks">
          <h2 id="work-tasks"><ListChecks size={18} aria-hidden="true" /> Work Board {disabledBoard ? '· Disabled in Extensions' : failures.includes('Task board') ? '· Unavailable' : boardLoaded ? '(' + activeCards.length + ' open)' : '· Loading'}</h2>
          {activeCards.map(card => <details key={card.card_id} className="work-card">
            <summary className="work-card-sum">
              {card.priority ? <span className="work-prio" data-prio={card.priority}>P{card.priority}</span> : null}
              <span className="work-card-title">{card.title}</span>
              <Status value={card.column} />
            </summary>
            {card.notes && <p style={{ whiteSpace: 'pre-wrap' }}>{card.notes}</p>}
            <DossierPanel dossier={dossiers[`card:${card.card_id}`]} />
            <div className="work-actions" style={{ marginTop: 8 }}>
              <button
                type="button"
                className="work-mini-btn work-run-btn"
                disabled={dispatchBusy}
                onClick={() => void dispatchWorker({ card_id: card.card_id, priority: card.priority || 1 }, card.title.slice(0, 50))}
              >
                <Rocket size={11} aria-hidden="true" /> Run Worker
              </button>
              {card.column !== 'in_progress' && (
                <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, 'in_progress')}>In progress</button>
              )}
              <button type="button" className="work-mini-btn" onClick={() => void moveCard(card, 'done')}>
                <Check size={12} aria-hidden="true" /> Done
              </button>
            </div>
          </details>)}
          {loaded && boardLoaded && !activeCards.length && !tasks.length && !standalone.length && failures.length === 0 && (
            <p className="work-empty">No open tasks or workflows yet.</p>
          )}
          {tasks.slice(0, 8).map(task => <article className="work-card work-task" key={task.request_id}>
            <header>
              <CircleDot size={14} aria-hidden="true" />
              <h3>{task.title}</h3>
              <Status value={task.status === 'completed' && task.verdict && task.verdict !== 'complete' ? task.verdict : task.status} />
            </header>
            {chatLink(task)}
          </article>)}
          {standalone.map(item => <div className="work-card" key={item.run_id}><WorkflowRow item={item} /></div>)}
        </section>
      </div>
  </>;
}

export function Autonomy({view}: {view: BoardView}) {
  const {
    section, goals, tasks, title, autonomy, autodream,
    digest, autoBusy, onCoachDraft, toggleGrant, updateAutonomy, decideProposal,
    cfg, needsDecisionCount, standingGrants,
  } = view;
  return <>
      {cfg && <section className="work-card work-autonomy" aria-labelledby="autonomy-cadence-title">
        <div className="work-autonomy-head">
          <div className="work-autonomy-title">
            <Bot size={18} aria-hidden="true" />
            <h2 id="autonomy-cadence-title">Autonomy &amp; Fair-Share Cadence</h2>
            <Status value={cfg.enabled ? 'active' : 'paused'} />
          </div>

        </div>

        <div className="work-cadence-grid">
          <label className="work-field">
            <span>Auto-create goals &amp; tasks</span>
            <select
              aria-label="Goal auto-creation frequency"
              disabled={autoBusy}
              value={cfg.auto_goal_mode || 'balanced'}
              onChange={e => void updateAutonomy({ auto_goal_mode: e.target.value }, `Auto-goal mode set to ${e.target.value}.`)}
            >
              <option value="proactive">Proactive (5m cooldown · max 12)</option>
              <option value="balanced">Balanced (10m cooldown · max 8)</option>
              <option value="conservative">Conservative (30m cooldown · max 5)</option>
              <option value="manual">Manual only (/goal or Work tab)</option>
            </select>
          </label>
          <label className="work-field">
            <span>Goal step cooldown</span>
            <select
              aria-label="Autonomous step cooldown"
              disabled={autoBusy}
              value={String(Math.round(cfg.cooldown_s))}
              onChange={e => void updateAutonomy({ cooldown_s: Number(e.target.value) }, 'Step cooldown updated.')}
            >
              <option value="30">Continuous (30 sec)</option>
              <option value="60">Fast (1 min)</option>
              <option value="180">Every 3 min</option>
              <option value="300">Every 5 min</option>
              <option value="600">Every 10 min</option>
              <option value="900">Every 15 min</option>
              <option value="1800">Every 30 min</option>
              <option value="3600">Every 60 min</option>
            </select>
          </label>
          <label className="work-field">
            <span>Max bursts / hour</span>
            <select
              aria-label="Maximum autonomous actions per hour"
              disabled={autoBusy}
              value={String(cfg.max_actions_per_hour)}
              onChange={e => void updateAutonomy({ max_actions_per_hour: Number(e.target.value) }, 'Hourly action budget updated.')}
            >
              <option value="2">2 / hour</option>
              <option value="4">4 / hour</option>
              <option value="6">6 / hour</option>
              <option value="8">8 / hour</option>
              <option value="10">10 / hour</option>
              <option value="12">12 / hour</option>
              <option value="20">20 / hour</option>
              <option value="24">24 / hour</option>
              <option value="30">30 / hour (Zero-Downtime)</option>
            </select>
          </label>
          <label className="work-field">
            <span>AutoDream housekeeping</span>
            <select
              aria-label="AutoDream maintenance interval"
              disabled={autoBusy}
              value={String(Math.round(cfg.maintenance_interval_s || 7200))}
              onChange={e => void updateAutonomy({ maintenance_interval_s: Number(e.target.value) }, 'AutoDream interval updated.')}
            >
              <option value="3600">Every 1 hour</option>
              <option value="7200">Every 2 hours</option>
              <option value="14400">Every 4 hours</option>
              <option value="21600">Every 6 hours</option>
            </select>
          </label>
        </div>

        {(autodream?.pending_proposals?.length ?? 0) > 0 && <div className="work-subblock">
          <h3>Pending AutoDream Skill Proposals ({autodream!.pending_proposals!.length})</h3>
          {autodream!.pending_proposals!.map(prop => <div key={prop.proposal_id} className="work-proposal">
            <div>
              <strong>{prop.title}</strong> <span className="work-pill">{prop.slug}</span>
              <p>{prop.rationale}</p>
            </div>
            <div className="work-actions">
              <button type="button" className="ghost" disabled={autoBusy} onClick={() => void decideProposal(prop.proposal_id, 'approve')}>Approve</button>
              <button type="button" className="ghost" disabled={autoBusy} onClick={() => void decideProposal(prop.proposal_id, 'reject')}>Reject</button>
            </div>
          </div>)}
        </div>}
      </section>}

      <div className="work-grid">
        <section className="work-card" aria-labelledby="work-grants-title">
          <h2 id="work-grants-title"><ShieldCheck size={17} aria-hidden="true" /> Standing Grants ({standingGrants.filter(g => g.enabled).length} active)</h2>
          <p className="work-empty" style={{ margin: '0 0 10px' }}>
            Pre-authorized reversible Tier 1/2 scopes so autonomous workers never stall while you are away. Tier-3 destructive or external side effects still fail closed.
          </p>
          {standingGrants.length === 0 ? (
            <p className="work-empty">No standing grants configured yet.</p>
          ) : (
            <div className="work-grant-list">
              {standingGrants.map(g => (
                <div key={g.scope} className="work-proposal">
                  <div>
                    <strong>{g.scope.replaceAll('_', ' ')}</strong> <Status value={g.enabled ? 'active' : 'paused'} />
                    <p>{g.description}</p>
                  </div>
                  <button type="button" className="work-mini-btn" disabled={autoBusy} onClick={() => void toggleGrant(g)}>
                    {g.enabled ? 'Disable' : 'Enable'}
                  </button>
                </div>
              ))}
            </div>
          )}
        </section>

        <section className="work-card" aria-labelledby="work-digest-title">
          <h2 id="work-digest-title"><Activity size={17} aria-hidden="true" /> Owner Decision Digest ({needsDecisionCount})</h2>
          {(digest?.needs_decision_cards?.length ?? 0) > 0 && (
            <div className="work-grant-list">
              {digest!.needs_decision_cards!.map(c => (
                <div key={c.card_id} className="work-proposal">
                  <div>
                    <strong>{c.title}</strong>
                    {c.notes && <p>{c.notes.slice(0, 180)}</p>}
                  </div>
                  <button
                    type="button"
                    className="work-mini-btn"
                    onClick={() => onCoachDraft(`Let's resolve this decision item: "${c.title}"`)}
                  >
                    Decide in Chat
                  </button>
                </div>
              ))}
            </div>
          )}
          {(digest?.needs_decision_cards?.length ?? 0) === 0 && (digest?.pending_approvals?.length ?? 0) === 0 && (
            <p className="work-empty">Nothing blocked on your approval right now.</p>
          )}
          {(autonomy?.recent_actions?.length ?? 0) > 0 && (
            <details className="work-subblock" open>
              <summary>Recent autonomous journal ({autonomy!.recent_actions.length})</summary>
              <ul className="work-activity-list">
                {autonomy!.recent_actions.slice(0, 14).map(act => <li key={act.action_id}>
                  <span className="work-pill">{act.kind.replaceAll('_', ' ')}</span>
                  <span className="work-act-text">{act.summary}</span>
                  <span className="work-act-time">{relTime(act.created_at)}</span>
                </li>)}
              </ul>
            </details>
          )}
        </section>
      </div>
  </>;
}

export function Jobs({view}: {view: BoardView}) {
  const {
    section, goals, tasks, workflows, title, jobs,
    project, setProject, sources, setSources, instruction, setInstruction,
    jobMode, setJobMode, queueing, jobNotice, jobsPath, onCoachDraft,
    queueProjectJob, pendingJobs,
  } = view;
  return <>
      <section className="work-card" aria-labelledby="project-work-title">
        <h2 id="project-work-title">Background Project Work</h2>
        <form className="work-add" onSubmit={event => { event.preventDefault(); void queueProjectJob(); }}>
          <input aria-label="Project" placeholder="Project name" value={project} maxLength={400} required onChange={e => setProject(e.target.value)} />
          <input aria-label="Sources in scope" placeholder="Sources, e.g. a project folder or Apple Notes folder" value={sources} maxLength={2000} required onChange={e => setSources(e.target.value)} />
          <select aria-label="Project action" value={jobMode} onChange={e => setJobMode(e.target.value)}>
            <option value="discover">Find project knowledge</option><option value="task">Run a project task</option>
          </select>
          {jobMode === 'task' && <input aria-label="Task instruction" placeholder="What should Jaeger deliver?" value={instruction} maxLength={12000} required onChange={e => setInstruction(e.target.value)} />}
          <button className="ghost" disabled={!jobsPath || queueing || !project.trim() || !sources.trim() || (jobMode === 'task' && !instruction.trim())}>Queue job</button>
        </form>
        {jobNotice && <p role="status">{jobNotice}</p>}
        {jobs.length > 0 && <details open={pendingJobs.length > 0}><summary>Scheduled &amp; background jobs ({pendingJobs.length} pending · {jobs.length} total)</summary>
          {jobs.slice(0, 15).map(job => <BackgroundJob key={job.job_id} job={job} />)}
        </details>}
      </section>

      <WorkReview onCoachDraft={onCoachDraft} sources={[
        ...goals.filter(g => g.status !== 'completed').map(goal => ({ kind: 'goal' as const, source_id: goal.goal_id, title: goal.title })),
        ...tasks.map(task => ({ kind: 'task' as const, source_id: task.request_id, title: task.title })),
        ...workflows.map(plan => ({ kind: 'plan' as const, source_id: plan.run_id, title: plan.name })),
      ]} />
  </>;
}
