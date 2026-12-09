import { useState } from "react";
import { api } from "../api";
import { ReplyMarkdown } from "../ReplyMarkdown";
import {
  when,
  type Work,
  type BoardData,
  type Act,
  type Cadence,
} from "./types";

type Limits = Pick<Cadence["config"], "cooldown_s" | "max_actions_per_hour" | "steps_per_goal">;
const limitKeys = ["cooldown_s", "max_actions_per_hour", "steps_per_goal"] as const;

async function configureCadence(changes: Partial<Cadence["config"]>) {
  const receipt = await api<Partial<Cadence["config"]> & { ok?: boolean; error?: string }>("/api/work/cadence", changes);
  if (!receipt || receipt.ok === false ||
      Object.entries(changes).some(([key, value]) => receipt[key as keyof Cadence["config"]] !== value)) {
    throw new Error(receipt?.error || "Gateway did not confirm the cadence settings.");
  }
}

function CadenceSettings({
  config,
  busy,
  act,
  refresh,
}: {
  config: Cadence["config"];
  busy: boolean;
  act: Act;
  refresh: () => Promise<void>;
}) {
  const [draft, setDraft] = useState<Partial<Limits>>({});
  const values = { ...config, ...draft };
  const changed = limitKeys.filter(key => draft[key] !== undefined && draft[key] !== config[key]);
  return (
    <form
      className="space-goal-form"
      onSubmit={(e) => {
        e.preventDefault();
        if (busy || !changed.length) return;
        void act(async () => {
          await configureCadence(Object.fromEntries(changed.map(key => [key, values[key]])));
          await refresh();
          setDraft({});
        });
      }}
    >
      <div className="work-form-row">
        <label>
          Goal cooldown (minutes)
          <input
            type="number"
            min={1}
            max={1440}
            required
            disabled={busy}
            value={values.cooldown_s / 60}
            onChange={(e) => setDraft(current => ({ ...current, cooldown_s: Math.round(Number(e.target.value) * 60) }))}
          />
        </label>
        <label>
          Maximum steps per hour
          <input
            type="number"
            min={1}
            max={12}
            required
            disabled={busy}
            value={values.max_actions_per_hour}
            onChange={(e) => setDraft(current => ({ ...current, max_actions_per_hour: Number(e.target.value) }))}
          />
        </label>
        <label>
          Steps before goal review
          <input
            type="number"
            min={1}
            max={10}
            required
            disabled={busy}
            value={values.steps_per_goal}
            onChange={(e) => setDraft(current => ({ ...current, steps_per_goal: Number(e.target.value) }))}
          />
        </label>
      </div>
      <div className="workspace-actions">
        <small>
          Limits apply to both automatic and “Step next goal” requests.
        </small>
        <button disabled={busy || !changed.length}>Save cadence limits</button>
      </div>
    </form>
  );
}
export function Autonomy({
  work,
  data,
  busy,
  act,
  refresh,
}: {
  work: Work;
  data: BoardData;
  busy: boolean;
  act: Act;
  refresh: () => Promise<void>;
}) {
  const cadence = data.cadence;
  const configure = (changes: Partial<Cadence["config"]>) =>
    void act(async () => {
      await configureCadence(changes);
      await refresh();
    });
  const change = (path: string, body: unknown) =>
    void act(async () => {
      const receipt = await api<{ ok?: boolean; error?: string; request_id?: string }>(path, body);
      if (receipt?.ok === false) throw new Error(receipt.error || "Gateway rejected the cadence action.");
      if (path === "/api/work/cadence/step" &&
        (typeof receipt?.request_id !== "string" || !receipt.request_id.trim())) {
        throw new Error("Gateway did not confirm the goal step.");
      }
      if (path === "/api/work/cadence/goal" && receipt?.ok !== true) {
        throw new Error("Gateway did not confirm the goal enrollment.");
      }
      await refresh();
    });
  return (
    <section className="work-section">
      <section className="settings-section"><h3>Ready-card pickup</h3><label className="toggle"><input type="checkbox" role="switch" checked={!!cadence.config.dispatch_ready} disabled={busy} onChange={e=>configure({dispatch_ready:e.target.checked})}/><span>Run enabled cards while idle</span></label><p>Only cards marked “Allow automatic pickup” in Next are eligible. Paused goals, review holds and active work are respected. Pickup has its own budget at the hourly limit below and rotates with scheduled work, goal steps and Deep Think.</p></section>
      <div className="workspace-actions">
        <h3>Goal cadence · {cadence.config.enabled ? "Enabled" : "Paused"}</h3>
        <button
          disabled={busy}
          onClick={() =>
            configure({ enabled: !cadence.config.enabled })
          }
        >
          {cadence.config.enabled ? "Pause cadence" : "Enable cadence"}
        </button>
        <button
          disabled={
            busy || !!cadence.waiting_for || cadence.next_eligible_in_s > 0
          }
          onClick={() => change("/api/work/cadence/step", {})}
        >
          Step next goal
        </button>
      </div>
      <p className="workspace-note">
        Opt in individual active goals below. Jaeger takes bounded steps using
        the current model, tools and conversation while the app is open and
        idle. New goals and board cards are not automatically enrolled.
      </p>
      <div className="work-metrics">
        <div>
          <b>
            {cadence.actions_last_hour} / {cadence.config.max_actions_per_hour}
          </b>
          <span>Steps this hour</span>
        </div>
        <div>
          <b>{Math.ceil(cadence.next_eligible_in_s / 60)} min</b>
          <span>Until budget is available</span>
        </div>
        <div>
          <b>
            {
              work.goals.filter(
                (g) => g.status === "active" && cadence.goals[g.id]?.enabled,
              ).length
            }
          </b>
          <span>Enrolled active goals</span>
        </div>
      </div>
      {cadence.waiting_for && (
        <p className="workspace-feedback">{cadence.waiting_for}</p>
      )}
      <CadenceSettings
        config={cadence.config}
        {...{ busy, act, refresh }}
      />
      <h3>Goals allowed to advance</h3>
      {work.goals
        .filter((g) => g.status !== "completed")
        .map((goal) => {
          const policy = cadence.goals[goal.id];
          return (
            <article className="cadence-goal" key={goal.id}>
              <div>
                <b>{goal.title}</b>
                <small>
                  {goal.status} · {policy?.steps || 0} steps since approval
                  {policy?.reason ? ` · ${policy.reason}` : ""}
                </small>
              </div>
              {goal.status === "active" ? (
                <button
                  disabled={busy}
                  onClick={() =>
                    change("/api/work/cadence/goal", {
                      id: goal.id,
                      enabled: !policy?.enabled,
                    })
                  }
                >
                  {policy?.enabled
                    ? "Stop automatic steps"
                    : "Allow automatic steps"}
                </button>
              ) : (
                <a href="#goals">Activate in Goals</a>
              )}
            </article>
          );
        })}
      {!work.goals.some((g) => g.status !== "completed") && (
        <p className="workspace-note">
          Create and activate a goal in <a href="#goals">Goals</a> to get
          started.
        </p>
      )}
      <p className="workspace-note">
        Each goal stops for review at its step limit or after a failed,
        interrupted or incomplete step. Pausing cadence stops new steps; use
        Stop task to cancel work already running. The app’s Stop agent work
        action also pauses cadence.
      </p>
      <h3>Recent goal steps</h3>
      {cadence.actions.map((action) => (
        <details className="work-task" key={action.request_id}>
          <summary>
            <span className="work-task-text">
              <b>
                {work.goals.find((g) => g.id === action.goal_id)?.title ||
                  "Goal"}
              </b>
              <small>
                {when(action.created)} · {action.source}
              </small>
            </span>
            <span className="work-status" data-status={action.status}>
              {action.status}
            </span>
          </summary>
          <div className="work-task-detail">
            {action.result ? (
              <ReplyMarkdown text={action.result} streaming={false} />
            ) : (
              <p className="workspace-note">Waiting for a result…</p>
            )}
            <small>Task {action.request_id.slice(0, 8)}</small>
            {["queued", "running"].includes(action.status) && (
              <button
                disabled={busy}
                onClick={() =>
                  change("/api/tasks/cancel", { id: action.request_id })
                }
              >
                Stop task
              </button>
            )}
          </div>
        </details>
      ))}
      {!cadence.actions.length && (
        <p className="workspace-note">No cadence steps have run.</p>
      )}
    </section>
  );
}
