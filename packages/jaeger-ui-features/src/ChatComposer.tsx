import { useEffect, useRef, useState, type Dispatch, type RefObject, type SetStateAction } from "react";
import { ArrowUp, AudioLines, ChevronDown, FileText, Mic, Plus, ShieldCheck, Square } from "lucide-react";
import { ContextXrayBar } from "@jaeger/ui-kit";
import type { ModelCatalogEntry, ModelRoutingState } from "./pages/ModelsPage";
import { APPROVAL_MODES, type ApprovalModeId, type GatewayRuntimeSnapshot, type ResourceSnapshot } from "./SessionControllersTypes";

export interface ChatComposerProps {
  baseUrl: string;
  dest: string;
  prompt: string;
  setPrompt: Dispatch<SetStateAction<string>>;
  pendingImages: string[];
  setPendingImages: Dispatch<SetStateAction<string[]>>;
  pendingFiles: { name: string; size: number; dataUrl: string }[];
  setPendingFiles: Dispatch<SetStateAction<{ name: string; size: number; dataUrl: string }[]>>;
  composerRef: RefObject<HTMLTextAreaElement | null>;
  sending: boolean;
  historyState: "loading" | "ready" | "reconnecting";
  sendShortcut: string;
  suggested: string;
  acceptSuggestion: () => void;
  voiceEnabled: string;
  stopBusy: boolean;
  onStop: () => Promise<void>;
  onSend: (voiceText?: string, mode?: "auto" | "queue" | "steer") => Promise<boolean>;
  onOpenDroid: () => void;
  models: ModelCatalogEntry[];
  modelName?: string;
  effort: string;
  pickerBusy: boolean;
  pickerError: string;
  loadPicker: () => Promise<void>;
  pickModelOrEffort: (value: string, kind: "model" | "effort") => Promise<boolean>;
  liveReasoning: boolean;
  setLiveReasoning: (v: boolean) => void;
  liveTools: boolean;
  setLiveTools: (v: boolean) => void;
  contextUsage: string;
  estTokens: number;
  resources: ResourceSnapshot;
  health: GatewayRuntimeSnapshot;
  approvalMode: ApprovalModeId;
  approvalModeBusy: boolean;
  approvalModeError: string;
  selectApprovalMode: (mode: ApprovalModeId) => Promise<boolean>;
  dragActive: boolean;
  setDragActive: Dispatch<SetStateAction<boolean>>;
}

function readAsDataUrl(f: File): Promise<string> {
  return new Promise((resolve) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result || ""));
    r.onerror = () => resolve("");
    r.readAsDataURL(f);
  });
}

const MAX_FILE_BYTES = 25 * 1024 * 1024;

