import { useCallback, useEffect, useRef, useState } from "react";
import { Cloud, Cpu, FileSpreadsheet, FileText, Globe, Image, Paperclip, Presentation, Shapes, Sparkles, Telescope } from "lucide-react";
import { experiencePost, resolveComposerCapabilities, type ComposerCapability } from "./liveStageCapabilities";

type RoutingSummary = {
  reasoning_effort?: string;
  routing_mode?: string;
  primary?: string;
  fallback?: string;
  jev_local_model?: string;
  jev_cloud_model?: string;
};

type ModelsPayload = {
  active?: string;
  jev_active?: boolean;
  models?: { id: string; provider?: string; is_cloud?: boolean }[];
  routing?: RoutingSummary;
};

type Policy = { id: string; label: string; description: string; disabled?: boolean };

const EFFORTS = ["low", "medium", "high"];
const CAPABILITY_ICONS = {
  image: Image,
  web: Globe,
  research: Telescope,
  documents: FileText,
  pdf: FileText,
  spreadsheets: FileSpreadsheet,
  presentations: Presentation,
  templates: Shapes,
};

function isCloudModel(id?: string, list?: ModelsPayload["models"]): boolean {
  const raw = (id || "").trim();
  if (!raw) return false;
  const hit = list?.find((m) => m.id === raw);
  if (hit && typeof hit.is_cloud === "boolean") return hit.is_cloud;
  if (hit?.provider && /cloud|openai|anthropic|gemini|openrouter/i.test(hit.provider)) return true;
  return /(:cloud|-cloud)$/i.test(raw) || /^(openai|anthropic|gemini|openrouter)\//i.test(raw);
}

function modelLabel(id: string) {
  return id.replace(/(:cloud|-cloud)$/i, "").split("/").pop() || id;
}

export type LiveStageComposerProps = {
  name: string;
  experienceBase: string;
  apiBase: string;
  busy: boolean;
  topicPending: boolean;
  mic: boolean;
  onSend: (text: string, images: string[]) => Promise<void>;
  onStop: () => void;
  onMic: () => void;
  voiceRecordError?: string;
};

