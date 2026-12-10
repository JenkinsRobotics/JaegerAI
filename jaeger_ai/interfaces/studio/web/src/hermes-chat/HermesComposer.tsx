import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type ChangeEvent,
  type DragEvent,
  type KeyboardEvent,
} from "react";
import { ArrowUp, ChevronDown, Cloud, Cpu, Paperclip, RefreshCw, Square, X } from "lucide-react";
import type { PromptAttachment } from "@jaeger/ui-protocol";
import {
  groupChatModels,
  isLocalProviderOrModel,
  type ModelResidency,
} from "../chatModelGroups";
import type { Model } from "../types";

interface HermesComposerProps {
  mode: "landing" | "docked";
  placeholder: string;
  draft: string;
  busy: boolean;
  offline: boolean;
  attachments: PromptAttachment[];
  images: Array<{ name: string; url: string }>;
  models: Model[];
  activeModel: string;
  activeProvider: string;
  reasoningEffort: "low" | "medium" | "high";
  onDraftChange: (value: string) => void;
  onAddAttachments: (files: PromptAttachment[]) => void;
  onRemoveAttachment: (index: number) => void;
  onAddImages: (imgs: Array<{ name: string; url: string }>) => void;
  onRemoveImage: (index: number) => void;
  onSelectModel: (modelId: string) => Promise<void> | void;
  onRefreshModels: () => Promise<void> | void;
  onSetReasoningEffort: (effort: "low" | "medium" | "high") => void;
  onSend: (steer?: boolean) => void;
  onStop: () => void;
}

function readFileAsBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error || new Error(`Failed to read ${file.name}`));
    reader.onload = () => {
      const raw = String(reader.result || "");
      const idx = raw.indexOf(",");
      resolve(idx >= 0 ? raw.slice(idx + 1) : raw);
    };
    reader.readAsDataURL(file);
  });
}

function readFileAsDataUrl(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onerror = () => reject(reader.error || new Error(`Failed to read ${file.name}`));
    reader.onload = () => resolve(String(reader.result || ""));
    reader.readAsDataURL(file);
  });
}

