import { useEffect, useState } from "react";
import { CLIPS, TRIGGERS, type Desk, type MotionRules, type Trigger } from "./behavior";

type Preset = MotionRules & {
  id: string;
  name: string;
  version: 1;
  default_view: "2d" | "3d";
  views: Partial<Record<"2d" | "3d", MotionRules & Record<string, unknown>>>;
  assets?: Record<string, string>;
};

type Presets = { active_id: string | null; can_undo_activation?: boolean; presets: Preset[] };
const EMPTY: MotionRules = {};

async function request<T>(baseUrl: string, path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`${baseUrl}/v1/office/presets${path}`, {
    cache: "no-store",
    signal: AbortSignal.timeout(6000),
    ...init,
  });
  const payload = await response.json();
  if (!response.ok) throw new Error(typeof payload.error === "string" ? payload.error : "Office settings unavailable");
  return payload;
}

const json = (method: "PUT" | "POST", body: unknown): RequestInit => ({
  method,
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});

function shared(preset?: Preset): MotionRules {
  if (!preset) return EMPTY;
  const legacy = preset.views[preset.default_view];
  return {
    motion: preset.motion ?? legacy?.motion,
    agent_motion: preset.agent_motion ?? legacy?.agent_motion,
  };
}

export function useOfficeCustomization(activeId: string | null | undefined, connected: boolean, baseUrl = "") {
  const [data, setData] = useState<Presets | null>(null);
  const [revision, setRevision] = useState(0);
  const [previewId, setPreviewId] = useState<string | null | undefined>(undefined);
  useEffect(() => {
    if (!connected) return;
    let live = true;
    void request<Presets>(baseUrl, "")
      .then((value) => {
        if (live) setData(value);
      })
      .catch(() => {
        /* keep displayed settings */
      });
    return () => {
      live = false;
    };
  }, [activeId, baseUrl, connected, revision]);

  const active = data?.presets.find((preset) => preset.id === data.active_id);
  const preview = data?.presets.find((preset) => preset.id === previewId);
  const previewing = previewId !== undefined;
  const reload = () => setRevision((value) => value + 1);

  async function activate(id: string | null) {
    await request(baseUrl, "/activate", json("POST", { id }));
    setData((value) => value && { ...value, active_id: id });
    setPreviewId(undefined);
    reload();
  }

  async function undoActivation() {
    const { active_id } = await request<{ active_id: string | null }>(baseUrl, "/undo-activation", json("POST", {}));
    setData((value) => value && { ...value, active_id, can_undo_activation: false });
    setPreviewId(undefined);
    reload();
  }

  async function apply(agent: string, trigger: Trigger, clip: string) {
    if (!data) throw new Error("Connect to the Gateway before editing motion rules");
    const { id, ...preset } = active ?? {
      id: `office-${crypto.randomUUID()}`,
      name: "Custom office",
      version: 1 as const,
      default_view: "3d" as const,
      views: { "3d": {} },
    };
    const rules = shared(active);
    const motion = { ...rules.motion };
    const agent_motion = { ...rules.agent_motion };
    const overrides = agent ? { ...agent_motion[agent] } : motion;
    if (clip) overrides[trigger] = clip;
    else delete overrides[trigger];
    if (agent) {
      if (Object.keys(overrides).length) agent_motion[agent] = overrides;
      else delete agent_motion[agent];
    }
    const { preset: saved } = await request<{ preset: Preset }>(
      baseUrl,
      `/${encodeURIComponent(id)}`,
      json("PUT", { ...preset, motion, agent_motion }),
    );
    if (data.active_id !== id) await activate(id);
    setData((value) => value && { ...value, presets: [...value.presets.filter((p) => p.id !== id), saved] });
    reload();
  }

  return {
    rules: shared(previewing ? preview : active),
    data,
    connected,
    previewing,
    previewLabel: preview?.name ?? "Built-in Office",
    setPreviewId,
    apply,
    activate,
    undoActivation,
    reload,
  };
}

