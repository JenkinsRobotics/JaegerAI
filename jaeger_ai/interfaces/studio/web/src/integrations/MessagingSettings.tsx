import { DeliveryReceipts } from "./DeliveryReceipts";
import type { Connection } from "../types";
import { Toggle } from "../operator-pages/controls";
import { CommaList } from "./CommaList";

export function MessagingSettings({
  connection: c,
  health,
  dirty,
  change,
}: {
  connection: Connection;
  health?: Connection;
  dirty: boolean;
  change: (patch: Partial<Connection>) => void;
}) {
  const listener = health?.listener;
  return (
    <section className="connection-fields" aria-label="Messaging">
      <CommaList
        label="Allowed user IDs (comma-separated)"
        values={c.allowed_users || []}
        change={(allowed_users) => change({ allowed_users })}
      />
      <Toggle
        label="Receive messages and reply"
        checked={!!c.receive_messages}
        onChange={(receive_messages) =>
          change({
            receive_messages,
            allowed_tools: receive_messages
              ? [...new Set([...c.allowed_tools, "send_message"])]
              : c.allowed_tools,
          })
        }
      />
      <p className="muted">
        Replies use this agent, with separate history for each sender and chat.
        {c.transport === "discord"
          ? " Allowed users can DM the bot or mention it in allowed channels."
          : " Both the sender and chat must be allowed."}{" "}
        The app must be running. Incoming work waits for the primary agent to be
        ready.
      </p>
      {c.receive_messages && (
        <>
          <Toggle
            label="Allow agent tools after task approval"
            checked={!!c.remote_tools}
            onChange={(remote_tools) => change({ remote_tools })}
          />
          <p className="muted">
            Off: text conversation only. On: each task requires approval before
            using tools. Approve here or enable remote approvals below. Normal
            tool permissions still apply.
          </p>
          <Toggle
            label="Allow approvals from the initiating chat"
            checked={!!c.remote_approvals}
            onChange={(remote_approvals) => change({ remote_approvals })}
          />
          <p className="muted">
            Authorized users can approve their own task and tool requests using
            /approve or /deny. Each decision applies once, only to the sender,
            chat and topic that initiated the work.
          </p>
          <Toggle
            label="Send task progress notifications"
            checked={!!c.progress_notifications}
            onChange={(progress_notifications) =>
              change({ progress_notifications })
            }
          />
          <p className="muted">
            Use /status, /cancel TASK_ID and /approvals in Telegram or Discord.
            These controls remain available while the agent is busy.
          </p>
        </>
      )}
      {!dirty && listener && (
        <div role="status">
          <strong>
            {listener.paused && c.receive_messages
              ? "Chat paused"
              : listener.state}
          </strong>
          <span>
            {" "}
            · {listener.counts.pending || 0} waiting ·{" "}
            {listener.counts.completed || 0} finished
          </span>
          {listener.paused && c.receive_messages && (
            <p className="muted">
              Start the agent or save connections to resume incoming work.
            </p>
          )}
          {listener.error && <p className="error">{listener.error}</p>}
          {!!listener.counts.pending &&
            !listener.paused &&
            listener.waiting_for && (
              <p className="muted">Waiting: {listener.waiting_for}</p>
            )}
          {!!listener.deliveries?.length && (
            <DeliveryReceipts deliveries={listener.deliveries} />
          )}
          {listener.latest && (
            <p className="muted">
              Last message: {listener.latest.status}
              {listener.latest.error ? ` · ${listener.latest.error}` : ""}
            </p>
          )}
        </div>
      )}
    </section>
  );
}