export function HermesComposer({
  mode,
  placeholder,
  draft,
  busy,
  offline,
  attachments,
  images,
  models,
  activeModel,
  activeProvider,
  reasoningEffort,
  onDraftChange,
  onAddAttachments,
  onRemoveAttachment,
  onAddImages,
  onRemoveImage,
  onSelectModel,
  onRefreshModels,
  onSetReasoningEffort,
  onSend,
  onStop,
}: HermesComposerProps) {
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const popoverRef = useRef<HTMLDivElement | null>(null);

  const [dragging, setDragging] = useState(false);
  const [modelOpen, setModelOpen] = useState(false);
  const [modelQuery, setModelQuery] = useState("");
  const [modelScope, setModelScope] = useState<"all" | ModelResidency>("all");
  const [switchingModel, setSwitchingModel] = useState(false);
  const [refreshingModels, setRefreshingModels] = useState(false);

  // Auto-resize textarea smoothly without layout thrash.
  useEffect(() => {
    const el = textareaRef.current;
    if (!el) return;
    el.style.height = "auto";
    el.style.height = `${Math.min(220, Math.max(mode === "landing" ? 68 : 48, el.scrollHeight))}px`;
  }, [draft, mode]);

  useEffect(() => {
    if (!modelOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target as Node)) {
        setModelOpen(false);
      }
    };
    const onKeyDown = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") setModelOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [modelOpen]);

  const sections = useMemo(
    () => groupChatModels(models, modelQuery, modelScope, activeModel),
    [models, modelQuery, modelScope, activeModel],
  );

  const isLocal = isLocalProviderOrModel(activeProvider, activeModel);
  const activeLabel = useMemo(() => {
    const clean = (activeModel || "").trim();
    if (!clean) return "Select model";
    return clean.length > 32 ? `${clean.slice(0, 31)}…` : clean;
  }, [activeModel]);

  const ingestFiles = async (fileList: File[]) => {
    if (!fileList.length) return;
    const nextImgs: Array<{ name: string; url: string }> = [];
    const nextFiles: PromptAttachment[] = [];
    for (const file of fileList) {
      if (file.type.startsWith("image/")) {
        const url = await readFileAsDataUrl(file);
        nextImgs.push({ name: file.name, url });
      } else {
        const data_base64 = await readFileAsBase64(file);
        nextFiles.push({
          name: file.name,
          mime_type: file.type || "application/octet-stream",
          data_base64,
        });
      }
    }
    if (nextImgs.length) onAddImages(nextImgs);
    if (nextFiles.length) onAddAttachments(nextFiles);
  };

  const handleFileChange = (e: ChangeEvent<HTMLInputElement>) => {
    const files = Array.from(e.target.files ?? []);
    e.target.value = "";
    void ingestFiles(files);
  };

  const handleDrop = (e: DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragging(false);
    const files = Array.from(e.dataTransfer?.files ?? []);
    void ingestFiles(files);
  };

  const canSubmit = Boolean(draft.trim() || attachments.length || images.length) && !offline;

  const handleKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      if (!canSubmit) return;
      onSend(busy);
    }
  };

  const handlePickModel = async (id: string) => {
    setSwitchingModel(true);
    try {
      await onSelectModel(id);
      setModelOpen(false);
    } finally {
      setSwitchingModel(false);
    }
  };

  const handleRefresh = async () => {
    setRefreshingModels(true);
    try {
      await onRefreshModels();
    } finally {
      setRefreshingModels(false);
    }
  };

  return (
    <div className={mode === "docked" ? "hc-composer-dock" : undefined} style={mode === "landing" ? { width: "100%", maxWidth: 780 } : undefined}>
      <div
        className="hc-composer-card"
        data-dragging={dragging ? "true" : "false"}
        onDragOver={(e) => {
          e.preventDefault();
          setDragging(true);
        }}
        onDragLeave={() => setDragging(false)}
        onDrop={handleDrop}
      >
        {(attachments.length > 0 || images.length > 0) && (
          <div className="hc-attachment-strip">
            {images.map((img, i) => (
              <span key={`img_${i}_${img.name}`} className="hc-file-pill">
                <img
                  src={img.url}
                  alt={img.name}
                  style={{ width: 16, height: 16, borderRadius: 3, objectFit: "cover" }}
                />
                <span>{img.name}</span>
                <button type="button" aria-label={`Remove ${img.name}`} onClick={() => onRemoveImage(i)}>
                  <X size={11} />
                </button>
              </span>
            ))}
            {attachments.map((file, i) => (
              <span key={`att_${i}_${file.name}`} className="hc-file-pill">
                <Paperclip size={11} />
                <span>{file.name}</span>
                <button type="button" aria-label={`Remove ${file.name}`} onClick={() => onRemoveAttachment(i)}>
                  <X size={11} />
                </button>
              </span>
            ))}
          </div>
        )}

        <textarea
          ref={textareaRef}
          className="hc-textarea"
          rows={mode === "landing" ? 2 : 1}
          placeholder={offline ? "Gateway offline — reconnecting…" : placeholder}
          aria-label="Message Jaeger"
          value={draft}
          onChange={(e) => onDraftChange(e.target.value)}
          onKeyDown={handleKeyDown}
        />

        <div className="hc-composer-foot">
          <div className="hc-composer-left">
            <input
              ref={fileInputRef}
              type="file"
              multiple
              hidden
              onChange={handleFileChange}
            />
            <button
              type="button"
              className="hc-icon-btn"
              title="Attach files or images"
              aria-label="Attach files or images"
              onClick={() => fileInputRef.current?.click()}
            >
              <Paperclip size={14} />
            </button>

            <div style={{ position: "relative" }} ref={popoverRef}>
              <button
                type="button"
                className="hc-select-pill"
                aria-haspopup="dialog"
                aria-expanded={modelOpen}
                onClick={() => setModelOpen((open) => !open)}
                title={activeModel || "Choose model"}
              >
                {isLocal ? <Cpu size={13} /> : <Cloud size={13} />}
                <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                  {activeLabel}
                </span>
                <span className="hc-local-tag" style={isLocal ? undefined : { background: "rgba(91,140,255,0.16)", color: "#8fb3ff" }}>
                  {isLocal ? "Local" : "Cloud"}
                </span>
                <ChevronDown size={12} />
              </button>

              {modelOpen && (
                <div className="hc-model-popover" role="dialog" aria-label="Select provider and model">
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: 6 }}>
                    <strong style={{ fontSize: 12.5 }}>Models by provider</strong>
                    <button
                      type="button"
                      className="hc-icon-btn"
                      title="Refresh provider models"
                      aria-label="Refresh provider models"
                      disabled={refreshingModels}
                      onClick={() => void handleRefresh()}
                    >
                      <RefreshCw size={13} />
                    </button>
                  </div>

                  <input
                    type="search"
                    className="hc-search-input"
                    placeholder="Filter local or cloud models…"
                    aria-label="Filter models"
                    value={modelQuery}
                    onChange={(e) => setModelQuery(e.target.value)}
                  />

                  <div style={{ display: "flex", gap: 4 }}>
                    {(["all", "local", "cloud"] as const).map((scope) => (
                      <button
                        key={scope}
                        type="button"
                        className="hc-pill-toggle"
                        aria-pressed={modelScope === scope}
                        onClick={() => setModelScope(scope)}
                      >
                        {scope === "all" ? "All" : scope === "local" ? "Local" : "Cloud"}
                      </button>
                    ))}
                  </div>

                  <div className="hc-model-popover-list">
                    {sections.length > 0 ? (
                      sections.map((section) => (
                        <div key={section.residency}>
                          <div className="hc-section-label" style={{ paddingLeft: 2 }}>
                            <span>{section.title}</span>
                            <span>{section.count}</span>
                          </div>
                          {section.groups.map((group) => (
                            <div key={`${section.residency}_${group.providerKey}`} style={{ marginBottom: 6 }}>
                              <div
                                style={{
                                  fontSize: 11,
                                  color: "var(--hc-text-muted)",
                                  padding: "2px 6px",
                                  fontWeight: 550,
                                }}
                              >
                                {group.providerLabel}
                              </div>
                              {group.models.map((m) => {
                                const selected = m.id === activeModel;
                                return (
                                  <button
                                    key={m.id}
                                    type="button"
                                    className="hc-model-item"
                                    disabled={switchingModel}
                                    aria-pressed={selected}
                                    onClick={() => void handlePickModel(m.id)}
                                  >
                                    <span style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                                      {m.label || m.id}
                                    </span>
                                    <span style={{ fontSize: 10.5, color: "var(--hc-text-dim)", flexShrink: 0 }}>
                                      {selected ? "Active" : group.residency === "local" ? "Local" : "Cloud"}
                                    </span>
                                  </button>
                                );
                              })}
                            </div>
                          ))}
                        </div>
                      ))
                    ) : (
                      <div style={{ padding: 10, fontSize: 12, color: "var(--hc-text-dim)" }}>
                        No matching chat models found.
                      </div>
                    )}
                  </div>
                </div>
              )}
            </div>

            <select
              className="hc-select-pill"
              aria-label="Reasoning effort"
              value={reasoningEffort}
              onChange={(e) => onSetReasoningEffort(e.target.value as "low" | "medium" | "high")}
              style={{ paddingRight: 8 }}
            >
              <option value="low">Low effort</option>
              <option value="medium">Med effort</option>
              <option value="high">High effort</option>
            </select>
          </div>

          <div className="hc-composer-right">
            {busy && (
              <button
                type="button"
                className="hc-stop-btn"
                onClick={onStop}
                title="Stop active generation"
              >
                <Square size={11} style={{ marginRight: 4, verticalAlign: "-1px" }} />
                Stop
              </button>
            )}
            <button
              type="button"
              className="hc-send-btn"
              disabled={!canSubmit}
              onClick={() => onSend(busy)}
              title={busy ? "Steer active turn" : "Send message"}
            >
              <span>{busy ? "Steer" : "Send"}</span>
              <ArrowUp size={13} />
            </button>
          </div>
        </div>
      </div>
    </div>
  );
}
