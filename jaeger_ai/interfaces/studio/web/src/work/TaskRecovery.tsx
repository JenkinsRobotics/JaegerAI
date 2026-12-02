import { useState } from "react";
import { api } from "../api";
import type { Act } from "./types";
type Recovery = {
  can_continue: boolean;
  uncertain: { id: string; name: string }[];
  updated: number | null;
  continued_by: string;
  message_count: number;
  reason?: string;
};
export function TaskRecovery({
  id,
  act,
  busy,
  refresh,
}: {
  id: string;
  act: Act;
  busy: boolean;
  refresh: () => Promise<void>;
}) {
  const [data, setData] = useState<Recovery | null>(null);
  const [review, setReview] = useState("");
  return (
    <section aria-label="Task recovery">
      <button
        disabled={busy}
        onClick={() =>
          void act(async () =>
            setData(await api<Recovery>("/api/work/recovery", { id })),
          )
        }
      >
        Review recovery
      </button>
      {data && (
        <>
          {data.reason && <p role="status">{data.reason}</p>}
          <p>
            {data.updated
              ? `Saved ${data.message_count} transcript entries. `
              : "No checkpoint was saved. "}
            Continuation opens a separate conversation and keeps the original
            receipt.
          </p>
          {data.uncertain.length > 0 && (
            <p role="alert">
              Uncertain actions: {data.uncertain.map((c) => c.name).join(", ")}.
              Check their actual effects and record your findings before
              continuing.
            </p>
          )}
          {data.continued_by && (
            <p>Already continued as {data.continued_by.slice(0, 8)}.</p>
          )}
          {data.can_continue && (
            <>
              <label>
                Recovery review
                <textarea
                  value={review}
                  maxLength={4000}
                  onChange={(e) => setReview(e.target.value)}
                  placeholder="What completed, what needs checking, and what should happen next"
                />
              </label>
              <button
                disabled={busy || (!!data.uncertain.length && !review.trim())}
                onClick={() =>
                  void act(async () => {
                    await api("/api/work/recovery/continue", { id, review });
                    setData(await api<Recovery>("/api/work/recovery", { id }));
                    await refresh();
                  })
                }
              >
                Continue from checkpoint
              </button>
            </>
          )}
        </>
      )}
    </section>
  );
}