export function LiveStageComposer({
  name,
  experienceBase,
  apiBase,
  busy,
  topicPending,
  mic,
  onSend,
  onStop,
  onMic,
  voiceRecordError,
}: LiveStageComposerProps) {
  const [draft, setDraft] = useState("");
  const [menu, setMenu] = useState("");
  const [models, setModels] = useState<ModelsPayload>({});
  const [mode, setMode] = useState("");
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [policyError, setPolicyError] = useState("");
  const [error, setError] = useState("");
  const [ctrlBusy, setCtrlBusy] = useState(false);
  const [capabilities, setCapabilities] = useState(() => resolveComposerCapabilities([], []));
  const [capability, setCapability] = useState<ComposerCapability | null>(null);
  const [capabilityNote, setCapabilityNote] = useState("");
  const [pendingPics, setPendingPics] = useState<string[]>([]);
  const [spellCoachOn, setSpellCoachOn] = useState(() => {
    try {
      return localStorage.getItem("jaeger.webui.spellcoach") !== "0";
    } catch {
      return true;
    }
  });
  const [sendError, setSendError] = useState("");
  const root = useRef<HTMLDivElement>(null);
  const pickFile = useRef<HTMLInputElement>(null);
  const pickPhoto = useRef<HTMLInputElement>(null);
  const policyVersion = useRef(0);

  const loadModels = useCallback(() => {
    let alive = true;
    experiencePost<ModelsPayload>(experienceBase, "composer/models", {})
      .then((data) => {
        if (alive) setModels(data);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [experienceBase]);

  useEffect(() => {
    const cancel = loadModels();
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") loadModels();
    }, 15_000);
    return () => {
      cancel();
      window.clearInterval(timer);
    };
  }, [loadModels, menu === "effort" || menu === "models"]);

  useEffect(() => {
    const ver = ++policyVersion.current;
    experiencePost<{ autonomy_mode?: string; modes?: Policy[] }>(experienceBase, "composer/permissions", {})
      .then((data) => {
        if (ver !== policyVersion.current) return;
        setMode(data.autonomy_mode || "");
        setPolicies(data.modes || []);
        setPolicyError("");
      })
      .catch(() => {
        if (ver === policyVersion.current) setPolicyError("Could not read the Gateway approval policy.");
      });
    return () => {
      policyVersion.current++;
    };
  }, [experienceBase, menu === "permissions"]);

  useEffect(() => {
    if (menu !== "add") return;
    const ctrl = new AbortController();
    const load = async (key: "tools" | "skills") => {
      const r = await fetch(`${apiBase}/v1/${key}`, { signal: ctrl.signal });
      if (!r.ok) throw new Error(key);
      const rows = (await r.json())[key];
      if (!Array.isArray(rows)) throw new Error(key);
      return rows;
    };
    setCapabilities(resolveComposerCapabilities([], []));
    setCapabilityNote("Checking registered workflows…");
    void Promise.allSettled([load("tools"), load("skills")]).then(([tools, skills]) => {
      if (ctrl.signal.aborted) return;
      setCapabilities(
        resolveComposerCapabilities(
          tools.status === "fulfilled" ? tools.value : [],
          skills.status === "fulfilled" ? skills.value : [],
        ),
      );
      setCapabilityNote(
        tools.status === "rejected" || skills.status === "rejected" ? "Some capabilities could not be checked." : "",
      );
    });
    return () => ctrl.abort();
  }, [apiBase, menu]);

  useEffect(() => {
    if (!menu) return;
    const outside = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setMenu("");
    };
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        root.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]')?.focus();
        setMenu("");
      }
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [menu]);

  async function saveControl(action: string, value: string) {
    setCtrlBusy(true);
    setError("");
    try {
      const data = await experiencePost<Record<string, unknown>>(experienceBase, `composer/${action}`, { value });
      if (action === "permission") {
        policyVersion.current++;
        if (data.ok !== true || data.autonomy_mode !== value) {
          throw new Error(String(data.error || "The Gateway did not save that policy."));
        }
        setMode(String(data.autonomy_mode));
        setPolicies((data.modes as Policy[]) || []);
        setPolicyError("");
      } else {
        setModels((prev) => ({ ...prev, ...(data as ModelsPayload) }));
      }
      if (action !== "effort") setMenu("");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setCtrlBusy(false);
    }
  }

  function addFiles(files: FileList | File[] | null) {
    Array.from(files ?? []).forEach((f) => {
      if (f.type.startsWith("image/")) {
        const reader = new FileReader();
        reader.onload = () => {
          if (typeof reader.result === "string") setPendingPics((prev) => [...prev, reader.result as string]);
        };
        reader.readAsDataURL(f);
      } else {
        void f.text().then((txt) => {
          setDraft((d) => `${d}${d ? "\n\n" : ""}${f.name}:\n${txt.slice(0, 20000)}`);
        });
      }
    });
  }

  async function submit() {
    const trimmed = draft.trim();
    if ((!trimmed && !pendingPics.length) || topicPending) return;
    setSendError("");
    const outgoing =
      capability?.instruction && !/^\//.test(trimmed)
        ? `${capability.instruction}\n\n${trimmed || "Use the attached image as input."}`
        : trimmed;
    try {
      await onSend(outgoing, pendingPics);
      setDraft("");
      setPendingPics([]);
      setCapability(null);
    } catch (e) {
      setSendError((e as Error).message);
    }
  }

  const routing = models.routing;
  const activeId = models.active || routing?.primary || "";
  const isAuto = routing?.routing_mode === "jev" || Boolean(models.jev_active);
  const cloud = isCloudModel(activeId, models.models);
  const runtimeBadge = isAuto ? "Auto" : cloud ? "Cloud" : "Local";
  const selectedPolicy = policies.find((p) => p.id === mode);

  return (
    <div className="composer-wrap">
      {sendError && <div role="alert">{sendError}</div>}
      {voiceRecordError && <div role="alert">{voiceRecordError}</div>}
      <div className="composer">
        <textarea
          rows={1}
          value={draft}
          aria-label={`Message ${name}`}
          placeholder={`Message ${name}…`}
          spellCheck={spellCoachOn}
          onChange={(e) => setDraft(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              void submit();
            }
          }}
        />
        {capability && (
          <button
            type="button"
            className="compose-capability-badge"
            aria-label={`Remove ${capability.label}`}
            onClick={() => setCapability(null)}
          >
            {capability.label} ×
          </button>
        )}
        <div className="composer-row">
          <input ref={pickPhoto} hidden type="file" accept="image/*" multiple onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />
          <input ref={pickFile} hidden type="file" multiple onChange={(e) => { addFiles(e.target.files); e.target.value = ""; }} />

          <div className="compose-controls" ref={root}>
            <button
              type="button"
              className="compose-icon"
              aria-label="Add attachment or choose capability"
              aria-expanded={menu === "add"}
              onClick={() => setMenu(menu === "add" ? "" : "add")}
            >
              ＋
            </button>
            <button
              type="button"
              className="compose-icon approval"
              data-mode={mode}
              title={selectedPolicy?.label || "Approval settings"}
              aria-label={selectedPolicy ? `Approval settings: ${selectedPolicy.label}` : "Approval settings"}
              aria-expanded={menu === "permissions"}
              onClick={() => setMenu(menu === "permissions" ? "" : "permissions")}
            >
              <span>✓</span>
              {selectedPolicy && <span className="compose-approval-label" aria-hidden="true">{selectedPolicy.label}</span>}
            </button>
            <button
              type="button"
              className="compose-model"
              aria-expanded={menu === "effort" || menu === "models"}
              onClick={() => setMenu(menu === "models" || menu === "effort" ? "" : "effort")}
            >
              <span className={`compose-runtime-badge is-${runtimeBadge.toLowerCase()}`}>
                <span aria-hidden="true">{isAuto ? <Sparkles size={11} /> : cloud ? <Cloud size={11} /> : <Cpu size={11} />}</span>
                {runtimeBadge}
              </span>
              <span className="compose-model-name">{modelLabel(activeId || "Choose model")}</span>
              {routing?.reasoning_effort && <em>· {routing.reasoning_effort}</em>}
            </button>

            {menu && (
              <div className={`compose-pop menu-${menu}`}>
                {menu === "add" && (
                  <div role="group" aria-label="Attachments and capabilities" className="compose-capabilities">
                    <button type="button" onClick={() => { pickFile.current?.click(); setMenu(""); }}>
                      <Paperclip size={14} /><span>Add photos &amp; files</span>
                    </button>
                    {capabilities.map((cap) => {
                      const Icon = CAPABILITY_ICONS[cap.id as keyof typeof CAPABILITY_ICONS];
                      return (
                        <button
                          key={cap.id}
                          type="button"
                          disabled={!cap.instruction}
                          onClick={() => {
                            setMenu("");
                            setCapability(cap);
                          }}
                        >
                          <Icon size={14} />
                          <span>{cap.label}</span>
                        </button>
                      );
                    })}
                    <button type="button" onClick={() => { pickPhoto.current?.click(); setMenu(""); }}>
                      <Image size={14} /><span>Photo / Camera</span>
                    </button>
                    {capabilityNote && <small role="status">{capabilityNote}</small>}
                  </div>
                )}

                {menu === "permissions" && (
                  <div role="group" aria-label="Approval policy">
                    {policies.map((policy) => (
                      <button
                        key={policy.id}
                        type="button"
                        title={policy.description}
                        aria-pressed={mode === policy.id}
                        disabled={ctrlBusy || policy.disabled}
                        onClick={() => void saveControl("permission", policy.id)}
                      >
                        <span>{policy.label}</span>
                        <span aria-hidden="true">{mode === policy.id ? "✓" : ""}</span>
                      </button>
                    ))}
                    {policyError && <small role="alert">{policyError}</small>}
                  </div>
                )}

                {menu === "effort" && (
                  <>
                    <button type="button" className="model-drill" onClick={() => setMenu("models")}>
                      <span>{modelLabel(activeId || "Choose model")} ({cloud ? "Cloud" : "Local"})</span> ›
                    </button>
                    <label className="compose-effort-wrap">
                      <span>Thinking effort: <strong>{routing?.reasoning_effort || "medium"}</strong></span>
                      <input
                        type="range"
                        aria-label="Thinking effort"
                        aria-valuetext={routing?.reasoning_effort || "medium"}
                        min={0}
                        max={2}
                        step={1}
                        disabled={ctrlBusy}
                        value={Math.max(0, EFFORTS.indexOf(routing?.reasoning_effort || "medium"))}
                        onChange={(e) => void saveControl("effort", EFFORTS[Number(e.target.value)])}
                      />
                    </label>
                  </>
                )}

                {menu === "models" && (
                  <>
                    <strong>Choose model</strong>
                    {models.models?.length ? (
                      models.models.map((m) => (
                        <button
                          key={m.id}
                          type="button"
                          disabled={ctrlBusy}
                          aria-pressed={m.id === activeId}
                          onClick={() => void saveControl("model", m.id)}
                        >
                          <span>{modelLabel(m.id)}</span>
                        </button>
                      ))
                    ) : (
                      <span>Models unavailable</span>
                    )}
                  </>
                )}
                {error && <span role="alert">{error}</span>}
              </div>
            )}
          </div>

          <button
            type="button"
            className={`spell-toggle${spellCoachOn ? " on" : ""}`}
            aria-pressed={spellCoachOn}
            aria-label={spellCoachOn ? "Spelling Coach on" : "Spelling Coach off"}
            onClick={() => {
              const next = !spellCoachOn;
              setSpellCoachOn(next);
              try {
                localStorage.setItem("jaeger.webui.spellcoach", next ? "1" : "0");
              } catch {
                /* ignore */
              }
            }}
          >
            ABC
          </button>

          {mic ? (
            <button type="button" className="send voice recording" aria-label="Finish recording and send" onClick={onMic}>
              ■
            </button>
          ) : busy ? (
            <button type="button" className="send stop" aria-label="Stop response" onClick={onStop}>
              ■
            </button>
          ) : draft.trim() || pendingPics.length > 0 ? (
            <button type="button" className="send" aria-label="Send message" disabled={topicPending} onClick={() => void submit()}>
              ↑
            </button>
          ) : (
            <button
              type="button"
              className="send voice"
              aria-label="Record voice message"
              title="Record voice message"
              disabled={topicPending}
              onClick={onMic}
            >
              Mic
            </button>
          )}
        </div>
      </div>
    </div>
  );
}