export function OfficeMotionEditor({
  desks,
  config,
}: {
  desks: Pick<Desk, "id" | "name">[];
  config: ReturnType<typeof useOfficeCustomization>;
}) {
  const [agent, setAgent] = useState("");
  const [trigger, setTrigger] = useState<Trigger>("working");
  const [edit, setEdit] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [presetId, setPresetId] = useState<string | null>(null);
  const current = (agent ? config.rules.agent_motion?.[agent]?.[trigger] : config.rules.motion?.[trigger]) ?? "";
  const clip = edit ?? current;
  const selectedPreset = presetId ?? config.data?.active_id ?? "";
  const disabled = !config.connected || !config.data || busy;

  async function submit(fn: () => Promise<void>, message: string) {
    setBusy(true);
    setNotice("");
    setError("");
    try {
      await fn();
      setEdit(null);
      setPresetId(null);
      setNotice(message);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Could not save Office settings");
    } finally {
      setBusy(false);
    }
  }

  return (
    <details
      className="lo-motion-editor"
      onToggle={(e) => {
        if (e.currentTarget.open) config.reload();
      }}
    >
      <summary>Customize motion</summary>
      <p>Choose what moves, why it moves, and how. Rules apply in both styles and do not change agent work.</p>
      {Boolean(config.data?.presets.length) && (
        <div className="lo-motion-editor-row">
          <label className="lo-motion">
            Preset
            <select
              value={selectedPreset}
              disabled={disabled}
              onChange={(e) => {
                setPresetId(e.target.value);
                config.setPreviewId(undefined);
              }}
            >
              <option value="">Built-in Office</option>
              {config.data?.presets.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
          <button
            type="button"
            className="lo-btn"
            disabled={disabled || (!config.previewing && selectedPreset === (config.data?.active_id ?? ""))}
            onClick={() => config.setPreviewId(config.previewing ? undefined : selectedPreset || null)}
          >
            {config.previewing ? "Stop preview" : "Preview motion"}
          </button>
          <button
            type="button"
            className="lo-btn"
            disabled={disabled || selectedPreset === (config.data?.active_id ?? "")}
            onClick={() => void submit(() => config.activate(selectedPreset || null), "Office preset selected.")}
          >
            Use preset
          </button>
          {config.data?.can_undo_activation && (
            <button
              type="button"
              className="lo-btn"
              disabled={disabled}
              onClick={() => void submit(config.undoActivation, "Previous Office restored.")}
            >
              Undo activation
            </button>
          )}
        </div>
      )}
      {config.previewing && (
        <p role="status">Previewing motion for {config.previewLabel}. Only this view is affected.</p>
      )}
      <form
        className="lo-motion-editor-row"
        onSubmit={(e) => {
          e.preventDefault();
          void submit(() => config.apply(agent, trigger, clip), "Motion rule saved.");
        }}
      >
        <label className="lo-motion">
          What
          <select
            value={agent}
            disabled={disabled}
            onChange={(e) => {
              setAgent(e.target.value);
              setEdit(null);
            }}
          >
            <option value="">All agents</option>
            {desks.map((desk) => (
              <option key={desk.id} value={desk.id}>
                {desk.name}
              </option>
            ))}
          </select>
        </label>
        <label className="lo-motion">
          Why
          <select
            value={trigger}
            disabled={disabled}
            onChange={(e) => {
              setTrigger(e.target.value as Trigger);
              setEdit(null);
            }}
          >
            {Object.entries(TRIGGERS).map(([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="lo-motion">
          How
          <select value={clip} disabled={disabled} onChange={(e) => setEdit(e.target.value)}>
            <option value="">{agent ? "Use shared motion" : "Use default motion"}</option>
            {clip && !Object.hasOwn(CLIPS, clip) && <option value={clip}>{clip} (unavailable)</option>}
            {Object.entries(CLIPS).map(([id, value]) => (
              <option key={id} value={id}>
                {value.label}
              </option>
            ))}
          </select>
        </label>
        <button className="lo-btn primary" disabled={disabled || config.previewing || clip === current}>
          Save rule
        </button>
      </form>
      {!config.data && <p>Office settings unavailable. Motion rules require the updated Gateway.</p>}
      {notice && <p role="status">{notice}</p>}
      {error && <p role="alert">{error}</p>}
    </details>
  );
}
