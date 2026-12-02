import { useState } from "react";
import { api } from "../api";
import type { Act } from "./types";
type Review = {
  review_token: string;
  files: { path: string; kind: string; validation: string; diff: string }[];
  published: boolean;
  boundary: string;
};
export function HelperArtifacts({
  id,
  busy,
  act,
}: {
  id: string;
  busy: boolean;
  act: Act;
}) {
  const [review, setReview] = useState<Review | null>(null);
  return (
    <section aria-label="Helper deliverables">
      <button
        disabled={busy}
        onClick={() =>
          void act(async () =>
            setReview(await api<Review>("/api/work/helper/review", { id })),
          )
        }
      >
        Review deliverables
      </button>
      {review && (
        <>
          <p>{review.boundary}</p>
          {review.files.map((file) => (
            <details key={file.path}>
              <summary>
                {file.path} · {file.kind} · {file.validation}
              </summary>
              <pre style={{ overflowX: "auto", maxHeight: 320 }}>
                {file.diff}
              </pre>
            </details>
          ))}
          {!!review.files.length && (
            <button
              disabled={busy || review.published}
              onClick={() =>
                void act(async () => {
                  await api("/api/work/helper/publish", {
                    id,
                    review_token: review.review_token,
                  });
                  setReview(
                    await api<Review>("/api/work/helper/review", { id }),
                  );
                })
              }
            >
              {review.published
                ? "Published to workspace"
                : "Approve and publish separate copy"}
            </button>
          )}
        </>
      )}
    </section>
  );
}
