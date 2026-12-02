import { useState } from "react";
import { api } from "../api";
import { ReplyMarkdown } from "../ReplyMarkdown";
import { DeepThinkControls, PlanCheckpoint } from "./DeepThinkControls";
import { TaskReceipt } from "./TaskReceipt";
import { type Work, type BoardData, type Act, running } from "./types";
export function Proposals({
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
  const [title, setTitle] = useState(""),
    [filter, setFilter] = useState("open");
  const proposals = data.cards.filter((c) => c.source === "deepthink");
  const change = (id: string, action: string) =>
    void act(async () => {
      await api("/api/work/proposals", { id, action });
      await refresh();
    });
  return (
    <section className="work-section">
      {data.deepthink && (
        <DeepThinkControls
          state={data.deepthink}
          busy={busy}
          act={act}
          refresh={refresh}
        />
      )}
      <h3>Deep Think proposals</h3>
      <p className="workspace-note">
        The existing skill-development queue, including agent-proposed work.
        Approved work uses the staged planner, execution and receipt checks.
        Unverified work gets one informed retry; completion still needs your
        review.
      </p>
      <form
        className="workspace-actions"
        onSubmit={(e) => {
          e.preventDefault();
          void act(async () => {
            await api("/api/work/proposals", { action: "add", title });
            setTitle("");
            await refresh();
          });
        }}
      >
        <input
          aria-label="New proposal"
          required
          maxLength={200}
          placeholder="A skill or improvement to review…"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
        />
        <button disabled={busy || !title.trim()}>Add proposal</button>
      </form>
      <div className="workspace-actions">
        <h3>
          {proposals.filter((c) => c.column === "backlog").length} awaiting
          approval
        </h3>
        <select
          aria-label="Filter proposals"
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        >
          <option value="open">Open</option>
          <option value="all">All proposals</option>
          <option value="done">Reviewed</option>
        </select>
      </div>
      {proposals
        .filter(
          (c) =>
            filter === "all" ||
            (filter === "open" ? c.column !== "done" : c.column === "done"),
        )
        .map((card) => {
          const task = work.tasks.find((t) => t.id === card.request_id),
            active = !!task && running(task);
          return (
            <article className="proposal-card" key={card.id}>
              <header>
                <h3>{card.title}</h3>
                <span className="work-status">
                  {card.tags.includes("failed")
                    ? "Verification failed"
                    : card.tags.includes("rejected")
                      ? "Rejected"
                      : active
                        ? "Working"
                        : card.review_required
                          ? "Review result"
                          : card.column === "backlog"
                            ? "Awaiting approval"
                            : card.column === "ready"
                              ? "Approved"
                              : card.column === "done"
                                ? "Reviewed"
                                : card.column}
                </span>
              </header>
              <small>
                Proposed by {card.created_by} · {card.attempts} assigned runs
              </small>
              {card.description && (
                <p className="work-prompt">{card.description}</p>
              )}
              <div className="workspace-actions">
                {["backlog", "blocked"].includes(card.column) && (
                  <button
                    disabled={busy || active}
                    onClick={() => change(card.id, "approve")}
                  >
                    {card.review_required
                      ? "Approve another step"
                      : "Approve proposal"}
                  </button>
                )}
                {card.column === "ready" && (
                  <button
                    disabled={
                      busy || !["ready", "working"].includes(work.state.status)
                    }
                    onClick={() =>
                      void act(async () => {
                        await api("/api/work/cards/run", {
                          id: card.id,
                          session: work.state.session,
                        });
                        await refresh();
                      })
                    }
                  >
                    Run Deep Think
                  </button>
                )}
                {card.review_required && (
                  <button
                    disabled={busy || active}
                    onClick={() => change(card.id, "complete")}
                  >
                    Mark reviewed
                  </button>
                )}
                {!active && card.column !== "done" && (
                  <button
                    disabled={busy}
                    onClick={() => change(card.id, "reject")}
                  >
                    Reject proposal
                  </button>
                )}
              </div>
              {card.attempts > 0 && <PlanCheckpoint id={card.id} />}
              {card.result && <p className="workspace-note">{card.result}</p>}
              {task ? (
                <TaskReceipt {...{ task, work, busy, act, refresh }} />
              ) : (
                card.result && (
                  <ReplyMarkdown text={card.result} streaming={false} />
                )
              )}
            </article>
          );
        })}
      {!proposals.length && (
        <div className="space-empty">
          <h3>No improvement proposals yet</h3>
          <p>
            Add an idea here or ask the agent to propose a Deep Think task. Its
            proposal will wait for your review.
          </p>
        </div>
      )}
      <p className="workspace-note">
        Skill-review tasks must record a new revision to pass verification.
        General tasks require a successful change receipt. These checks do not
        guarantee every task is correct or automatically train model weights.
      </p>
    </section>
  );
}
