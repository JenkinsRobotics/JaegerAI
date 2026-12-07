import { useCallback, useEffect, useState } from "react";
import {
  Activity,
  Bot,
  Download,
  FolderPlus,
  HeartPulse,
  Laptop,
  Play,
  RefreshCw,
  RotateCcw,
  ShieldAlert,
  Sparkles,
  Trash2,
  UserRound,
  Wrench,
} from "lucide-react";
import { ActivityHistory } from "./ActivityHistory";
import { Row, Switch } from "./BrowserSettings";
import { GatewayDetails } from "./ConnectedSettings";
import { Card } from "./PersonalSettings";

async function apiJson<T = Record<string, unknown>>(
  url: string,
  options?: RequestInit,
): Promise<{ ok: boolean; status: number; data: T }> {
  const res = await fetch(url, {
    cache: "no-store",
    headers: options?.body ? { "Content-Type": "application/json", ...options.headers } : options?.headers,
    ...options,
  });
  let data: unknown = {};
  try {
    data = await res.json();
  } catch {
    data = {};
  }
  return { ok: res.ok, status: res.status, data: data as T };
}

/* ── 1. Profile & Identity (/v1/identity) ────────────────────────────────── */

interface IdentityPayload {
  owner_name?: string;
  ai_name?: string;
  unit_id?: string;
  personality?: string;
  mission?: string;
  voice_id?: string;
}

const PROFILE_SECTIONS = ["goals", "values", "preferences", "routines", "constraints", "skills", "interests", "decision_patterns", "support"] as const;
type ProfileEntry = {
  key: string; category: string; value: string; status: "reported" | "confirmed";
  use_in_chat?: boolean; source?: { message_id?: number };
};
type OwnerProfileResponse = {
  profile?: { learning: boolean; entries: ProfileEntry[] };
  forecast?: { sample_size: number; minimum_sample_size: number; budget_units: number;
    recommended_preparation: string | null;
    branches: Array<{ outcome: string; probability: number | null; fallback: string; cost_units: number }> };
  error?: string;
};
const emptyProfileEntry = (): ProfileEntry => ({ key: "", category: "preferences", value: "", status: "confirmed", use_in_chat: false });

function OwnerModelSettings({ baseUrl }: { baseUrl: string }) {
  const url = `${baseUrl}/v1/identity/owner-profile`;
  const [saved, setSaved] = useState<OwnerProfileResponse>({});
  const [draft, setDraft] = useState<ProfileEntry>(emptyProfileEntry);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [confirmReset, setConfirmReset] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setSaved({});
    setDraft(emptyProfileEntry());
    setMessage("");
    apiJson<OwnerProfileResponse>(url, { signal: controller.signal }).then(r => {
      if (!controller.signal.aborted) {
        if (r.ok) setSaved(r.data);
        else setMessage(r.data.error || "Owner profile unavailable.");
      }
    }).catch(() => { if (!controller.signal.aborted) setMessage("Owner profile unavailable."); });
    return () => controller.abort();
  }, [url]);

  async function update(options: RequestInit, success: string, query = "", clearDraft = true) {
    if (busy) return;
    setBusy(true);
    setMessage("");
    try {
      const r = await apiJson<OwnerProfileResponse>(url + query, options);
      if (!r.ok) setMessage(r.data.error || "Profile change was not saved.");
      else {
        setSaved(r.data);
        setMessage(success);
        if (clearDraft) setDraft(emptyProfileEntry());
        setConfirmReset(false);
      }
    } catch {
      setMessage("Profile change was not saved.");
    } finally {
      setBusy(false);
    }
  }

  if (!saved.profile) return <Card title="Owner profile"><p role="status">{message || "Loading owner profile…"}</p></Card>;
  return <>
    <Card title="Owner profile">
      <Row title="Learn from Main Chat" description="Locally save clear first-person statements for you to review. Reported entries are not sent to a model.">
        <input type="checkbox" aria-label="Learn from Main Chat" checked={saved.profile.learning} disabled={busy} onChange={e => {
          const learning = e.target.checked;
          void update({ method: "PUT", body: JSON.stringify({ learning }) }, learning ? "Chat learning enabled." : "Chat learning paused.", "", false);
        }} />
      </Row>
      {saved.profile.entries.map(entry => <div className="jg-browser-row" key={entry.key}>
        <span style={{ overflowWrap: "anywhere" }}>
          <strong>{entry.category.replaceAll("_", " ")} · {entry.status}</strong><br />{entry.value}
          {entry.source?.message_id ? <> · Chat message {entry.source.message_id}</> : null}
          {entry.use_in_chat ? <> · Shared with Main Chat model</> : null}
        </span>
        <div className="jg-actions">
          <button type="button" className="jg-btn" onClick={() => setDraft(entry)}>{entry.status === "reported" ? "Review" : "Edit"}</button>
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void update(
            { method: "DELETE" }, "Entry removed from the profile.", `?key=${encodeURIComponent(entry.key)}`,
          )}>Remove</button>
        </div>
      </div>)}
      <form onSubmit={e => { e.preventDefault(); void update({ method: "PUT", body: JSON.stringify({
        key: draft.key, category: draft.category, value: draft.value, use_in_chat: !!draft.use_in_chat,
      }) }, "Profile entry confirmed."); }}>
        <Row title="Entry key" description="Use a short name such as review-style. Saving an existing key replaces that entry.">
          <input className="jg-input" aria-label="Profile entry key" required pattern="[a-z0-9][a-z0-9_-]{0,63}" value={draft.key} onChange={e => setDraft({ ...draft, key: e.target.value })} />
        </Row>
        <Row title="Category" description={null}>
          <select className="jg-input" aria-label="Profile category" value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}>
            {PROFILE_SECTIONS.map(section => <option key={section} value={section}>{section.replaceAll("_", " ")}</option>)}
          </select>
        </Row>
        <Row title="Profile entry" description={null}>
          <textarea className="jg-input" rows={2} aria-label="Profile entry" required maxLength={1500} value={draft.value} onChange={e => setDraft({ ...draft, value: e.target.value })} />
        </Row>
        <Row title="Share this entry with Main Chat" description="Off by default. Turning it on sends it with the prompt to the selected model, which may be a cloud provider.">
          <input type="checkbox" aria-label="Share this entry with Main Chat" checked={!!draft.use_in_chat} onChange={e => setDraft({ ...draft, use_in_chat: e.target.checked })} />
        </Row>
        <div className="jg-browser-row">
          <span role="status">{message}</span>
          <button type="submit" className="jg-btn jg-btn-primary" disabled={busy}>Save confirmed entry</button>
        </div>
      </form>
      <div className="jg-browser-row">
        <span>Removing profile entries does not delete the original chat or plan history.</span>
        {confirmReset ? <>
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void update({ method: "DELETE" }, "Profile cleared and chat learning turned off.", "?all=true")}>Confirm clear profile</button>
          <button type="button" className="jg-btn" onClick={() => setConfirmReset(false)}>Keep profile</button>
        </> : <button type="button" className="jg-btn" disabled={busy || (!saved.profile.entries.length && !saved.profile.learning)} onClick={() => setConfirmReset(true)}>Clear profile</button>}
      </div>
    </Card>
    {saved.forecast && <Card title="Plan decision forecast">
      <p className="jg-muted">First decision within 24 hours on an inferred work plan. {saved.forecast.sample_size} completed review windows.</p>
      {saved.forecast.sample_size < saved.forecast.minimum_sample_size && <p>Showing alternatives only until there are {saved.forecast.minimum_sample_size} completed windows.</p>}
      {saved.forecast.branches.map(branch => <Row key={branch.outcome} title={branch.outcome.replaceAll("_", " ")} description={branch.fallback}>
        <span>{branch.probability == null ? "Not enough evidence" : `${Math.round(branch.probability * 100)}% estimated`}</span>
      </Row>)}
      <p>Preparation budget {saved.forecast.budget_units} · {saved.forecast.recommended_preparation
        ? `Favor preparing for ${saved.forecast.recommended_preparation.replaceAll("_", " ")} now. Nothing was queued.`
        : "No speculative work recommended."}</p>
    </Card>}
  </>;
}

