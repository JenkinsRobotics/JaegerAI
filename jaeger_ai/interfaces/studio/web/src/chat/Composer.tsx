import { useEffect, useRef, useState } from "react";
import { api } from "../api";
import { ChatControls, type ChatMenu } from "../ChatControls";
import { VoiceButtons } from "../VoiceButtons";
import type { Settings, State } from "../types";
import { parseCommand } from "../commands/catalog";
import { useCommandCompletion } from "../commands/Completion";
import { useSpellingCoach } from "./SpellingCoach";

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
  images = [], onImages, suggestion, predictions, togglePredictions,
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
  images?: { name: string; url: string }[];
  onImages?: (images: { name: string; url: string }[]) => void;
  suggestion?: string;
  predictions?: boolean;
  togglePredictions?: () => void;
}) {
  const working = state.status === "working";
  const command = !connectedBody && !!parseCommand(draft);
  const completion = useCommandCompletion(draft, setDraft, !connectedBody);
  const spelling = useSpellingCoach(draft, setDraft);
  // File reads and dictation finish asynchronously while the user can type.
  const latestDraft = useRef(draft);
  latestDraft.current = draft;
  const [clip, setClip] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const alive = useRef(false);
  const picker = useRef<HTMLInputElement>(null);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  async function attach(files: File[]) {
    if (!onImages || reading || sending || !files.length) return;
    if (images.length + files.length > 6 || files.some(f => !["image/jpeg", "image/png"].includes(f.type) || f.size > 4 * 1024 * 1024)) {
      onError("Attach up to six JPEG or PNG images, at most 4 MiB each."); return;
    }
    setReading(true);
    try {
      const added = await Promise.all(files.map(file => new Promise<{ name: string; url: string }>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve({ name: file.name, url: String(reader.result) });
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
      })));
      if (alive.current) onImages([...images, ...added]);
    } catch (error) { if (alive.current) onError(String(error)); }
    finally { if (alive.current) setReading(false); }
  }
  async function previewClipboard() {
    setReading(true);
    try {
      let text: string;
      try { text = await navigator.clipboard.readText(); }
      catch {
        const native = await api<{ text?: string }>("/api/chat/clipboard", {});
        text = native.text || "";
      }
      if (!text || new TextEncoder().encode(text).length > 100_000) throw new Error("Clipboard has no text or exceeds the 100 KB preview limit.");
      if (alive.current) setClip(text);
    } catch (error) { if (alive.current) onError(String(error)); }
    finally { if (alive.current) setReading(false); }
  }
  return (
    <form
      className="composer"
      onDragOver={e => { if (onImages && e.dataTransfer.types.includes("Files")) e.preventDefault(); }}
      onDrop={e => { if (onImages && e.dataTransfer.files.length) { e.preventDefault(); void attach(Array.from(e.dataTransfer.files)); } }}
      onSubmit={(e) => {
        e.preventDefault();
        if (!reading && (!images.length || (!command && state.status === "ready"))) send();
      }}
    >
      {completion.menu}
      {spelling.panel}
      {clip !== null && <section className="studio-clipboard" aria-label="Clipboard preview">
        <pre>{clip}</pre>
        <button type="button" onClick={() => { setDraft((latestDraft.current + clip).slice(0, 16000)); setClip(null); }}>Insert clipboard text</button>
        <button type="button" onClick={() => setClip(null)}>Close preview</button>
      </section>}
      {images.length > 0 && <div className="studio-image-drafts" aria-label="Attached images">{images.map((image, index) =>
        <span key={index}><img src={image.url} alt={image.name} /><button type="button" disabled={sending || reading} onClick={() => onImages?.(images.filter((_, i) => i !== index))} aria-label={`Remove ${image.name}`}>×</button></span>)}</div>}
      {!draft && !images.length && suggestion && <button type="button" onClick={() => setDraft(suggestion)}>Use suggestion: {suggestion}</button>}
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
        {...spelling.inputProps}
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
        onPaste={e => {
          const files = Array.from(e.clipboardData.files).filter(file => file.type.startsWith("image/"));
          if (onImages && files.length) { e.preventDefault(); void attach(files); }
        }}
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
            if (!reading && (!images.length || (!command && state.status === "ready"))) send();
          }
        }}
      />
      {command && (
        <div className="composer-command-hint">
          Commands run locally · /help lists commands · // sends a literal slash
        </div>
      )}
      <div className="composer-footer">
        {onImages && <>
          <input ref={picker} hidden type="file" accept="image/png,image/jpeg" multiple onChange={e => { void attach(Array.from(e.target.files || [])); e.target.value = ""; }} />
          <button type="button" disabled={reading || sending} onClick={() => picker.current?.click()} aria-label="Attach images">Image</button>
          <button type="button" disabled={reading} onClick={() => void previewClipboard()} aria-label="Preview clipboard">Paste</button>
        </>}
        {togglePredictions && <button type="button" aria-label="Next-prompt suggestions" aria-pressed={predictions} onClick={togglePredictions}>Suggest</button>}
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
        <button
          type="button"
          className={`composer-icon spell-toggle${spelling.enabled ? " on" : ""}`}
          aria-pressed={spelling.enabled}
          aria-label={spelling.enabled ? "Spelling Coach on" : "Spelling Coach off"}
          title={spelling.enabled ? "Spelling Coach on · click to pause" : "Turn on Spelling Coach"}
          onClick={spelling.toggle}
        >ABC</button>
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
        {(draft.trim() || images.length > 0) && (
          <>
            {working && !command && !connectedBody && !images.length && (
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
                reading ||
                (images.length > 0 && (working || command)) ||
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
