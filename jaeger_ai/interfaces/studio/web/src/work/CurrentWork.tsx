import "./current-work.css";

export type CurrentStatus = {
  state: string;
  label: string;
  detail: string;
  queued: number;
  helpers: number;
};

export function CurrentWork({
  current,
  disconnected = false,
}: {
  current?: CurrentStatus;
  disconnected?: boolean;
}) {
  const state = disconnected ? "disconnected" : current?.state || "loading";
  return (
    <section
      className="work-now"
      role="status"
      aria-label="Agent current status"
      data-state={state}
    >
      <span className="work-now-dot" aria-hidden="true" />
      <div className="work-now-copy">
        <strong>
          {disconnected
            ? "Connection lost"
            : current?.label || "Checking agent…"}
        </strong>
        <p>
          {disconnected
            ? "Current status unavailable. Reconnecting…"
            : current?.detail || "Reading the current work state."}
        </p>
      </div>
      {!disconnected && current && (
        <small className="work-now-counts">
          {current.queued} queued · {current.helpers}{" "}
          {current.helpers === 1 ? "sub-agent" : "sub-agents"} working
        </small>
      )}
    </section>
  );
}