export function ProfileIdentitySettings({ baseUrl }: { baseUrl: string }) {
  const [ownerName, setOwnerName] = useState("");
  const [aiName, setAiName] = useState("");
  const [unitId, setUnitId] = useState("");
  const [personality, setPersonality] = useState("");
  const [mission, setMission] = useState("");
  const [voiceId, setVoiceId] = useState("");
  const [compiled, setCompiled] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  const load = useCallback(async () => {
    const r = await apiJson<{ ok?: boolean; identity?: IdentityPayload; compiled_prompt?: string }>(
      `${baseUrl}/v1/identity`,
    );
    if (r.ok && r.data.identity) {
      const id = r.data.identity;
      setOwnerName(id.owner_name ?? "");
      setAiName(id.ai_name ?? "");
      setUnitId(id.unit_id ?? "");
      setPersonality(id.personality ?? "");
      setMission(id.mission ?? "");
      setVoiceId(id.voice_id ?? "");
      setCompiled(r.data.compiled_prompt ?? "");
    }
  }, [baseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const save = async () => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; error?: string }>(`${baseUrl}/v1/identity`, {
        method: "PUT",
        body: JSON.stringify({
          owner_name: ownerName.trim(),
          ai_name: aiName.trim(),
          unit_id: unitId.trim(),
          personality: personality.trim(),
          mission: mission.trim(),
          voice_id: voiceId.trim(),
        }),
      });
      if (!r.ok) {
        setStatus(r.data.error || "Could not save identity.");
      } else {
        setStatus("Saved to ~/.jaeger/identity.json (local only, never committed to git).");
        await load();
      }
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Profile &amp; Identity</h1>
        <p>User-owned identity stored locally at <code>~/.jaeger/identity.json</code>. Shapes Jaeger&apos;s system prompt across chat and autonomy.</p>
      </header>

      <Card title="Owner &amp; Default Assistant Identity">
        <Row title="Your name" description="How your assistant addresses you in conversations and briefings.">
          <input className="jg-input" aria-label="Owner name" value={ownerName} onChange={(e) => setOwnerName(e.target.value)} />
        </Row>
        <Row title="Default assistant name" description="Personalize your default bot's name (defaults to Jaeger on the JaegerAI platform). Separate from optional Characters — renames your assistant across chat, briefings, and memory without creating a character mask.">
          <input className="jg-input" aria-label="AI name" placeholder="Jaeger" value={aiName} onChange={(e) => setAiName(e.target.value)} />
        </Row>
        <Row title="Model / Unit ID" description="Optional hardware or unit designation displayed alongside your assistant's name in Main Dispatch Chat (e.g. JP-02).">
          <input className="jg-input" aria-label="Unit ID" placeholder="Optional unit designation" value={unitId} onChange={(e) => setUnitId(e.target.value)} />
        </Row>
        <Row title="Default voice ID" description="Kokoro / TTS voice identifier (e.g. af_heart, am_adam).">
          <input className="jg-input" aria-label="Voice ID" value={voiceId} onChange={(e) => setVoiceId(e.target.value)} />
        </Row>
        <div className="jg-browser-row" style={{ flexDirection: "column", alignItems: "stretch", gap: 8 }}>
          <strong>Personality</strong>
          <textarea className="jg-input" rows={2} aria-label="Personality" value={personality} onChange={(e) => setPersonality(e.target.value)} />
        </div>
        <div className="jg-browser-row" style={{ flexDirection: "column", alignItems: "stretch", gap: 8 }}>
          <strong>Mission &amp; Standing Context</strong>
          <textarea className="jg-input" rows={3} aria-label="Mission" value={mission} onChange={(e) => setMission(e.target.value)} />
        </div>
        <div className="jg-browser-row">
          <span className="jg-muted">{status || "Changes apply on the next turn."}</span>
          <button type="button" className="jg-btn jg-btn-primary" disabled={busy} onClick={() => void save()}>
            <UserRound size={14} aria-hidden="true" /> {busy ? "Saving…" : "Save Identity"}
          </button>
        </div>
      </Card>

      <OwnerModelSettings baseUrl={baseUrl} />
      {compiled && (
        <section className="jg-browser-card">
          <details>
            <summary>Inspect compiled identity system prompt</summary>
            <pre className="jg-models-pre">{compiled}</pre>
          </details>
        </section>
      )}
    </div>
  );
}

