import { useState } from "react";
import { api } from "../api";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { Toggle } from "../operator-pages/controls";
import type { Act, DeepThink } from "./types";

export function DeepThinkControls({
  state,
  busy,
  act,
  refresh,
}: {
  state: DeepThink;
  busy: boolean;
  act: Act;
  refresh: () => Promise<void>;
}) {
  const [draft, setDraft] = useState(state.config);
  const save = (config = draft) =>
    void act(async () => {
      await api("/api/work/deepthink", config);
      await refresh();
    });
  return (
    <section className="work-section">
      <header className="workspace-actions">
        <h3>Deep Think · {state.stage}</h3>
        <button
          disabled={busy || (!state.active && !state.config.enabled)}
          onClick={() =>
            void act(async () => {
              await api("/api/work/deepthink/stop", {});
              setDraft({ ...draft, enabled: false });
              await refresh();
            })
          }
        >
          Stop & pause
        </button>
      </header>
      <p className="workspace-note">
        Uses this agent’s tools and permissions. Runs share the primary queue;
        chat history stays separate. A selected model temporarily replaces the
        chat model and is restored afterwards.
      </p>
      <form
        className="space-goal-form"
        onSubmit={(e) => {
          e.preventDefault();
          save();
        }}
      >
        <Toggle
          label="Process approved proposals while idle"
          checked={draft.enabled}
          disabled={busy || state.active}
          onChange={(enabled) => setDraft({ ...draft, enabled })}
        />
        <div className="work-form-row">
          <label>
            Cooldown (minutes)
            <input
              type="number"
              min={1}
              max={1440}
              required
              value={draft.cooldown_s / 60}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  cooldown_s: Math.round(Number(e.target.value) * 60),
                })
              }
            />
          </label>
          <label>
            Automatic runs per hour
            <input
              type="number"
              min={1}
              max={12}
              required
              value={draft.max_actions_per_hour}
              onChange={(e) =>
                setDraft({
                  ...draft,
                  max_actions_per_hour: Number(e.target.value),
                })
              }
            />
          </label>
        </div>
        <details>
          <summary>Deep Think model</summary>
          <p className="workspace-note">
            Leave empty to use the current model. Overrides use the same
            provider and credentials. Local GGUF models also need a model file
            path.
          </p>
          <label>
            Model
            <input
              value={draft.model}
              onChange={(e) => setDraft({ ...draft, model: e.target.value })}
              placeholder="Use chat model"
            />
          </label>
          <label>
            Local model path
            <input
              value={draft.model_path}
              onChange={(e) =>
                setDraft({ ...draft, model_path: e.target.value })
              }
              placeholder="Use chat model file"
            />
          </label>
        </details>
        <div className="workspace-actions">
          <small>
            {state.actions_last_hour} runs this hour ·{" "}
            {state.config.enabled
              ? state.waiting_for ||
                (state.next_eligible_in_s
                  ? `Next eligible in ${state.next_eligible_in_s}s`
                  : "Waiting for an approved proposal")
              : "Automatic work paused"}
          </small>
          <button disabled={busy || state.active}>
            Save Deep Think settings
          </button>
        </div>
      </form>
    </section>
  );
}

export function PlanCheckpoint({ id }: { id: string }) {
  const [plan, setPlan] = useState("");
  return (
    <details
      onToggle={(e) => {
        if (e.currentTarget.open && !plan)
          void api<{ text: string }>(
            `/api/work/deepthink/plan?id=${encodeURIComponent(id)}`,
          ).then(
            (r) => setPlan(r.text),
            (e) => setPlan(String(e)),
          );
      }}
    >
      <summary>Saved execution plan</summary>
      <ReplyMarkdown text={plan || "Loading plan…"} streaming={false} />
    </details>
  );
}
