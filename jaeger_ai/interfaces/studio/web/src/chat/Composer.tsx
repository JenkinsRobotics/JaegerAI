import { useRef } from "react";
import { ChatControls, type ChatMenu } from "../ChatControls";
import { VoiceButtons } from "../VoiceButtons";
import type { Settings, State } from "../types";
import { parseCommand } from "../commands/catalog";
import { useCommandCompletion } from "../commands/Completion";

export function Composer({
  draft,
  setDraft,
  editing,
  cancelEdit,
  state,
  settings,
  menu,
  setMenu,
  busy,
  sending,
  send,
  stop,
  onSaved,
  onPage,
  onError,
  commandBusy,
  busyMode,
  recall,
  connectedBody = false,
}: {
  draft: string;
  setDraft: (text: string) => void;
  editing: boolean;
  cancelEdit: () => void;
  state: State;
  settings: Settings | null;
  menu: ChatMenu;
  setMenu: (menu: ChatMenu) => void;
  busy: boolean;
  sending: boolean;
  send: (steer?: boolean) => void;
  stop: () => void;
  onSaved: (settings: Settings, state: State) => void;
  onPage: (id: string) => void;
  onError: (error: string) => void;
  commandBusy: boolean;
  busyMode: "queue" | "steer";
  recall: (direction: -1 | 1, draft: string) => string;
  connectedBody?: boolean;
}) {
  const working = state.status === "working";
  const command = !connectedBody && !!parseCommand(draft);
  const completion = useCommandCompletion(draft, setDraft, !connectedBody);
  // File reads and dictation finish asynchronously while the user can type.
  const latestDraft = useRef(draft);
  latestDraft.current = draft;
  return (
    <form
      className="composer"
      onSubmit={(e) => {
        e.preventDefault();
        send();
      }}
    >
      {completion.menu}
      {editing && (
        <div className="chat-edit-note">
          Editing a previous message · sends as a new turn
          <button type="button" onClick={cancelEdit}>
            Cancel
          </button>
        </div>
      )}
      <textarea
        {...completion.inputProps}
        rows={2}
        maxLength={connectedBody ? 4000 : 16000}
        aria-label="Message the agent"
        placeholder={
          working && !connectedBody
            ? "Add a follow-up, or steer this task…"
            : `Message ${state.robot_name || "Jaeger"}…`
        }
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onKeyDown={(e) => {
          if (
            e.altKey &&
            ["ArrowUp", "ArrowDown"].includes(e.key) &&
            !e.nativeEvent.isComposing
          ) {
            e.preventDefault();
            setDraft(recall(e.key === "ArrowUp" ? -1 : 1, draft));
            return;
          }
          if (completion.key(e)) return;
          if (
            e.key === "Enter" &&
            !e.shiftKey &&
            !e.nativeEvent.isComposing &&
            (settings?.app?.send_with_enter !== false || e.metaKey || e.ctrlKey)
          ) {
            e.preventDefault();
            send();
          }
        }}
      />
      {command && (
        <div className="composer-command-hint">
          Commands run locally · /help lists commands · // sends a literal slash
        </div>
      )}
      <div className="composer-footer">
        {settings && (
          <ChatControls
            settings={settings}
            state={state}
            menu={menu}
            onMenu={setMenu}
            onSaved={onSaved}
            attachmentBudget={16000 - draft.length}
            onAttach={(text) => setDraft(latestDraft.current + text)}
            onPage={onPage}
          />
        )}
        {working && (
          <button
            type="button"
            className="composer-icon"
            aria-label="Stop agent"
            title="Stop agent and queued work"
            onClick={stop}
          >
            ■
          </button>
        )}
        {settings && (
          <VoiceButtons
            settings={settings}
            busy={busy}
            onError={onError}
            onText={(text) =>
              setDraft(
                latestDraft.current
                  ? `${latestDraft.current.trimEnd()} ${text}`
                  : text,
              )
            }
            onSaved={onSaved}
          />
        )}
        {draft.trim() && (
          <>
            {working && !command && !connectedBody && (
              <button
                type="button"
                className="composer-steer"
                disabled={sending}
                onClick={() => send(true)}
                title="Apply at the next model step, or queue if the turn has finished"
              >
                Steer
              </button>
            )}
            <button
              className="composer-send"
              aria-label={
                command
                  ? "Run command"
                  : working && !connectedBody
                    ? busyMode === "steer"
                      ? "Steer message"
                      : "Queue message"
                    : "Send message"
              }
              title={
                command
                  ? "Run command"
                  : working && !connectedBody
                    ? `${busyMode === "steer" ? "Steer this task" : "Queue as a follow-up"} · /busy changes this`
                    : connectedBody
                      ? "Send message"
                      : "Send message · / for commands"
              }
              disabled={
                sending ||
                (connectedBody && working) ||
                commandBusy ||
                (!command && !["ready", "working"].includes(state.status))
              }
            >
              {command ? "↵" : working ? "+" : "↑"}
            </button>
          </>
        )}
      </div>
    </form>
  );
}