/* ── 2. Permissions, Execution Mode & Safety ─────────────────────────────── */

interface ExecModeOption {
  id: string;
  label: string;
  description: string;
  disabled?: boolean;
}

interface FolderGrant {
  root: string;
  operations?: string[];
  granted_at?: number;
}

export function PermissionsSafetySettings({ baseUrl }: { baseUrl: string }) {
  const [autonomyMode, setAutonomyMode] = useState("workspace_sandbox");
  const [modes, setModes] = useState<ExecModeOption[]>([]);
  const [sandboxName, setSandboxName] = useState("");
  const [agentMode, setAgentMode] = useState("build");
  const [directChat, setDirectChat] = useState(false);
  const [ownerAutonomy, setOwnerAutonomy] = useState(false);
  const [folderGrants, setFolderGrants] = useState<FolderGrant[]>([]);
  const [newFolderRoot, setNewFolderRoot] = useState("");
  const [estopActive, setEstopActive] = useState(false);
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [execR, sysR, grantR, resR] = await Promise.all([
      apiJson<{ autonomy_mode?: string; sandbox?: string; modes?: ExecModeOption[] }>(`${baseUrl}/v1/execution-mode`),
      apiJson<{ mode?: string }>(`${baseUrl}/v1/system/mode`),
      apiJson<{ settings?: { direct_chat?: boolean; owner_autonomy?: boolean }; folder_grants?: FolderGrant[] }>(
        `${baseUrl}/v1/authorized/grants`,
      ),
      apiJson<{ resources?: { estop_active?: boolean } }>(`${baseUrl}/v1/system/resources`),
    ]);
    if (execR.ok) {
      setAutonomyMode(execR.data.autonomy_mode || "workspace_sandbox");
      setSandboxName(execR.data.sandbox || "");
      if (Array.isArray(execR.data.modes)) setModes(execR.data.modes);
    }
    if (sysR.ok && sysR.data.mode) setAgentMode(sysR.data.mode);
    if (grantR.ok) {
      setDirectChat(Boolean(grantR.data.settings?.direct_chat));
      setOwnerAutonomy(Boolean(grantR.data.settings?.owner_autonomy));
      setFolderGrants(Array.isArray(grantR.data.folder_grants) ? grantR.data.folder_grants : []);
    }
    if (resR.ok) setEstopActive(Boolean(resR.data.resources?.estop_active));
  }, [baseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const setExecMode = async (nextMode: string) => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; error?: string; autonomy_mode?: string }>(`${baseUrl}/v1/execution-mode`, {
        method: "PUT",
        body: JSON.stringify({ autonomy_mode: nextMode }),
      });
      if (!r.ok) setStatus(r.data.error || "Could not update execution mode.");
      else {
        setAutonomyMode(r.data.autonomy_mode || nextMode);
        setStatus(`Execution approval mode set to ${nextMode}.`);
      }
    } finally {
      setBusy(false);
    }
  };

  const toggleAgentMode = async (nextMode: "build" | "plan") => {
    const r = await apiJson<{ ok?: boolean; mode?: string; error?: string }>(`${baseUrl}/v1/system/mode`, {
      method: "POST",
      body: JSON.stringify({ mode: nextMode }),
    });
    if (r.ok) {
      setAgentMode(r.data.mode || nextMode);
      setStatus(`Agent mode switched to ${nextMode.toUpperCase()}.`);
    } else {
      setStatus(r.data.error || "Could not change agent mode.");
    }
  };

  const saveAuthSettings = async (patch: { direct_chat?: boolean; owner_autonomy?: boolean }) => {
    const r = await apiJson<{ ok?: boolean; settings?: { direct_chat?: boolean; owner_autonomy?: boolean }; error?: string }>(
      `${baseUrl}/v1/authorized/settings`,
      { method: "PUT", body: JSON.stringify(patch) },
    );
    if (r.ok && r.data.settings) {
      setDirectChat(Boolean(r.data.settings.direct_chat));
      setOwnerAutonomy(Boolean(r.data.settings.owner_autonomy));
      setStatus("Saved owner authorization settings.");
    } else {
      setStatus(r.data.error || "Could not update authorized settings.");
    }
  };

  const addFolderGrant = async () => {
    if (!newFolderRoot.trim()) return;
    const r = await apiJson<{ ok?: boolean; error?: string }>(`${baseUrl}/v1/authorized/grants`, {
      method: "POST",
      body: JSON.stringify({ root: newFolderRoot.trim(), operations: ["find_metadata", "read"] }),
    });
    if (r.ok) {
      setNewFolderRoot("");
      setStatus("Granted authorized folder access.");
      await load();
    } else {
      setStatus(r.data.error || "Could not grant folder access.");
    }
  };

  const revokeFolder = async (root: string) => {
    const r = await apiJson<{ ok?: boolean; error?: string }>(`${baseUrl}/v1/authorized/grants`, {
      method: "DELETE",
      body: JSON.stringify({ root }),
    });
    if (r.ok) {
      setStatus(`Revoked folder grant for ${root}.`);
      await load();
    } else {
      setStatus(r.data.error || "Could not revoke grant.");
    }
  };

  const toggleEstop = async (active: boolean) => {
    const r = await apiJson<{ ok?: boolean; resources?: { estop_active?: boolean }; error?: string }>(
      `${baseUrl}/v1/system/estop`,
      { method: "POST", body: JSON.stringify({ active, reason: "settings_ui" }) },
    );
    if (r.ok) {
      setEstopActive(Boolean(r.data.resources?.estop_active));
      setStatus(active ? "Emergency Stop LATCHED across Governor, Droid, Minecraft, and JP-01." : "Emergency Stop released.");
    } else {
      setStatus(r.data.error || "Could not toggle E-Stop.");
    }
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Permissions &amp; Safety</h1>
        <p>Real owner-local Gateway controls for execution approvals, Plan/Build mode, authorized folder grants, and fail-closed Emergency Stop.</p>
      </header>

      {status && <p role="status">{status}</p>}

      <Card title="Execution Approval Policy" description={`Active sandbox profile: ${sandboxName || "default"}. Non-overridable safety invariants (E-Stop, secrets protection) always stay enforced.`}>
        {(modes.length
          ? modes
          : [
              { id: "ask_on_write", label: "Ask for approval", description: "Always ask before editing files, running commands, or using the internet." },
              { id: "workspace_sandbox", label: "Approve for me (Workspace Sandbox)", description: "Auto-approve safe workspace actions; ask before external or risky actions." },
              { id: "full_access", label: "Full access", description: "Owner-local unrestricted tools, commands, and network access." },
            ]
        ).map((m) => (
          <Row key={m.id} title={m.label} description={m.description}>
            <button
              type="button"
              className={autonomyMode === m.id ? "jg-btn jg-btn-primary" : "jg-btn"}
              disabled={busy || m.disabled}
              onClick={() => void setExecMode(m.id)}
            >
              {autonomyMode === m.id ? "Active" : "Select"}
            </button>
          </Row>
        ))}
      </Card>

      <Card title="Agent Mode &amp; Owner Behavior">
        <Row title="OpenCode Plan / Build Mode" description="Plan mode restricts Jaeger to read-only inspection; Build mode allows editing and tool execution.">
          <div className="jg-personal-actions">
            {(["build", "plan"] as const).map((m) => (
              <button key={m} type="button" aria-pressed={agentMode === m} onClick={() => void toggleAgentMode(m)}>
                {m === "build" ? "Build" : "Plan (Read-Only)"}
              </button>
            ))}
          </div>
        </Row>
        <Row title="Direct Chat" description="Answer sensitive-but-legitimate technical or historical questions plainly with sources and zero lecturing.">
          <Switch name="Direct Chat" value={directChat} onChange={() => void saveAuthSettings({ direct_chat: !directChat })} />
        </Row>
        <Row title="Owner Autonomy" description="Allow Jaeger to finish routine owner tasks (metadata search, credential audit, remote connect) under existing grants.">
          <Switch name="Owner Autonomy" value={ownerAutonomy} onChange={() => void saveAuthSettings({ owner_autonomy: !ownerAutonomy })} />
        </Row>
      </Card>

      <Card title="Authorized Folder Grants" description="Explicit directories outside the workspace Jaeger is authorized to inspect via /find or metadata search.">
        <div className="jg-browser-row">
          <input
            className="jg-input"
            style={{ flex: 1 }}
            aria-label="Folder path to grant"
            placeholder="e.g. ~/Documents or ~/Desktop"
            value={newFolderRoot}
            onChange={(e) => setNewFolderRoot(e.target.value)}
          />
          <button type="button" className="jg-btn jg-btn-primary" onClick={() => void addFolderGrant()}>
            <FolderPlus size={14} aria-hidden="true" /> Grant Folder
          </button>
        </div>
        {folderGrants.length === 0 ? (
          <Row title="No extra folders granted" description="Jaeger stays scoped to its active workspace until you grant additional folders.">
            <span className="jg-muted">0 grants</span>
          </Row>
        ) : (
          folderGrants.map((g) => (
            <Row key={g.root} title={g.root} description={`Allowed ops: ${(g.operations ?? []).join(", ") || "find_metadata"}`}>
              <button type="button" className="jg-btn" onClick={() => void revokeFolder(g.root)}>
                <Trash2 size={14} aria-hidden="true" /> Revoke
              </button>
            </Row>
          ))
        )}
      </Card>

      <Card title="Hardware &amp; Motion Emergency Stop (E-Stop)">
        <Row
          title={estopActive ? "E-Stop is LATCHED" : "E-Stop is Clear"}
          description="Immediately halts Droid camera motion, live vision, Minecraft bot, JP-01 hardware, and autonomous ticks."
        >
          <button
            type="button"
            className={estopActive ? "jg-btn jg-btn-primary" : "jg-btn"}
            onClick={() => void toggleEstop(!estopActive)}
          >
            <ShieldAlert size={14} aria-hidden="true" /> {estopActive ? "Release E-Stop" : "Trigger E-Stop"}
          </button>
        </Row>
      </Card>
    </div>
  );
}

