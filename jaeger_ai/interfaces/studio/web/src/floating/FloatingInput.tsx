/** Compact native/browsable input surface; behavior lives in useFloatingInput. */
import { AgentIcon } from "../AgentIcon";
import { ChatControls } from "../ChatControls";
import { VoiceButtons } from "../VoiceButtons";
import { CommandResult } from "../commands/CommandResult";
import { hideFloating, openPage } from "../desktopBridge";
import { useFloatingInput } from "./useFloatingInput";
import "./floating.css";

export function FloatingInput() {
  const {
    state,
    settings,
    draft,
    target,
    error,
    connectionError,
    notice,
    sending,
    menu,
    setMenu,
    root,
    input,
    change,
    commands,
    completion,
    command,
    working,
    blocked,
    send,
    selectTarget,
    saved,
    visible,
    beforeVoice,
    setError,
    attach,
    dictate,
  } = useFloatingInput();
  return (
    <div
      className="floating-input"
      ref={root}
      aria-label="Floating Input"
      onKeyDown={(event) => {
        if (event.key !== "Escape" || event.defaultPrevented) return;
        event.preventDefault();
        if (menu) setMenu("");
        else if (commands.result) commands.dismiss();
        else void hideFloating();
      }}
    >
      <div className="floating-inset" aria-hidden="true" />
      <form
        onSubmit={(event) => {
          event.preventDefault();
          void send();
        }}
      >
        <div className="floating-input-row">
          <AgentIcon
            name={state.robot_name}
            avatar={settings?.avatar}
            pack={settings?.appearance.agent_icon_pack}
          />
          <textarea
            ref={input}
            {...completion.inputProps}
            aria-label="Floating message"
            rows={1}
            maxLength={16000}
            placeholder="What can I help you with today?"
            value={draft}
            disabled={sending}
            onChange={(event) => change(event.target.value)}
            onKeyDown={(event) => {
              if (completion.key(event)) return;
              if (
                event.altKey &&
                ["ArrowUp", "ArrowDown"].includes(event.key)
              ) {
                event.preventDefault();
                change(
                  commands.recall(event.key === "ArrowUp" ? -1 : 1, draft),
                );
                return;
              }
              if (
                event.key === "Enter" &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing &&
                (settings?.app?.send_with_enter !== false ||
                  event.metaKey ||
                  event.ctrlKey)
              ) {
                event.preventDefault();
                void send();
              }
            }}
          />
          <select
            aria-label="Conversation target"
            value={target}
            disabled={sending}
            onChange={(event) =>
              selectTarget(event.target.value as "new" | "current")
            }
          >
            <option value="new">New chat</option>
            <option value="current">Current chat</option>
          </select>
          <button
            className="floating-send"
            type="submit"
            disabled={blocked}
            aria-label={command ? "Run command" : "Send message"}
            title={command ? "Run command" : "Send message"}
          >
            ↑
          </button>
          <button
            type="button"
            className="floating-dismiss"
            aria-label="Dismiss floating input"
            title="Dismiss · Esc"
            onClick={() => void hideFloating()}
          >
            ×
          </button>
        </div>
        {(sending ||
          working ||
          ["starting", "switching"].includes(state.status)) && (
          <p className="floating-hint" role="status">
            {sending
              ? "Sending…"
              : working
                ? `${state.phase || "Working"} · ${state.queued} queued`
                : state.status}
          </p>
        )}
        {working && target === "new" && !command && (
          <p className="floating-hint">
            Choose Current chat to {commands.busyMode} a follow-up while the
            agent works.
          </p>
        )}
        {completion.menu}
      </form>
      {(error || connectionError) && (
        <p className="floating-error" role="alert">
          {error || connectionError}
        </p>
      )}
      {notice && (
        <p className="floating-hint" role="status">
          {notice}
        </p>
      )}
      <CommandResult
        result={commands.result}
        busy={commands.busy}
        onAction={(run) => void commands.action(run)}
        onClose={commands.dismiss}
      />
      {settings && (
        <div className="operator-page floating-controls composer-footer">
          <ChatControls
            settings={settings}
            state={state}
            menu={menu}
            onMenu={setMenu}
            onSaved={saved}
            onAttach={attach}
            onPage={(page) => void openPage(page)}
            attachmentBudget={16000 - draft.length}
          />
          {visible && (
            <VoiceButtons
              settings={settings}
              busy={
                sending ||
                commands.busy ||
                !!connectionError ||
                !["ready", "stopped"].includes(state.status)
              }
              onText={dictate}
              onSaved={saved}
              onError={setError}
              beforeVoice={beforeVoice}
            />
          )}
        </div>
      )}
    </div>
  );
}