export function ChatComposer(props: ChatComposerProps) {
  const {
    dest, prompt, setPrompt, pendingImages, setPendingImages, pendingFiles, setPendingFiles,
    composerRef, sending, historyState, sendShortcut, suggested, acceptSuggestion, voiceEnabled,
    stopBusy, onStop, onSend, onOpenDroid, models, modelName, effort, pickerBusy, pickerError,
    loadPicker, pickModelOrEffort, liveReasoning, setLiveReasoning, liveTools, setLiveTools,
    contextUsage, estTokens, resources, health, approvalMode, approvalModeBusy, approvalModeError,
    selectApprovalMode, dragActive, setDragActive,
  } = props;

  const anyFileInputRef = useRef<HTMLInputElement | null>(null);
  const approvalMenuRef = useRef<HTMLDivElement | null>(null);
  const [approvalMenuOpen, setApprovalMenuOpen] = useState(false);
  const [pickerPage, setPickerPage] = useState<"effort" | "models">("effort");
  const levels = ["low", "medium", "high"];

  useEffect(() => {
    if (!approvalMenuOpen) return;
    const onDown = (event: MouseEvent) => {
      if (approvalMenuRef.current && !approvalMenuRef.current.contains(event.target as Node)) setApprovalMenuOpen(false);
    };
    const onKey = (event: KeyboardEvent) => { if (event.key === "Escape") setApprovalMenuOpen(false); };
    window.addEventListener("mousedown", onDown);
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("mousedown", onDown);
      window.removeEventListener("keydown", onKey);
    };
  }, [approvalMenuOpen]);

  const addImageFiles = async (files: File[]) => {
    const MAX_SIDE = 896;
    const read = async (f: File): Promise<string | null> => {
      if (typeof createImageBitmap === "function") {
        try {
          const bmp = await createImageBitmap(f);
          try {
            const k = Math.min(1, MAX_SIDE / Math.max(bmp.width, bmp.height));
            const c = document.createElement("canvas");
            c.width = Math.max(1, Math.round(bmp.width * k));
            c.height = Math.max(1, Math.round(bmp.height * k));
            const ctx = c.getContext("2d");
            if (ctx) { ctx.drawImage(bmp, 0, 0, c.width, c.height); return c.toDataURL("image/jpeg", 0.85); }
          } finally { bmp.close(); }
        } catch { /* Fall back to raw data URL */ }
      }
      return (await readAsDataUrl(f)) || null;
    };
    const urls = (await Promise.all(files.map(read))).filter((u): u is string => !!u);
    if (urls.length) setPendingImages((prev) => [...prev, ...urls].slice(0, 6));
  };

  const addAnyFiles = async (files: File[]) => {
    const accepted: { name: string; size: number; dataUrl: string }[] = [];
    for (const f of files.slice(0, 6)) {
      if (f.size > MAX_FILE_BYTES) continue;
      const dataUrl = await readAsDataUrl(f);
      if (dataUrl) accepted.push({ name: f.name || "file", size: f.size, dataUrl });
    }
    if (accepted.length) setPendingFiles((prev) => [...prev, ...accepted].slice(0, 6));
  };

  const addMixedFiles = async (files: File[]) => {
    const imgs = files.filter((f) => f.type.startsWith("image/"));
    const rest = files.filter((f) => !f.type.startsWith("image/"));
    if (imgs.length) await addImageFiles(imgs);
    if (rest.length) await addAnyFiles(rest);
  };

  return (
    <form
      className={`jg-composer ${dragActive ? "is-drag-active" : ""}`}
      onSubmit={(e) => {
        e.preventDefault();
        void onSend(undefined, sending ? "queue" : "auto");
      }}
      onDragOver={(e) => {
        if (e.dataTransfer.types.includes("Files")) {
          e.preventDefault();
          if (!dragActive) setDragActive(true);
        }
      }}
      onDragLeave={(e) => { if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setDragActive(false); }}
      onDrop={(e) => {
        setDragActive(false);
        const all = Array.from(e.dataTransfer.files);
        if (all.length) { e.preventDefault(); void addMixedFiles(all); }
      }}
    >
      <input
        ref={anyFileInputRef}
        type="file"
        aria-label="Choose files or images to attach"
        multiple
        hidden
        onChange={(e) => {
          const picked = Array.from(e.target.files ?? []);
          if (picked.length) void addMixedFiles(picked);
          e.target.value = "";
        }}
      />
      {(pendingImages.length > 0 || pendingFiles.length > 0) && (
        <div className="jg-attachments-tray" aria-label="Pending attachments">
          {pendingImages.length > 0 && (
            <div className="jg-pending-images">
              {pendingImages.map((src, i) => (
                <span key={i} className="jg-pending-image">
                  <img src={src} alt={`attachment ${i + 1}`} />
                  <button
                    type="button"
                    className="jg-btn jg-attachment-remove"
                    aria-label={`Remove image attachment ${i + 1}`}
                    title="Remove"
                    onClick={() => setPendingImages((p) => p.filter((_, k) => k !== i))}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}
          {pendingFiles.length > 0 && (
            <div className="jg-pending-files">
              {pendingFiles.map((f, i) => (
                <span key={`${f.name}-${i}`} className="jg-pending-file" title={`${f.name} (${Math.max(1, Math.round(f.size / 1024))} KB)`}>
                  <FileText size={13} aria-hidden="true" />
                  <span className="jg-pending-file-name">{f.name}</span>
                  <span className="jg-pending-file-size">{Math.max(1, Math.round(f.size / 1024))} KB</span>
                  <button
                    type="button"
                    className="jg-attachment-file-remove"
                    aria-label={`Remove file ${f.name}`}
                    title="Remove"
                    onClick={() => setPendingFiles((p) => p.filter((_, k) => k !== i))}
                  >
                    ×
                  </button>
                </span>
              ))}
            </div>
          )}
        </div>
      )}
      <textarea
        rows={dest === "chat" ? 2 : 1}
        aria-describedby={suggested ? "jg-suggestion-hint" : undefined}
        aria-label="Message Jaeger"
        onPaste={(event) => {
          const all = Array.from(event.clipboardData?.files ?? []);
          if (all.length) { event.preventDefault(); void addMixedFiles(all); }
        }}
        onKeyDown={(event) => {
          if (suggested && event.key === "Tab" && !event.shiftKey && !event.nativeEvent.isComposing) {
            event.preventDefault(); acceptSuggestion(); return;
          }
          if (event.nativeEvent.isComposing || event.key !== "Enter" || event.shiftKey) return;
          if (event.altKey) {
            if (sending && (prompt.trim() || pendingImages.length || pendingFiles.length)) {
              event.preventDefault(); void onSend(undefined, "steer");
            }
            return;
          }
          if (sendShortcut !== "Enter" && !event.metaKey && !event.ctrlKey) return;
          event.preventDefault();
          event.currentTarget.form?.requestSubmit();
        }}
        className="jg-input"
        value={prompt}
        ref={composerRef}
        placeholder={
          dragActive ? "Drop files or images to attach…"
            : sending ? "Add a follow-up, drop files, or Alt+Enter to steer…"
              : suggested || "Message Jaeger…"
        }
        onChange={(e) => setPrompt(e.target.value)}
      />
      {suggested && (
        <button type="button" className="jg-accept-prediction" id="jg-suggestion-hint" title="Insert question (Tab)" onClick={acceptSuggestion}>
          Ask this
        </button>
      )}
      <div className="jg-composer-actions">
        <button type="button" className="jg-btn" aria-label="Attach files or images" title="Attach files or images (or paste / drag & drop)"
          onClick={() => anyFileInputRef.current?.click()}>
          <Plus aria-hidden="true" size={22} />
        </button>
        <details className="jg-run-info" onToggle={(e) => { if (e.currentTarget.open) { setPickerPage("effort"); void loadPicker(); } }}
          onKeyDown={(e) => { if (e.key === "Escape") { const el = e.currentTarget; el.open = false; el.querySelector("summary")?.focus(); } }}>
          <summary aria-label={`${modelName || "Model"} · ${effort} — Model and stream settings`}>
            <span>{modelName || "Model"} · <span className="jg-effort-name">{effort}</span></span><ChevronDown size={14} aria-hidden="true" />
          </summary>
          <div className="jg-run-popover jg-model-picker">
            {pickerPage === "effort" ? <>
              <strong className="jg-effort-name">{effort}</strong>
              <button type="button" aria-label="Choose chat model" onClick={() => setPickerPage("models")}>{modelName || "Choose model"} ›</button>
              <input type="range" min="0" max="2" step="1" aria-label="Thinking effort" aria-valuetext={effort}
                value={Math.max(0, levels.indexOf(effort))} disabled={pickerBusy}
                onChange={(e) => void pickModelOrEffort(levels[Number(e.target.value)], "effort")} />
              <div className="jg-effort-labels"><span>Low</span><span>Medium</span><span>High</span></div>
            </> : <>
              <button type="button" onClick={() => setPickerPage("effort")}>‹ Thinking effort</button>
              <div className="jg-model-options" role="group" aria-label="Available models">
                {models.map((m) => (
                  <button key={m.id} type="button" aria-pressed={m.id === modelName} disabled={pickerBusy}
                    onClick={() => { void pickModelOrEffort(m.id, "model").then((ok) => { if (ok) setPickerPage("effort"); }); }}>
                    <span>{m.id}</span>{m.id === modelName && <span aria-hidden="true">✓</span>}
                  </button>
                ))}
              </div>
            </>}
            {pickerError && <p role="alert">{pickerError}</p>}
            <details className="jg-picker-details"><summary>Stream details</summary>
              <div className="jg-live-details" role="group" aria-label="Live stream details">
                <label><input type="checkbox" checked={liveReasoning} onChange={(e) => setLiveReasoning(e.target.checked)} /> Live reasoning</label>
                <label><input type="checkbox" checked={liveTools} onChange={(e) => setLiveTools(e.target.checked)} /> Live tool details</label>
              </div>
              {contextUsage === "on" && <ContextXrayBar usedTokens={estTokens} maxTokens={32768}
                hostTotalGb={resources.host_total_gb} hostAvailableGb={resources.host_available_gb} activeModel={health.model || modelName} />}
            </details>
          </div>
        </details>
        <div className="jg-approval-picker" ref={approvalMenuRef}>
          <button type="button" className={`jg-approval-trigger ${approvalMode === "full_access" ? "is-full-access" : ""}`}
            aria-haspopup="menu" aria-expanded={approvalMenuOpen} aria-label="Approval mode" disabled={approvalModeBusy}
            onClick={() => setApprovalMenuOpen((open) => !open)}>
            <span aria-hidden="true"><ShieldCheck size={17} /></span>
            <span>{(APPROVAL_MODES.find((m) => m.id === approvalMode) ?? APPROVAL_MODES[1]).label}</span>
            <span className="jg-approval-caret" aria-hidden="true">▾</span>
          </button>
          {approvalMenuOpen && (
            <div className="jg-approval-popover" role="menu" aria-label="How should Jaeger actions be approved?">
              <div className="jg-approval-popover-head"><span>How should Jaeger actions be approved?</span></div>
              {APPROVAL_MODES.map((opt) => {
                const selected = approvalMode === opt.id;
                const coreDisabled = health.profile === "core" && opt.id === "full_access";
                return (
                  <button key={opt.id} type="button" role="menuitemradio" aria-checked={selected} disabled={approvalModeBusy || coreDisabled}
                    className={`jg-approval-option ${selected ? "is-selected" : ""} ${opt.id === "full_access" ? "is-warn" : ""}`}
                    onClick={() => void selectApprovalMode(opt.id).then((ok) => { if (ok) setApprovalMenuOpen(false); })}>
                    <span className="jg-approval-option-icon" aria-hidden="true">{opt.icon}</span>
                    <span className="jg-approval-option-copy">
                      <strong>{opt.label}</strong>
                      <small>{coreDisabled ? "Disabled in portable Jaeger Core profile" : opt.description}</small>
                    </span>
                    <span className="jg-approval-option-check" aria-hidden="true">{selected ? "✓" : ""}</span>
                  </button>
                );
              })}
              {approvalModeError && <div className="jg-approval-error" role="alert">{approvalModeError}</div>}
            </div>
          )}
        </div>
        {dest === "chat" && voiceEnabled === "on" && (
          <button type="button" className={prompt || sending || pendingImages.length || pendingFiles.length ? "jg-btn jg-voice-shortcut" : "jg-btn jg-voice-shortcut jg-voice-idle"}
            aria-label="Open Droid voice" title="Open Droid voice" onClick={onOpenDroid}>
            {prompt || sending || pendingImages.length || pendingFiles.length ? <Mic size={19} /> : <AudioLines size={22} />}
          </button>
        )}
        {sending ? (
          <>
            <button type="button" className="jg-btn" disabled={!prompt.trim() || pendingImages.length > 0 || pendingFiles.length > 0 || historyState === "loading"}
              title={pendingImages.length || pendingFiles.length ? "Use Queue to send messages with attachments." : "Inject into Jaeger's active run immediately (Alt+Enter)"}
              onClick={() => void onSend(undefined, "steer")}>
              Steer
            </button>
            <button type="submit" className="jg-btn jg-btn-primary" disabled={(!prompt.trim() && pendingImages.length === 0 && pendingFiles.length === 0) || historyState === "loading"}
              title="Queue to run next after current turn completes (Enter)">
              Queue
            </button>
            <button type="button" className="jg-btn jg-btn-danger" disabled={stopBusy} title="Stop current run cleanly" onClick={() => void onStop()}>
              <Square size={15} fill="currentColor" aria-hidden="true" /><span className="jg-visually-hidden">{stopBusy ? "Stopping…" : "Stop"}</span>
            </button>
          </>
        ) : dest === "chat" && voiceEnabled === "on" && !prompt && !pendingImages.length && !pendingFiles.length ? null : (
          <button type="submit" className="jg-btn jg-btn-primary" disabled={(!prompt.trim() && pendingImages.length === 0 && pendingFiles.length === 0) || historyState !== "ready"}>
            <ArrowUp size={20} aria-hidden="true" /><span className="jg-visually-hidden">Send</span>
          </button>
        )}
      </div>
    </form>
  );
}
export type { ModelRoutingState };
