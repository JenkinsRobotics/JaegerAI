import { useEffect, useLayoutEffect, useRef, useState } from "react";
import type { PromptAttachment } from "@jaeger/ui-protocol";
import { api } from "../api";
import { ChatControls, type ChatMenu } from "../ChatControls";
import { VoiceButtons } from "../VoiceButtons";
import type { Settings, State } from "../types";
import { parseCommand } from "../commands/catalog";
import { useCommandCompletion } from "../commands/Completion";
import { useSpellingCoach } from "./SpellingCoach";

export type DraftImage = { name: string; url: string };
const attachmentLimit = 6;
const attachmentError = "Attach up to six JPEG or PNG images, at most 4 MiB each.";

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
  targetLabel,
  images = [], onImages, attachments = [], onAttachments, suggestion, predictions, togglePredictions,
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
  targetLabel?: string;
  images?: DraftImage[];
  onImages?: (update: (current: DraftImage[]) => DraftImage[]) => void;
  attachments?: PromptAttachment[];
  onAttachments?: (update: (current: PromptAttachment[]) => PromptAttachment[]) => void;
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
  const draftLimit = connectedBody ? 4000 : 16000;
  const [clip, setClip] = useState<string | null>(null);
  const [reading, setReading] = useState(false);
  const alive = useRef(false);
  const picker = useRef<HTMLInputElement>(null);
  const filePicker = useRef<HTMLInputElement>(null);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useLayoutEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(Math.max(el.scrollHeight, 44), 200)}px`;
  }, [draft]);
  async function attach(files: File[]) {
    if (!onImages || reading || sending || !files.length) return;
    if (images.length + files.length > attachmentLimit || files.some(f => !["image/jpeg", "image/png"].includes(f.type) || f.size > 4 * 1024 * 1024)) {
      onError(attachmentError); return;
    }
    setReading(true);
    try {
      const added = await Promise.all(files.map(file => new Promise<DraftImage>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve({ name: file.name, url: String(reader.result) });
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
      })));
      onImages(current => {
        if (current.length + added.length > attachmentLimit) throw new Error(attachmentError);
        return [...current, ...added];
      });
    } catch (error) { if (alive.current) onError(String(error)); }
    finally { if (alive.current) setReading(false); }
  }
  async function attachFiles(files: File[]) {
    if (!onAttachments || reading || sending || !files.length) return;
    if (attachments.length + files.length > 8 || files.some(f => f.size > 10 * 1024 * 1024)) {
      onError("Attach up to 8 files, at most 10 MiB each."); return;
    }
    setReading(true);
    try {
      const added = await Promise.all(files.map(file => new Promise<PromptAttachment>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => {
          const raw = String(reader.result || "");
          const comma = raw.indexOf(",");
          resolve({
            name: file.name,
            mime_type: file.type || "application/octet-stream",
            data_base64: comma >= 0 ? raw.slice(comma + 1) : raw,
          });
        };
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(file);
      })));
      onAttachments(current => [...current, ...added]);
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
        if (!reading && (!(images.length || attachments.length) || (!command && state.status === "ready"))) send();
      }}
    >
      {completion.menu}
      {spelling.panel}
      {clip !== null && <section className="studio-clipboard" aria-label="Clipboard preview">
        <div className="studio-clipboard-head">
          <strong>Clipboard preview</strong>
          <div className="studio-clipboard-actions">
            <button type="button" className="studio-clipboard-insert" onClick={() => { setDraft((latestDraft.current + clip).slice(0, draftLimit)); setClip(null); }}>Insert clipboard text</button>
            <button type="button" className="studio-clipboard-close" onClick={() => setClip(null)}>Close preview</button>
          </div>
        </div>
        <pre>{clip}</pre>
      </section>}
      {images.length > 0 && <div className="studio-image-drafts" aria-label="Attached images">
        {images.map((image, index) => (
          <span key={index} className="studio-image-card">
            <img src={image.url} alt={image.name} />
            <button type="button" className="studio-image-remove" disabled={sending || reading} onClick={() => onImages?.(current => current.filter(item => item !== image))} aria-label={`Remove ${image.name}`}>×</button>
          </span>
        ))}
        {working && <small className="studio-image-note" role="status">Finish or stop the current task to send images.</small>}
      </div>}
      {attachments.length > 0 && <div className="studio-image-drafts" aria-label="Attached files">
        {attachments.map((file, index) => (
          <span key={`${file.name}_${index}`} className="studio-file-chip" data-testid="studio-attached-file">
            <span>{file.name}</span>
            <button type="button" disabled={sending || reading} onClick={() => onAttachments?.(current => current.filter(item => item !== file))} aria-label={`Remove ${file.name}`}>×</button>
          </span>
        ))}
      </div>}
      {!draft && !images.length && suggestion && (
        <button
          type="button"
          className="composer-suggestion-chip"
          aria-label={`Use suggestion: ${suggestion}`}
          title="Click or press Tab to use this suggestion"
          onClick={() => { setDraft(suggestion); textareaRef.current?.focus(); }}
        >
          <span className="composer-suggestion-text">{suggestion}</span>
          <kbd className="composer-suggestion-kbd">Tab</kbd>
        </button>
      )}
      {editing && (
        <div className="chat-edit-note">
          Editing a previous message · sends as a new turn
          <button type="button" onClick={cancelEdit}>
            Cancel
          </button>
        </div>
      )}
      <textarea
        ref={textareaRef}
        {...completion.inputProps}
        {...spelling.inputProps}
        rows={1}
        maxLength={draftLimit}
        aria-label="Message the agent"
        placeholder={
          working && !connectedBody
            ? "Add a follow-up, or steer this task…"
            : `Message ${targetLabel || state.robot_name || "Jaeger"}…`
        }
        value={draft}
        onChange={(e) => setDraft(e.target.value)}
        onPaste={e => {
          const files = Array.from(e.clipboardData.files).filter(file => file.type.startsWith("image/"));
          if (onImages && files.length) { e.preventDefault(); void attach(files); }
        }}
        onKeyDown={(e) => {
          if (e.key === "Tab" && !e.shiftKey && !draft && !images.length && suggestion) {
            e.preventDefault();
            setDraft(suggestion);
            return;
          }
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
            if (!reading && (!(images.length || attachments.length) || (!command && state.status === "ready"))) send();
          }
        }}
      />
      {command && (
        <div className="composer-command-hint">
          Commands run locally · /help lists commands · // sends a literal slash
        </div>
      )}
      {(() => {
        const utilityButtons = (
          <>
            {onImages && (
              <>
                <input ref={picker} hidden type="file" accept="image/png,image/jpeg" multiple onChange={e => { void attach(Array.from(e.target.files || [])); e.target.value = ""; }} />
                <button
                  type="button"
                  className="composer-icon composer-utility"
                  disabled={reading || sending}
                  onClick={() => picker.current?.click()}
                  aria-label="Attach images"
                  title="Attach image (PNG or JPEG)"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <rect x="3" y="3" width="18" height="18" rx="3" />
                    <circle cx="9" cy="9" r="1.5" />
                    <path d="m21 15-4.5-4.5a2 2 0 0 0-2.8 0L6 18" />
                  </svg>
                </button>
                <button
                  type="button"
                  className={`composer-icon composer-utility${clip !== null ? " on" : ""}`}
                  disabled={reading}
                  onClick={() => void previewClipboard()}
                  aria-label="Preview clipboard"
                  title="Preview and paste clipboard text"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <rect x="8" y="2" width="8" height="4" rx="1" />
                    <path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2" />
                  </svg>
                </button>
              </>
            )}
            {onAttachments && (
              <>
                <input
                  ref={filePicker}
                  hidden
                  type="file"
                  multiple
                  data-testid="studio-file-input"
                  onChange={e => { void attachFiles(Array.from(e.target.files || [])); e.target.value = ""; }}
                />
                <button
                  type="button"
                  className="composer-icon composer-utility"
                  disabled={reading || sending}
                  data-testid="studio-attach-file-btn"
                  onClick={() => filePicker.current?.click()}
                  aria-label="Attach files"
                  title="Attach file"
                >
                  <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                    <path d="m21.44 11.05-9.19 9.19a6 6 0 0 1-8.49-8.49l8.57-8.57A4 4 0 1 1 18 8.84l-8.59 8.57a2 2 0 0 1-2.83-2.83l8.49-8.48" />
                  </svg>
                </button>
              </>
            )}
            {togglePredictions && (
              <button
                type="button"
                className={`composer-icon composer-utility${predictions ? " on" : ""}`}
                aria-label="Next-prompt suggestions"
                aria-pressed={predictions}
                title={predictions ? "Next-prompt suggestions on · click to turn off" : "Turn on next-prompt suggestions"}
                onClick={togglePredictions}
              >
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                  <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z" />
                  <path d="M19 16l.8 2.2L22 19l-2.2.8L19 22l-.8-2.2L16 19l2.2-.8L19 16z" />
                </svg>
              </button>
            )}
          </>
        );
        const hasPayload = Boolean(draft.trim() || images.length > 0 || attachments.length > 0);
        const sendDisabled =
          !hasPayload ||
          sending ||
          reading ||
          ((images.length > 0 || attachments.length > 0) && (working || command)) ||
          (connectedBody && working) ||
          commandBusy ||
          (!command && !["ready", "working"].includes(state.status));
        return (
          <div className="composer-footer">
            {settings ? (
              <ChatControls
                settings={settings}
                state={state}
                menu={menu}
                onMenu={setMenu}
                onSaved={onSaved}
                attachmentBudget={draftLimit - draft.length}
                onAttach={(text) => {
                  const next = latestDraft.current + text;
                  if (next.length > draftLimit) return false;
                  latestDraft.current = next;
                  setDraft(next);
                  return true;
                }}
                onPage={onPage}
                leftSlot={utilityButtons}
              />
            ) : utilityButtons}
            <div className="composer-right-group">
              <button
                type="button"
                className={`composer-icon spell-toggle${spelling.enabled ? " on" : ""}`}
                aria-pressed={spelling.enabled}
                aria-label={spelling.enabled ? "Spelling Coach on" : "Spelling Coach off"}
                title={spelling.enabled ? "Spelling Coach on · click to pause" : "Turn on Spelling Coach"}
                onClick={spelling.toggle}
              >ABC</button>
              {settings && (
                <VoiceButtons
                  settings={settings}
                  busy={busy}
                  onError={onError}
                  onText={(text) => {
                    const current = latestDraft.current.trimEnd();
                    const next = current ? `${current} ${text}` : text;
                    if (next.length > draftLimit) {
                      onError("The transcription did not fit. Shorten the draft and try dictating again.");
                      return;
                    }
                    setDraft(next);
                  }}
                  onSaved={onSaved}
                />
              )}
              {working && hasPayload && !command && !connectedBody && !images.length && (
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
              {(!working || hasPayload) && (
                <button
                  type="submit"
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
                  disabled={sendDisabled}
                >
                  {command ? (
                    <span className="composer-send-glyph" aria-hidden="true">↵</span>
                  ) : working ? (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" aria-hidden="true">
                      <path d="M12 5v14M5 12h14" />
                    </svg>
                  ) : (
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                      <path d="M12 19V5" />
                      <path d="m6 11 6-6 6 6" />
                    </svg>
                  )}
                </button>
              )}
              {working && (
                <button
                  type="button"
                  className="composer-stop"
                  aria-label="Stop agent"
                  title="Stop agent and queued work"
                  onClick={stop}
                >
                  <svg width="12" height="12" viewBox="0 0 12 12" fill="currentColor" aria-hidden="true">
                    <rect x="1.5" y="1.5" width="9" height="9" rx="2" />
                  </svg>
                </button>
              )}
            </div>
          </div>
        );
      })()}
    </form>
  );
}