/* ── 3. Autonomy, Proactive Initiative & Resource Governor ───────────────── */

export function AutonomyGovernorSettings({ baseUrl }: { baseUrl: string }) {
  const [enabled, setEnabled] = useState(true);
  const [cooldownS, setCooldownS] = useState(300);
  const [maxPerHour, setMaxPerHour] = useState(6);
  const [startHour, setStartHour] = useState(8);
  const [endHour, setEndHour] = useState(22);
  const [idleLife, setIdleLife] = useState(false);
  const [resources, setResources] = useState<Record<string, unknown>>({});
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    const [cogR, resR] = await Promise.all([
      apiJson<{ autonomy?: { config?: Record<string, unknown> } }>(`${baseUrl}/v1/cognition/state`),
      apiJson<{ resources?: Record<string, unknown> }>(`${baseUrl}/v1/system/resources`),
    ]);
    const cfg = cogR.data.autonomy?.config ?? {};
    if (typeof cfg.enabled === "boolean") setEnabled(cfg.enabled);
    if (typeof cfg.cooldown_s === "number") setCooldownS(cfg.cooldown_s);
    if (typeof cfg.max_actions_per_hour === "number") setMaxPerHour(cfg.max_actions_per_hour);
    if (typeof cfg.active_start_hour === "number") setStartHour(cfg.active_start_hour);
    if (typeof cfg.active_end_hour === "number") setEndHour(cfg.active_end_hour);
    if (resR.ok && resR.data.resources) {
      setResources(resR.data.resources);
      setIdleLife(Boolean(resR.data.resources.idle_life_enabled));
    }
  }, [baseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const saveAutonomy = async (extra?: Record<string, unknown>) => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; error?: string; triggered?: unknown }>(`${baseUrl}/v1/cognition/autonomy`, {
        method: "POST",
        body: JSON.stringify({
          enabled,
          cooldown_s: Number(cooldownS),
          max_actions_per_hour: Number(maxPerHour),
          active_start_hour: Number(startHour),
          active_end_hour: Number(endHour),
          ...extra,
        }),
      });
      if (!r.ok) setStatus(r.data.error || "Could not update autonomy settings.");
      else setStatus(extra?.trigger_now ? "Ran manual proactive initiative tick." : "Saved proactive autonomy schedule.");
      await load();
    } finally {
      setBusy(false);
    }
  };

  const toggleIdleLife = async () => {
    const next = !idleLife;
    const r = await apiJson<{ ok?: boolean; resources?: Record<string, unknown> }>(`${baseUrl}/v1/system/idle-life`, {
      method: "POST",
      body: JSON.stringify({ enabled: next }),
    });
    if (r.ok) {
      setIdleLife(next);
      if (r.data.resources) setResources(r.data.resources);
      setStatus(next ? "Idle Life enabled (runs only when Mac is idle)." : "Idle Life paused.");
    }
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Autonomy &amp; Resource Governor</h1>
        <p>Control Jaeger&apos;s background initiative schedule, quiet hours, idle-life exploration, and 32 GB Apple Silicon memory discipline.</p>
      </header>

      {status && <p role="status">{status}</p>}

      <Card title="Proactive Initiative Engine">
        <Row title="Proactive autonomy enabled" description="Allow Jaeger to run periodic background check-ins and goal progress ticks.">
          <Switch name="Proactive autonomy" value={enabled} onChange={() => setEnabled((v) => !v)} />
        </Row>
        <Row title="Cooldown between actions (seconds)" description="Minimum wait time between autonomous background actions.">
          <input className="jg-input" aria-label="Cooldown between actions (seconds)" type="number" min={30} max={7200} value={cooldownS} onChange={(e) => setCooldownS(Number(e.target.value))} style={{ width: 110 }} />
        </Row>
        <Row title="Max autonomous actions per hour" description="Hard hourly rate limit for self-initiated actions.">
          <input className="jg-input" aria-label="Max autonomous actions per hour" type="number" min={1} max={60} value={maxPerHour} onChange={(e) => setMaxPerHour(Number(e.target.value))} style={{ width: 110 }} />
        </Row>
        <Row title="Active hours window (local 24h)" description="Jaeger stays quiet outside these hours.">
          <div className="jg-personal-actions">
            <input className="jg-input" type="number" min={0} max={23} aria-label="Active start hour" value={startHour} onChange={(e) => setStartHour(Number(e.target.value))} style={{ width: 72 }} />
            <span>to</span>
            <input className="jg-input" type="number" min={0} max={23} aria-label="Active end hour" value={endHour} onChange={(e) => setEndHour(Number(e.target.value))} style={{ width: 72 }} />
          </div>
        </Row>
        <div className="jg-browser-row">
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void saveAutonomy({ trigger_now: true })}>
            <Play size={14} aria-hidden="true" /> Run Manual Tick Now
          </button>
          <button type="button" className="jg-btn jg-btn-primary" disabled={busy} onClick={() => void saveAutonomy()}>
            <Sparkles size={14} aria-hidden="true" /> {busy ? "Saving…" : "Save Autonomy Schedule"}
          </button>
        </div>
      </Card>

      <Card title="32 GB Apple Silicon Resource Governor">
        <Row title="Idle Life (Minecraft / background play)" description="Only runs under lowest priority tier (OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE).">
          <Switch name="Idle Life" value={idleLife} onChange={() => void toggleIdleLife()} />
        </Row>
        <Row
          title="Live Governor Snapshot"
          description={`Memory cap: ${String(resources.memory_cap_gb ?? 24)} GB · Active heavy model: ${String(resources.active_heavy_model ?? "none")} · Priority: ${String(resources.current_tier ?? "idle")}`}
        >
          <button type="button" className="jg-btn" onClick={() => void load()}>
            <RefreshCw size={14} aria-hidden="true" /> Refresh
          </button>
        </Row>
      </Card>
    </div>
  );
}

/* ── 4. Droid Camera Reflex Controls (embedded in Voice & Droid) ─────────── */

export function DroidReflexControls({ baseUrl }: { baseUrl: string }) {
  const [autoPark, setAutoPark] = useState(true);
  const [idleParkS, setIdleParkS] = useState(600);
  const [awake, setAwake] = useState(false);
  const [status, setStatus] = useState("");

  const load = useCallback(async () => {
    const [refR, stR] = await Promise.all([
      apiJson<{ reflex?: { auto_park_enabled?: boolean; idle_park_s?: number } }>(`${baseUrl}/v1/droid/reflex`),
      apiJson<{ awake?: boolean }>(`${baseUrl}/v1/droid/status`),
    ]);
    if (refR.ok && refR.data.reflex) {
      setAutoPark(Boolean(refR.data.reflex.auto_park_enabled));
      if (typeof refR.data.reflex.idle_park_s === "number") setIdleParkS(refR.data.reflex.idle_park_s);
    }
    if (stR.ok) setAwake(Boolean(stR.data.awake));
  }, [baseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const saveReflex = async (nextPark: boolean, nextSec: number) => {
    const r = await apiJson<{ ok?: boolean; error?: string }>(`${baseUrl}/v1/droid/reflex`, {
      method: "POST",
      body: JSON.stringify({ auto_park_enabled: nextPark, idle_park_s: nextSec }),
    });
    setStatus(r.ok ? `Saved camera auto-park (${nextPark ? `${nextSec}s` : "off"}).` : r.data.error || "Could not save reflex.");
    await load();
  };

  const wakeOrSleep = async (wake: boolean) => {
    const r = await apiJson<{ ok?: boolean; error?: string }>(`${baseUrl}/v1/droid/${wake ? "wake" : "sleep"}`, { method: "POST" });
    setStatus(r.ok ? (wake ? "Droid camera awake." : "Droid asleep & camera parked.") : r.data.error || "Droid action failed.");
    await load();
  };

  return (
    <Card title="Droid Camera &amp; Privacy Reflex">
      <Row title="Droid state" description={awake ? "Camera & tracking currently awake." : "Droid is sleeping with camera parked for privacy."}>
        <div className="jg-personal-actions">
          <button type="button" className="jg-btn" onClick={() => void wakeOrSleep(!awake)}>
            <Bot size={14} aria-hidden="true" /> {awake ? "Sleep & Park Camera" : "Wake Droid"}
          </button>
        </div>
      </Row>
      <Row title="Auto-park camera when idle" description="Automatically point the gimbal camera away after inactivity.">
        <Switch name="Auto-park camera" value={autoPark} onChange={() => { setAutoPark(!autoPark); void saveReflex(!autoPark, idleParkS); }} />
      </Row>
      <Row title="Idle auto-park timeout (seconds)" description="Seconds of inactivity before auto-parking the gimbal.">
        <div className="jg-personal-actions">
          <input className="jg-input" aria-label="Idle auto-park timeout (seconds)" type="number" min={30} max={7200} value={idleParkS} onChange={(e) => setIdleParkS(Number(e.target.value))} style={{ width: 96 }} />
          <button type="button" className="jg-btn" onClick={() => void saveReflex(autoPark, idleParkS)}>Save</button>
        </div>
      </Row>
      {status && <p role="status">{status}</p>}
    </Card>
  );
}

/* ── 5. Remote Devices (SSH & Tailscale) ─────────────────────────────────── */

interface RemoteHostItem {
  alias: string;
  host?: string;
  user?: string;
  transport?: string;
  os_family?: string;
}

export function RemoteDevicesSettings({ baseUrl }: { baseUrl: string }) {
  const [hosts, setHosts] = useState<RemoteHostItem[]>([]);
  const [discovered, setDiscovered] = useState<Array<{ target: string; source: string; detail?: string }>>([]);
  const [targetInput, setTargetInput] = useState("");
  const [aliasInput, setAliasInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  const load = useCallback(async () => {
    const r = await apiJson<{ hosts?: RemoteHostItem[] }>(`${baseUrl}/v1/remote/hosts`);
    if (r.ok && Array.isArray(r.data.hosts)) setHosts(r.data.hosts);
  }, [baseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const discover = async () => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ssh_profiles?: Array<{ alias: string; host?: string }>; tailscale_peers?: Array<{ host_name?: string; dns_name?: string; tailscale_ip?: string; online?: boolean }> }>(
        `${baseUrl}/v1/remote/discover`,
      );
      if (r.ok) {
        const items: Array<{ target: string; source: string; detail?: string }> = [];
        for (const s of r.data.ssh_profiles ?? []) {
          items.push({ target: s.alias, source: "SSH config", detail: s.host });
        }
        for (const t of r.data.tailscale_peers ?? []) {
          const name = t.host_name || t.dns_name || t.tailscale_ip || "";
          if (name) items.push({ target: name, source: "Tailscale", detail: `${t.tailscale_ip ?? ""} (${t.online ? "online" : "offline"})` });
        }
        setDiscovered(items);
        setStatus(`Discovered ${items.length} SSH / Tailscale route(s).`);
      } else {
        setStatus("Discovery requires owner-local access.");
      }
    } finally {
      setBusy(false);
    }
  };

  const connect = async (target: string, alias = "") => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; error?: string; alias?: string }>(`${baseUrl}/v1/remote/connect`, {
        method: "POST",
        body: JSON.stringify({ target, alias: alias || undefined, probe: true }),
      });
      if (r.ok && r.data.ok) {
        setStatus(`Connected & verified remote host: ${r.data.alias || target}`);
        setTargetInput("");
        setAliasInput("");
        await load();
      } else {
        setStatus(r.data.error || `Could not connect to ${target}.`);
      }
    } finally {
      setBusy(false);
    }
  };

  const removeHost = async (alias: string) => {
    const r = await apiJson<{ ok?: boolean }>(`${baseUrl}/v1/remote/hosts/${encodeURIComponent(alias)}`, { method: "DELETE" });
    if (r.ok) {
      setStatus(`Removed ${alias}.`);
      await load();
    }
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Remote Devices (SSH &amp; Tailscale)</h1>
        <p>Connect Jaeger to your other machines (like your rack PC) using existing <code>~/.ssh/config</code> profiles or live Tailscale peers.</p>
      </header>

      {status && <p role="status">{status}</p>}

      <Card title="Connect a Device">
        <div className="jg-browser-row">
          <input className="jg-input" style={{ flex: 1 }} placeholder="SSH alias, Tailscale hostname, or IP" value={targetInput} onChange={(e) => setTargetInput(e.target.value)} />
          <input className="jg-input" style={{ width: 150 }} placeholder="Alias (optional)" value={aliasInput} onChange={(e) => setAliasInput(e.target.value)} />
          <button type="button" className="jg-btn jg-btn-primary" disabled={busy || !targetInput.trim()} onClick={() => void connect(targetInput.trim(), aliasInput.trim())}>
            <Laptop size={14} aria-hidden="true" /> Connect
          </button>
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void discover()}>
            <RefreshCw size={14} aria-hidden="true" /> Discover SSH &amp; Tailscale
          </button>
        </div>
      </Card>

      {discovered.length > 0 && (
        <Card title="Discovered Routes">
          {discovered.map((d) => (
            <Row key={`${d.source}-${d.target}`} title={d.target} description={`${d.source}${d.detail ? ` · ${d.detail}` : ""}`}>
              <button type="button" className="jg-btn" disabled={busy} onClick={() => void connect(d.target)}>
                Connect &amp; Probe
              </button>
            </Row>
          ))}
        </Card>
      )}

      <Card title="Registered Remote Hosts">
        {hosts.length === 0 ? (
          <Row title="No remote hosts registered yet" description="Click Discover SSH & Tailscale above to find your machines automatically.">
            <span className="jg-muted">0 hosts</span>
          </Row>
        ) : (
          hosts.map((h) => (
            <Row key={h.alias} title={h.alias} description={`${h.user ? `${h.user}@` : ""}${h.host || ""} · ${h.transport || "ssh"}`}>
              <button type="button" className="jg-btn" onClick={() => void removeHost(h.alias)}>
                <Trash2 size={14} aria-hidden="true" /> Remove
              </button>
            </Row>
          ))
        )}
      </Card>
    </div>
  );
}

/* ── 6. Real External Agent Importer (/v1/skills/importers) ──────────────── */

interface ImporterSource {
  source: string;
  name?: string;
  available?: boolean;
  found?: boolean;
  skills_count?: number;
  path?: string;
}

export function AgentImporterSettings({ baseUrl }: { baseUrl: string }) {
  const [sources, setSources] = useState<ImporterSource[]>([]);
  const [busy, setBusy] = useState("");
  const [output, setOutput] = useState("");

  const load = useCallback(async () => {
    const r = await apiJson<{ sources?: ImporterSource[] }>(`${baseUrl}/v1/skills/importers`);
    if (r.ok && Array.isArray(r.data.sources)) setSources(r.data.sources);
  }, [baseUrl]);

  useEffect(() => {
    void load();
  }, [load]);

  const runImport = async (source: string, dryRun: boolean) => {
    setBusy(`${source}:${dryRun}`);
    setOutput("");
    try {
      const r = await apiJson<Record<string, unknown>>(`${baseUrl}/v1/skills/import`, {
        method: "POST",
        body: JSON.stringify({ source, dry_run: dryRun }),
      });
      setOutput(JSON.stringify(r.data, null, 2));
      if (!dryRun) await load();
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Import from Other Agents</h1>
        <p>Live Hermes-donor migrator: discovers real skills, MCP configs, and instructions installed by other coding agents on this Mac.</p>
      </header>

      <Card title="Detected Agent Setups">
        {sources.length === 0 ? (
          <Row title="No external agent installations detected" description="Checked local Claude Code, Cursor, Codex, and OpenHands config directories.">
            <button type="button" className="jg-btn" onClick={() => void load()}>
              <RefreshCw size={14} aria-hidden="true" /> Rescan
            </button>
          </Row>
        ) : (
          sources.map((s) => (
            <Row
              key={s.source}
              title={s.name || s.source}
              description={`${s.path || ""} ${typeof s.skills_count === "number" ? `· ${s.skills_count} skill(s)` : ""}`}
            >
              <div className="jg-personal-actions">
                <button type="button" className="jg-btn" disabled={busy !== ""} onClick={() => void runImport(s.source, true)}>
                  Preview (Dry-Run)
                </button>
                <button type="button" className="jg-btn jg-btn-primary" disabled={busy !== ""} onClick={() => void runImport(s.source, false)}>
                  <Download size={14} aria-hidden="true" /> Import
                </button>
              </div>
            </Row>
          ))
        )}
      </Card>

      {output && (
        <Card title="Importer Result">
          <pre className="jg-models-pre">{output}</pre>
        </Card>
      )}
    </div>
  );
}

/* ── 7. System Health, Self-Heal, Diagnostics & Activity ─────────────────── */

export function SystemHealthSettings({ baseUrl }: { baseUrl: string }) {
  const [audit, setAudit] = useState<Record<string, unknown> | null>(null);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");

  const loadAudit = useCallback(async () => {
    setBusy(true);
    try {
      const r = await apiJson<Record<string, unknown>>(`${baseUrl}/v1/system/health-audit`);
      if (r.ok) setAudit(r.data);
    } finally {
      setBusy(false);
    }
  }, [baseUrl]);

  useEffect(() => {
    void loadAudit();
  }, [loadAudit]);

  const runHeal = async () => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; actions_taken?: string[]; error?: string }>(`${baseUrl}/v1/system/self-heal`, {
        method: "POST",
        body: JSON.stringify({ restart_if_stale: false }),
      });
      setStatus(r.ok ? `Self-heal complete: ${(r.data.actions_taken ?? []).join(", ") || "no repairs needed"}` : r.data.error || "Self-heal failed.");
      await loadAudit();
    } finally {
      setBusy(false);
    }
  };

  const restartGateway = async () => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; message?: string; error?: string }>(`${baseUrl}/v1/system/restart`, {
        method: "POST",
        body: JSON.stringify({ reason: "settings_ui_restart" }),
      });
      setStatus(r.ok ? r.data.message || "Gateway restart requested." : r.data.error || "Gateway restart failed.");
    } finally {
      setBusy(false);
    }
  };

  const healthy = audit ? Boolean(audit.healthy) : null;
  const issues = Array.isArray(audit?.issues) ? (audit?.issues as Array<{ severity?: string; summary?: string }>) : [];

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>System Health &amp; Diagnostics</h1>
        <p>Inspect live Gateway integrity, SQLite health, git build staleness, memory snapshot, and local activity history.</p>
      </header>

      {status && <p role="status">{status}</p>}

      <Card title="Gateway Self-Health &amp; Recovery">
        <Row
          title={healthy === null ? "Checking Gateway health…" : healthy ? "Gateway Healthy" : "Attention Needed"}
          description={issues.length ? issues.map((i) => `[${i.severity}] ${i.summary}`).join(" · ") : "SQLite stores, tools, sandbox, and runtime checks passed."}
        >
          <div className="jg-personal-actions">
            <button type="button" className="jg-btn" disabled={busy} onClick={() => void loadAudit()}>
              <HeartPulse size={14} aria-hidden="true" /> Re-Audit
            </button>
            <button type="button" className="jg-btn" disabled={busy} onClick={() => void runHeal()}>
              <Wrench size={14} aria-hidden="true" /> Self-Heal
            </button>
            <button type="button" className="jg-btn jg-btn-primary" disabled={busy} onClick={() => void restartGateway()}>
              <RotateCcw size={14} aria-hidden="true" /> Restart Gateway
            </button>
          </div>
        </Row>
        {audit && (
          <details>
            <summary><Activity size={14} aria-hidden="true" /> Full Health Audit JSON</summary>
            <pre className="jg-models-pre">{JSON.stringify(audit, null, 2)}</pre>
          </details>
        )}
      </Card>

      <Card title="Live Diagnostics &amp; Memory Snapshot">
        <details>
          <summary>Gateway Diagnostics (/v1/diagnostics)</summary>
          <GatewayDetails kind="diagnostics" baseUrl={baseUrl} />
        </details>
        <details>
          <summary>Memory &amp; Facts Summary (/v1/memory/facts)</summary>
          <GatewayDetails kind="memory" baseUrl={baseUrl} />
        </details>
      </Card>

      <section style={{ marginTop: 28 }}>
        <ActivityHistory />
      </section>
    </div>
  );
}
