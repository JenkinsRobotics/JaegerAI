import { useCallback, useEffect, useRef, useState } from "react";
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
          <button type="button" className="jg-btn" disabled={busy} onClick={() => setDraft(entry)}>{entry.status === "reported" ? "Review" : "Edit"}</button>
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void update(
            { method: "DELETE" }, "Entry removed from the profile.", `?key=${encodeURIComponent(entry.key)}`,
          )}>Remove</button>
        </div>
      </div>)}
      <form onSubmit={e => { e.preventDefault(); void update({ method: "PUT", body: JSON.stringify({
        key: draft.key, category: draft.category, value: draft.value, use_in_chat: !!draft.use_in_chat,
      }) }, "Profile entry confirmed."); }}>
        <Row title="Entry key" description="Use a short name such as review-style. Saving an existing key replaces that entry.">
          <input className="jg-input" aria-label="Profile entry key" required pattern={"[a-z0-9][a-z0-9_\\-]{0,63}"} disabled={busy} value={draft.key} onChange={e => setDraft({ ...draft, key: e.target.value })} />
        </Row>
        <Row title="Category" description={null}>
          <select className="jg-input" aria-label="Profile category" disabled={busy} value={draft.category} onChange={e => setDraft({ ...draft, category: e.target.value })}>
            {PROFILE_SECTIONS.map(section => <option key={section} value={section}>{section.replaceAll("_", " ")}</option>)}
          </select>
        </Row>
        <Row title="Profile entry" description={null}>
          <textarea className="jg-input" rows={2} aria-label="Profile entry" required maxLength={1500} disabled={busy} value={draft.value} onChange={e => setDraft({ ...draft, value: e.target.value })} />
        </Row>
        <Row title="Share this entry with Main Chat" description="Off by default. Turning it on sends it with the prompt to the selected model, which may be a cloud provider.">
          <input type="checkbox" aria-label="Share this entry with Main Chat" disabled={busy} checked={!!draft.use_in_chat} onChange={e => setDraft({ ...draft, use_in_chat: e.target.checked })} />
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
  const [identity, setIdentity] = useState<IdentityPayload>({});
  const [compiled, setCompiled] = useState("");
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState("");
  const [loadAttempt, setLoadAttempt] = useState(0);
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const refresh = useRef<AbortController | null>(null);
  const url = `${baseUrl}/v1/identity`;
  const readIdentity = useCallback((signal: AbortSignal) =>
    apiJson<{ identity?: IdentityPayload; compiled_prompt?: string; error?: string }>(
      url, { signal },
    ), [url]);

  useEffect(() => {
    const controller = new AbortController();
    setLoaded(false);
    setIdentity({});
    setCompiled("");
    setLoadError("");
    setStatus("");
    readIdentity(controller.signal).then(r => {
      if (controller.signal.aborted) return;
      if (!r.ok || !r.data.identity) {
        setLoadError(r.data.error || "Could not load identity.");
        return;
      }
      setIdentity(r.data.identity);
      setCompiled(r.data.compiled_prompt ?? "");
      setLoaded(true);
    }).catch(() => {
      if (!controller.signal.aborted) setLoadError("Could not load identity.");
    });
    return () => {
      controller.abort();
      refresh.current?.abort();
    };
  }, [readIdentity, loadAttempt]);

  const edit = (field: keyof IdentityPayload, value: string) => {
    setIdentity(current => ({ ...current, [field]: value }));
  };

  const save = async () => {
    if (!loaded || busy) return;
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ identity?: IdentityPayload; error?: string }>(url, {
        method: "PUT",
        body: JSON.stringify({
          owner_name: (identity.owner_name ?? "").trim(),
          ai_name: (identity.ai_name ?? "").trim(),
          unit_id: (identity.unit_id ?? "").trim(),
          personality: (identity.personality ?? "").trim(),
          mission: (identity.mission ?? "").trim(),
          voice_id: (identity.voice_id ?? "").trim(),
        }),
      });
      if (!r.ok || !r.data.identity) {
        setStatus(r.data.error || "Could not save identity.");
        return;
      }
      setIdentity(r.data.identity);
      setStatus("Saved to ~/.jaeger/identity.json (local only, never committed to git).");
      setCompiled("");
      refresh.current?.abort();
      const controller = new AbortController();
      refresh.current = controller;
      void readIdentity(controller.signal).then(result => {
        if (!controller.signal.aborted && result.ok) setCompiled(result.data.compiled_prompt ?? "");
      }).catch(() => {});
    } catch {
      setStatus("Could not save identity.");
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
          <input className="jg-input" aria-label="Owner name" disabled={!loaded || busy} value={identity.owner_name ?? ""} onChange={(e) => edit("owner_name", e.target.value)} />
        </Row>
        <Row title="Default assistant name" description="Personalize your default bot's name (defaults to Jaeger on the JaegerAI platform). Separate from optional Characters — renames your assistant across chat, briefings, and memory without creating a character mask.">
          <input className="jg-input" aria-label="AI name" placeholder="Jaeger" disabled={!loaded || busy} value={identity.ai_name ?? ""} onChange={(e) => edit("ai_name", e.target.value)} />
        </Row>
        <Row title="Model / Unit ID" description="Optional hardware or unit designation displayed alongside your assistant's name in Main Dispatch Chat (e.g. JP-02).">
          <input className="jg-input" aria-label="Unit ID" placeholder="Optional unit designation" disabled={!loaded || busy} value={identity.unit_id ?? ""} onChange={(e) => edit("unit_id", e.target.value)} />
        </Row>
        <Row title="Default voice ID" description="Kokoro / TTS voice identifier (e.g. af_heart, am_adam).">
          <input className="jg-input" aria-label="Voice ID" disabled={!loaded || busy} value={identity.voice_id ?? ""} onChange={(e) => edit("voice_id", e.target.value)} />
        </Row>
        <div className="jg-browser-row" style={{ flexDirection: "column", alignItems: "stretch", gap: 8 }}>
          <strong>Personality</strong>
          <textarea className="jg-input" rows={2} aria-label="Personality" disabled={!loaded || busy} value={identity.personality ?? ""} onChange={(e) => edit("personality", e.target.value)} />
        </div>
        <div className="jg-browser-row" style={{ flexDirection: "column", alignItems: "stretch", gap: 8 }}>
          <strong>Mission &amp; Standing Context</strong>
          <textarea className="jg-input" rows={3} aria-label="Mission" disabled={!loaded || busy} value={identity.mission ?? ""} onChange={(e) => edit("mission", e.target.value)} />
        </div>
        <div className="jg-browser-row">
          <span className="jg-muted" role="status">{loadError || status || (loaded ? "Changes apply on the next turn." : "Loading identity…")}</span>
          {loadError && <button type="button" className="jg-btn" onClick={() => setLoadAttempt(attempt => attempt + 1)}>Retry loading identity</button>}
          <button type="button" className="jg-btn jg-btn-primary" disabled={!loaded || busy} onClick={() => void save()}>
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

export type RuntimeToggle = { active: boolean; busy: boolean; toggle: () => void };

export function PermissionsSafetySettings({ baseUrl, estop }: { baseUrl: string; estop: RuntimeToggle }) {
  const [autonomyMode, setAutonomyMode] = useState("workspace_sandbox");
  const [modes, setModes] = useState<ExecModeOption[]>([]);
  const [sandboxName, setSandboxName] = useState("");
  const [agentMode, setAgentMode] = useState("build");
  const [directChat, setDirectChat] = useState(false);
  const [ownerAutonomy, setOwnerAutonomy] = useState(false);
  const [folderGrants, setFolderGrants] = useState<FolderGrant[]>([]);
  const [newFolderRoot, setNewFolderRoot] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const editing = useRef(false);

  const load = useCallback(async () => {
    const [execR, sysR, grantR] = await Promise.all([
      apiJson<{ autonomy_mode?: string; sandbox?: string; modes?: ExecModeOption[] }>(`${baseUrl}/v1/execution-mode`),
      apiJson<{ mode?: string }>(`${baseUrl}/v1/system/mode`),
      apiJson<{ settings?: { direct_chat?: boolean; owner_autonomy?: boolean }; folder_grants?: FolderGrant[] }>(
        `${baseUrl}/v1/authorized/grants`,
      ),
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
  }, [baseUrl]);

  useEffect(() => {
    void load().catch(() => setStatus("Could not reach the Gateway to load permissions."));
  }, [load]);

  const editPermission = async (edit: () => Promise<void>) => {
    if (editing.current) return;
    editing.current = true;
    setBusy(true);
    setStatus("");
    try {
      await edit();
    } catch {
      setStatus("Could not reach the Gateway to update permissions.");
    } finally {
      editing.current = false;
      setBusy(false);
    }
  };

  const setExecMode = (nextMode: string) => editPermission(async () => {
    const r = await apiJson<{ ok?: boolean; error?: string; autonomy_mode?: string }>(`${baseUrl}/v1/execution-mode`, {
      method: "PUT",
      body: JSON.stringify({ autonomy_mode: nextMode }),
    });
    if (!r.ok || r.data.ok !== true || !r.data.autonomy_mode) setStatus(r.data.error || "Gateway could not confirm the execution mode.");
    else {
      setAutonomyMode(r.data.autonomy_mode);
      setStatus(`Execution approval mode set to ${r.data.autonomy_mode}.`);
    }
  });

  const toggleAgentMode = (nextMode: "build" | "plan") => editPermission(async () => {
    const r = await apiJson<{ ok?: boolean; mode?: string; error?: string }>(`${baseUrl}/v1/system/mode`, {
      method: "POST",
      body: JSON.stringify({ mode: nextMode }),
    });
    if (r.ok && r.data.ok === true && r.data.mode) {
      setAgentMode(r.data.mode);
      setStatus(`Agent mode switched to ${r.data.mode.toUpperCase()}.`);
    } else {
      setStatus(r.data.error || "Could not change agent mode.");
    }
  });

  const saveAuthSettings = (patch: { direct_chat?: boolean; owner_autonomy?: boolean }) => editPermission(async () => {
    const r = await apiJson<{ ok?: boolean; settings?: { direct_chat?: boolean; owner_autonomy?: boolean }; error?: string }>(
      `${baseUrl}/v1/authorized/settings`,
      { method: "PUT", body: JSON.stringify(patch) },
    );
    if (r.ok && r.data.ok === true && r.data.settings) {
      setDirectChat(Boolean(r.data.settings.direct_chat));
      setOwnerAutonomy(Boolean(r.data.settings.owner_autonomy));
      setStatus("Saved owner authorization settings.");
    } else {
      setStatus(r.data.error || "Could not update authorized settings.");
    }
  });

  const addFolderGrant = () => editPermission(async () => {
    if (!newFolderRoot.trim()) return;
    const r = await apiJson<{ ok?: boolean; error?: string; grant?: FolderGrant }>(`${baseUrl}/v1/authorized/grants`, {
      method: "POST",
      body: JSON.stringify({ root: newFolderRoot.trim(), operations: ["find_metadata", "read"] }),
    });
    const grant = r.data.grant;
    if (r.ok && r.data.ok === true && grant?.root) {
      setFolderGrants(previous => [...previous.filter(item => item.root !== grant.root), grant]);
      setNewFolderRoot("");
      setStatus("Granted authorized folder access.");
    } else {
      setStatus(r.data.error || "Could not grant folder access.");
    }
  });

  const revokeFolder = (root: string) => editPermission(async () => {
    const r = await apiJson<{ ok?: boolean; root?: string; error?: string }>(`${baseUrl}/v1/authorized/grants`, {
      method: "DELETE",
      body: JSON.stringify({ root }),
    });
    if (r.ok && r.data?.ok === true && r.data.root === root) {
      setFolderGrants(previous => previous.filter(item => item.root !== root));
      setStatus(`Revoked folder grant for ${root}.`);
    } else {
      setStatus(r.data?.error || "Gateway did not confirm revocation of this folder grant.");
    }
  });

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
              aria-pressed={autonomyMode === m.id}
              onClick={() => void setExecMode(m.id)}
            >
              {m.label}
            </button>
          </Row>
        ))}
      </Card>

      <Card title="Agent Mode &amp; Owner Behavior">
        <Row title="OpenCode Plan / Build Mode" description="Plan mode restricts Jaeger to read-only inspection; Build mode allows editing and tool execution.">
          <div className="jg-personal-actions">
            {(["build", "plan"] as const).map((m) => (
              <button key={m} type="button" disabled={busy} aria-pressed={agentMode === m} onClick={() => void toggleAgentMode(m)}>
                {m === "build" ? "Build" : "Plan (Read-Only)"}
              </button>
            ))}
          </div>
        </Row>
        <Row title="Direct Chat" description="Answer sensitive-but-legitimate technical or historical questions plainly with sources and zero lecturing.">
          <Switch name="Direct Chat" value={directChat} disabled={busy} onChange={() => void saveAuthSettings({ direct_chat: !directChat })} />
        </Row>
        <Row title="Owner Autonomy" description="Allow Jaeger to finish routine owner tasks (metadata search, credential audit, remote connect) under existing grants.">
          <Switch name="Owner Autonomy" value={ownerAutonomy} disabled={busy} onChange={() => void saveAuthSettings({ owner_autonomy: !ownerAutonomy })} />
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
            disabled={busy}
            onChange={(e) => setNewFolderRoot(e.target.value)}
          />
          <button type="button" className="jg-btn jg-btn-primary" disabled={busy || !newFolderRoot.trim()} onClick={() => void addFolderGrant()}>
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
              <button type="button" className="jg-btn" disabled={busy} aria-label={`Revoke folder grant for ${g.root}`} onClick={() => void revokeFolder(g.root)}>
                <Trash2 size={14} aria-hidden="true" /> Revoke
              </button>
            </Row>
          ))
        )}
      </Card>

      <Card title="Hardware &amp; Motion Emergency Stop (E-Stop)">
        <Row
          title={estop.active ? "E-Stop is LATCHED" : "Emergency Stop"}
          description="Immediately halts Droid camera motion, live vision, Minecraft bot, JP-01 hardware, and autonomous ticks."
        >
          <button
            type="button"
            className={estop.active ? "jg-btn jg-btn-primary" : "jg-btn"}
            disabled={estop.busy}
            onClick={estop.toggle}
          >
            <ShieldAlert size={14} aria-hidden="true" /> {estop.active ? "Release E-Stop" : "Trigger E-Stop"}
          </button>
        </Row>
      </Card>
    </div>
  );
}

/* ── 3. Autonomy, Proactive Initiative & Resource Governor ───────────────── */

export function AutonomyGovernorSettings({ baseUrl, idleLife }: { baseUrl: string; idleLife: RuntimeToggle }) {
  const [enabled, setEnabled] = useState(true);
  const [cooldownS, setCooldownS] = useState<number | "">(300);
  const [maxPerHour, setMaxPerHour] = useState<number | "">(6);
  const [startHour, setStartHour] = useState<number | "">(8);
  const [endHour, setEndHour] = useState<number | "">(22);
  const [resources, setResources] = useState<Record<string, unknown>>({});
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  const [scheduleLoaded, setScheduleLoaded] = useState(false);

  const loadSchedule = useCallback(async () => {
    const cogR = await apiJson<{ autonomy?: { config?: Record<string, unknown> } }>(`${baseUrl}/v1/cognition/state`);
    const cfg = cogR.data.autonomy?.config;
    if (!cogR.ok || !cfg) {
      setStatus("Could not load the autonomy schedule.");
      return;
    }
    if (typeof cfg.enabled === "boolean") setEnabled(cfg.enabled);
    if (typeof cfg.cooldown_s === "number") setCooldownS(cfg.cooldown_s);
    if (typeof cfg.max_actions_per_hour === "number") setMaxPerHour(cfg.max_actions_per_hour);
    if (typeof cfg.active_start_hour === "number") setStartHour(cfg.active_start_hour);
    if (typeof cfg.active_end_hour === "number") setEndHour(cfg.active_end_hour);
    setScheduleLoaded(true);
  }, [baseUrl]);

  const refreshResources = useCallback(async () => {
    try {
      const res = await apiJson<{ resources?: Record<string, unknown> }>(`${baseUrl}/v1/system/resources`);
      if (res.ok && res.data.resources) setResources(res.data.resources);
      else setStatus("Could not refresh Governor resources.");
    } catch {
      setStatus("Could not refresh Governor resources.");
    }
  }, [baseUrl]);

  useEffect(() => {
    void loadSchedule().catch(() => setStatus("Could not reach the Gateway to load autonomy settings."));
    void refreshResources();
  }, [loadSchedule, refreshResources]);

  const inRange = (value: number | "", min: number, max: number) =>
    typeof value === "number" && Number.isInteger(value) && value >= min && value <= max;
  const numericValue = (input: HTMLInputElement) => input.value === "" ? "" : input.valueAsNumber;
  const scheduleValid = inRange(cooldownS, 30, 7200) && inRange(maxPerHour, 1, 60)
    && inRange(startHour, 0, 23) && inRange(endHour, 0, 23);
  const saveAutonomy = async (manualTick: boolean) => {
    if (busy || (!manualTick && (!scheduleLoaded || !scheduleValid))) return;
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; error?: string; triggered?: unknown }>(`${baseUrl}/v1/cognition/autonomy`, {
        method: "POST",
        body: JSON.stringify(manualTick ? { trigger_now: true } : {
          enabled,
          cooldown_s: Number(cooldownS),
          max_actions_per_hour: Number(maxPerHour),
          active_start_hour: Number(startHour),
          active_end_hour: Number(endHour),
        }),
      });
      if (!r.ok || r.data.ok !== true) {
        setStatus(r.data.error || "Could not update autonomy settings.");
      } else {
        setStatus(manualTick ? "Ran manual proactive initiative tick." : "Saved proactive autonomy schedule.");
      }
    } catch {
      setStatus("Could not reach the Gateway to update autonomy.");
    } finally {
      setBusy(false);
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
          <Switch name="Proactive autonomy" value={enabled} disabled={!scheduleLoaded} onChange={() => setEnabled((v) => !v)} />
        </Row>
        <Row title="Cooldown between actions (seconds)" description="Minimum wait time between autonomous background actions.">
          <input className="jg-input" aria-label="Cooldown between actions (seconds)" type="number" min={30} max={7200} disabled={!scheduleLoaded} value={cooldownS} onChange={(e) => setCooldownS(numericValue(e.currentTarget))} style={{ width: 110 }} />
        </Row>
        <Row title="Max autonomous actions per hour" description="Hard hourly rate limit for self-initiated actions.">
          <input className="jg-input" aria-label="Max autonomous actions per hour" type="number" min={1} max={60} disabled={!scheduleLoaded} value={maxPerHour} onChange={(e) => setMaxPerHour(numericValue(e.currentTarget))} style={{ width: 110 }} />
        </Row>
        <Row title="Active hours window (local 24h)" description="Jaeger stays quiet outside these hours.">
          <div className="jg-personal-actions">
            <input className="jg-input" type="number" min={0} max={23} aria-label="Active start hour" disabled={!scheduleLoaded} value={startHour} onChange={(e) => setStartHour(numericValue(e.currentTarget))} style={{ width: 72 }} />
            <span>to</span>
            <input className="jg-input" type="number" min={0} max={23} aria-label="Active end hour" disabled={!scheduleLoaded} value={endHour} onChange={(e) => setEndHour(numericValue(e.currentTarget))} style={{ width: 72 }} />
          </div>
        </Row>
        <div className="jg-browser-row">
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void saveAutonomy(true)}>
            <Play size={14} aria-hidden="true" /> Run Manual Tick Now
          </button>
          <button type="button" className="jg-btn jg-btn-primary" disabled={busy || !scheduleLoaded || !scheduleValid} onClick={() => void saveAutonomy(false)}>
            <Sparkles size={14} aria-hidden="true" /> {busy ? "Saving…" : "Save Autonomy Schedule"}
          </button>
        </div>
      </Card>

      <Card title="32 GB Apple Silicon Resource Governor">
        <Row title="Idle Life (Minecraft / background play)" description="Only runs under lowest priority tier (OWNER_WORK > AWARENESS_SAFETY > IDLE_LIFE).">
          <Switch name="Idle Life" value={idleLife.active} disabled={idleLife.busy} onChange={idleLife.toggle} />
        </Row>
        <Row
          title="Live Governor Snapshot"
          description={`Memory cap: ${String(resources.memory_cap_gb ?? 24)} GB · Active heavy model: ${String(resources.active_heavy_model ?? "none")} · Priority: ${String(resources.current_tier ?? "idle")}`}
        >
          <button type="button" className="jg-btn" onClick={() => void refreshResources()}>
            <RefreshCw size={14} aria-hidden="true" /> Refresh
          </button>
        </Row>
      </Card>
    </div>
  );
}

/* ── 4. Droid Camera Reflex Controls (embedded in Voice & Droid) ─────────── */

type ReflexSettings = { auto_park_enabled: boolean; idle_park_s: number };
type DroidSnapshot = { ok?: boolean; awake?: boolean; estop_active?: boolean; error?: string };

export function DroidReflexControls({ baseUrl }: { baseUrl: string }) {
  const [reflex, setReflex] = useState<ReflexSettings | null>(null);
  const [timeout, setTimeoutDraft] = useState("");
  const [droid, setDroid] = useState<DroidSnapshot | null>(null);
  const [configBusy, setConfigBusy] = useState(true);
  const [motionBusy, setMotionBusy] = useState(true);
  const [reflexStatus, setReflexStatus] = useState("");
  const [motionStatus, setMotionStatus] = useState("");
  const canSaveTimeout = /^[0-9]+$/.test(timeout) && Number(timeout) >= 30 && Number(timeout) <= 3600;

  const loadReflex = useCallback(async (signal?: AbortSignal) => {
    setConfigBusy(true);
    setReflexStatus("");
    try {
      const result = await apiJson<{ reflex?: ReflexSettings }>(`${baseUrl}/v1/droid/reflex`, { signal });
      if (signal?.aborted) return;
      if (!result.ok || !result.data.reflex) throw new Error();
      setReflex(result.data.reflex);
      setTimeoutDraft(String(result.data.reflex.idle_park_s));
    } catch {
      if (!signal?.aborted) {
        setReflex(null);
        setReflexStatus("Camera auto-park settings unavailable.");
      }
    } finally {
      if (!signal?.aborted) setConfigBusy(false);
    }
  }, [baseUrl]);

  const readDroid = useCallback(async (signal?: AbortSignal) => {
    try {
      const result = await apiJson<DroidSnapshot>(`${baseUrl}/v1/droid/status`, { signal });
      if (signal?.aborted) return false;
      if (!result.ok || result.data.ok === false || typeof result.data.awake !== "boolean") throw new Error();
      setDroid(result.data);
      return true;
    } catch {
      if (!signal?.aborted) {
        setDroid(null);
        setMotionStatus("Droid state unavailable.");
      }
      return false;
    }
  }, [baseUrl]);

  const refreshDroid = useCallback(async (signal?: AbortSignal) => {
    setMotionBusy(true);
    setMotionStatus("");
    try {
      await readDroid(signal);
    } finally {
      if (!signal?.aborted) setMotionBusy(false);
    }
  }, [readDroid]);

  useEffect(() => {
    const controller = new AbortController();
    void loadReflex(controller.signal);
    void refreshDroid(controller.signal);
    return () => controller.abort();
  }, [loadReflex, refreshDroid]);

  const saveReflex = async (changes: Partial<ReflexSettings>) => {
    if (configBusy || !reflex) return;
    setConfigBusy(true);
    setReflexStatus("");
    try {
      const result = await apiJson<{ ok?: boolean; error?: string; reflex?: ReflexSettings }>(`${baseUrl}/v1/droid/reflex`, {
        method: "POST",
        body: JSON.stringify(changes),
      });
      if (!result.ok || result.data.ok !== true || !result.data.reflex) {
        setReflexStatus(result.data.error || "Could not save camera auto-park.");
        return;
      }
      setReflex(result.data.reflex);
      if (changes.idle_park_s !== undefined) setTimeoutDraft(String(result.data.reflex.idle_park_s));
      setReflexStatus("Saved camera auto-park settings.");
    } catch {
      setReflexStatus("Could not save camera auto-park.");
    } finally {
      setConfigBusy(false);
    }
  };

  const wakeOrSleep = async () => {
    if (motionBusy || !droid || (!droid.awake && droid.estop_active)) return;
    const wake = !droid.awake;
    setMotionBusy(true);
    setMotionStatus("");
    try {
      const result = await apiJson<DroidSnapshot>(`${baseUrl}/v1/droid/${wake ? "wake" : "sleep"}`, { method: "POST" });
      if (!result.ok || result.data.ok !== true) {
        if (result.data.error?.startsWith("estop_")) {
          setDroid(current => current && { ...current, estop_active: true });
          setMotionStatus("Wake blocked while Emergency Stop is active.");
        } else {
          setMotionStatus(result.data.error || "Droid action failed.");
        }
        return;
      }
      if (await readDroid()) setMotionStatus(wake ? "Droid wake requested." : "Droid sleep requested.");
    } catch {
      setDroid(null);
      setMotionStatus("Could not reach the Droid. Refresh its state before retrying.");
    } finally {
      setMotionBusy(false);
    }
  };

  return (
    <Card title="Droid Camera &amp; Privacy Reflex">
      <Row title="Droid state" description={droid?.estop_active ? "Emergency Stop is active."
        : droid ? (droid.awake ? "Droid is awake." : "Droid reports that its camera is parked.") : "Check the Droid state before operating the camera."}>
        <div className="jg-personal-actions">
          <button type="button" className="jg-btn" onClick={() => void refreshDroid()} disabled={motionBusy}>Refresh Droid state</button>
          <button type="button" className="jg-btn" onClick={() => void wakeOrSleep()}
            disabled={motionBusy || !droid || (!droid.awake && Boolean(droid.estop_active))}>
            <Bot size={14} aria-hidden="true" /> {droid?.awake ? "Sleep & Park Camera" : "Wake Droid"}
          </button>
        </div>
      </Row>
      {motionStatus && <p role="status">{motionStatus}</p>}
      <Row title="Auto-park camera when idle" description="Automatically point the gimbal camera away after inactivity.">
        <Switch name="Auto-park camera" value={reflex?.auto_park_enabled ?? false} disabled={configBusy || !reflex}
          onChange={() => void saveReflex({ auto_park_enabled: !reflex?.auto_park_enabled })} />
      </Row>
      <Row title="Idle auto-park timeout (seconds)" description="Enter 30 to 3600 seconds of inactivity before parking the gimbal.">
        <div className="jg-personal-actions">
          <input className="jg-input" aria-label="Idle auto-park timeout (seconds)" type="number" min={30} max={3600}
            value={timeout} disabled={configBusy || !reflex} onChange={e => setTimeoutDraft(e.target.value)} style={{ width: 96 }} />
          <button type="button" className="jg-btn" disabled={configBusy || !reflex || !canSaveTimeout || Number(timeout) === reflex.idle_park_s}
            onClick={() => void saveReflex({ idle_park_s: Number(timeout) })}>Save</button>
        </div>
      </Row>
      {reflexStatus && <p role="status">{reflexStatus}</p>}
      {!reflex && !configBusy && <button type="button" className="jg-btn" onClick={() => void loadReflex()}>Retry camera auto-park settings</button>}
    </Card>
  );
}

/* ── 5. Remote Devices (SSH & Tailscale) ─────────────────────────────────── */

interface RemoteHostItem {
  alias: string;
  hostname?: string;
  user?: string;
}

interface RemoteDiscovery {
  ok?: boolean;
  error?: string;
  ssh_config_hosts?: Array<{ alias: string; hostname?: string }>;
  tailscale?: {
    error?: string;
    peers?: Array<{ hostname?: string; dns_name?: string; tailscale_ip?: string; online?: boolean }>;
  };
}

interface DiscoveredRoute {
  name: string;
  target: string;
  source: string;
  detail?: string;
}

export function RemoteDevicesSettings({ baseUrl }: { baseUrl: string }) {
  const [hosts, setHosts] = useState<RemoteHostItem[]>([]);
  const [discovered, setDiscovered] = useState<DiscoveredRoute[]>([]);
  const [discoveryWarning, setDiscoveryWarning] = useState("");
  const [targetInput, setTargetInput] = useState("");
  const [aliasInput, setAliasInput] = useState("");
  const [loadingHosts, setLoadingHosts] = useState(true);
  const [hostsError, setHostsError] = useState("");
  const [busy, setBusy] = useState(false);
  const [status, setStatus] = useState("");
  const [error, setError] = useState("");

  const load = useCallback(async (signal?: AbortSignal) => {
    const fallback = "Could not load registered remote hosts.";
    setLoadingHosts(true);
    setHostsError("");
    try {
      const r = await apiJson<{ ok?: boolean; hosts?: RemoteHostItem[]; error?: string }>(
        `${baseUrl}/v1/remote/hosts`, { signal },
      );
      if (signal?.aborted) return;
      if (!r.ok || r.data.ok === false || !Array.isArray(r.data.hosts)) {
        setHostsError(r.data.error || fallback);
        return;
      }
      setHosts(r.data.hosts);
    } catch {
      if (!signal?.aborted) setHostsError(fallback);
    } finally {
      if (!signal?.aborted) setLoadingHosts(false);
    }
  }, [baseUrl]);

  useEffect(() => {
    const controller = new AbortController();
    void load(controller.signal);
    return () => controller.abort();
  }, [load]);

  const discover = async () => {
    if (busy) return;
    setBusy(true);
    setStatus("Discovering SSH and Tailscale routes…");
    setError("");
    setDiscovered([]);
    setDiscoveryWarning("");
    const fallback = "Could not discover SSH and Tailscale routes.";
    try {
      const r = await apiJson<RemoteDiscovery>(`${baseUrl}/v1/remote/discover`);
      if (!r.ok || !r.data.ok) {
        setError(r.data.error || fallback);
        return;
      }
      const items: DiscoveredRoute[] = [];
      for (const host of r.data.ssh_config_hosts ?? []) {
        items.push({ name: host.alias, target: host.alias, source: "SSH config", detail: host.hostname });
      }
      for (const peer of r.data.tailscale?.peers ?? []) {
        const target = peer.dns_name || peer.tailscale_ip || peer.hostname;
        if (target) items.push({
          name: peer.hostname || target,
          target,
          source: "Tailscale",
          detail: [peer.tailscale_ip, peer.online ? "(online)" : "(offline)"].filter(Boolean).join(" "),
        });
      }
      setDiscovered(items);
      setDiscoveryWarning(r.data.tailscale?.error || "");
      setStatus(`Discovered ${items.length} SSH / Tailscale route(s).`);
    } catch {
      setError(fallback);
    } finally {
      setBusy(false);
    }
  };

  const connect = async (target: string, alias?: string) => {
    if (busy || loadingHosts || !target) return;
    setBusy(true);
    setStatus(`Connecting to ${target}…`);
    setError("");
    const fallback = `Could not connect to ${target}.`;
    try {
      const r = await apiJson<{
        ok?: boolean;
        connected?: boolean;
        error?: string;
        registered?: RemoteHostItem;
        ssh_probe?: { error?: string };
      }>(`${baseUrl}/v1/remote/connect`, {
        method: "POST",
        body: JSON.stringify({ target, alias: alias || undefined, probe: true }),
      });
      if (!r.ok || !r.data.ok) {
        setError(r.data.error || fallback);
        return;
      }
      const name = r.data.registered?.alias || target;
      if (r.data.connected) {
        setStatus(`Connected & verified remote host: ${name}`);
        if (alias !== undefined) {
          setTargetInput("");
          setAliasInput("");
        }
      } else {
        setError(r.data.registered
          ? `Registered ${name}, but the SSH probe failed. ${r.data.ssh_probe?.error || ""}`.trim()
          : r.data.ssh_probe?.error || fallback);
      }
      await load();
    } catch {
      setError(fallback);
    } finally {
      setBusy(false);
    }
  };

  const removeHost = async (alias: string) => {
    if (busy || loadingHosts) return;
    setBusy(true);
    setStatus(`Removing ${alias}…`);
    setError("");
    const fallback = `Could not remove ${alias}.`;
    try {
      const r = await apiJson<{ ok?: boolean; error?: string }>(
        `${baseUrl}/v1/remote/hosts/${encodeURIComponent(alias)}`, { method: "DELETE" },
      );
      if (!r.ok || !r.data.ok) {
        setError(r.data.error || fallback);
        return;
      }
      setHosts(current => current.filter(host => host.alias !== alias));
      setStatus(`Removed ${alias}.`);
    } catch {
      setError(fallback);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Remote Devices (SSH &amp; Tailscale)</h1>
        <p>Connect Jaeger to your other machines (like your rack PC) using existing <code>~/.ssh/config</code> profiles or live Tailscale peers.</p>
      </header>

      {error ? <p role="alert">{error}</p> : status && <p role="status">{status}</p>}

      <Card title="Connect a Device">
        <div className="jg-browser-row">
          <input className="jg-input" style={{ flex: "1 1 240px", minWidth: 0 }} aria-label="SSH alias, Tailscale hostname, or IP" placeholder="SSH alias, Tailscale hostname, or IP" disabled={busy} value={targetInput} onChange={(e) => setTargetInput(e.target.value)} />
          <input className="jg-input" style={{ width: 150, minWidth: 0 }} aria-label="Alias (optional)" placeholder="Alias (optional)" disabled={busy} value={aliasInput} onChange={(e) => setAliasInput(e.target.value)} />
          <button type="button" className="jg-btn jg-btn-primary" disabled={busy || loadingHosts || !targetInput.trim()} onClick={() => void connect(targetInput.trim(), aliasInput.trim())}>
            <Laptop size={14} aria-hidden="true" /> Connect
          </button>
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void discover()}>
            <RefreshCw size={14} aria-hidden="true" /> Discover SSH &amp; Tailscale
          </button>
        </div>
      </Card>

      {discoveryWarning && <p>{discoveryWarning}</p>}
      {discovered.length > 0 && (
        <Card title="Discovered Routes">
          {discovered.map((d) => (
            <Row key={`${d.source}-${d.target}`} title={d.name} description={`${d.source}${d.detail ? ` · ${d.detail}` : ""}`}>
              <button type="button" className="jg-btn" aria-label={`Connect & Probe ${d.name}`} disabled={busy || loadingHosts} onClick={() => void connect(d.target)}>
                Connect &amp; Probe
              </button>
            </Row>
          ))}
        </Card>
      )}

      <Card title="Registered Remote Hosts">
        {loadingHosts && <p>Loading registered hosts…</p>}
        {hostsError && (
          <Row title="Registered hosts unavailable" description={<span role="alert">{hostsError}</span>}>
            <button type="button" className="jg-btn" disabled={busy} onClick={() => void load()}>
              <RefreshCw size={14} aria-hidden="true" /> Retry registered hosts
            </button>
          </Row>
        )}
        {!loadingHosts && !hostsError && hosts.length === 0 && (
          <Row title="No remote hosts registered yet" description="Click Discover SSH & Tailscale above to find your machines automatically.">
            <span className="jg-muted">0 hosts</span>
          </Row>
        )}
        {hosts.map((h) => (
          <Row key={h.alias} title={h.alias} description={h.hostname && `${h.user ? `${h.user}@` : ""}${h.hostname}`}>
            <button type="button" className="jg-btn" aria-label={`Remove ${h.alias}`} disabled={busy || loadingHosts} onClick={() => void removeHost(h.alias)}>
              <Trash2 size={14} aria-hidden="true" /> Remove
            </button>
          </Row>
        ))}
      </Card>
    </div>
  );
}

/* ── 6. Real External Agent Importer (/v1/skills/importers) ──────────────── */

interface ImporterSource {
  source: string;
  name?: string;
  skill_count?: number;
  path?: string;
}

export function AgentImporterSettings({ baseUrl }: { baseUrl: string }) {
  const [sources, setSources] = useState<ImporterSource[]>([]);
  const [busy, setBusy] = useState(true);
  const [scanned, setScanned] = useState(false);
  const [output, setOutput] = useState("");
  const [error, setError] = useState("");
  const activeRequest = useRef<AbortController | null>(null);

  const scan = useCallback(async (signal: AbortSignal) => {
    try {
      const r = await apiJson<{ ok?: boolean; sources?: ImporterSource[]; error?: string }>(
        `${baseUrl}/v1/skills/importers`, { signal },
      );
      if (signal.aborted) return;
      if (!r.ok || r.data?.ok !== true || !Array.isArray(r.data.sources)) {
        throw new Error(r.data?.error || "Could not scan for agent setups.");
      }
      setSources(r.data.sources);
      setScanned(true);
      setError("");
    } catch (failure) {
      if (!signal.aborted) {
        setScanned(false);
        setError(failure instanceof Error ? failure.message : "Could not scan for agent setups.");
      }
    }
  }, [baseUrl]);

  const load = useCallback(async () => {
    if (activeRequest.current) return;
    const controller = new AbortController();
    activeRequest.current = controller;
    setBusy(true);
    try {
      await scan(controller.signal);
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        setBusy(false);
      }
    }
  }, [scan]);

  useEffect(() => {
    void load();
    return () => {
      activeRequest.current?.abort();
      activeRequest.current = null;
    };
  }, [load]);

  const runImport = async (source: string, dryRun: boolean) => {
    if (activeRequest.current || !scanned) return;
    const controller = new AbortController();
    activeRequest.current = controller;
    setBusy(true);
    setOutput("");
    setError("");
    try {
      const r = await apiJson<Record<string, unknown>>(`${baseUrl}/v1/skills/import`, {
        method: "POST",
        signal: controller.signal,
        body: JSON.stringify({ source, dry_run: dryRun }),
      });
      if (controller.signal.aborted) return;
      if (!r.ok || r.data?.ok === false || r.data?.found === false) {
        throw new Error(typeof r.data?.error === "string" ? r.data.error : "Could not complete the importer request.");
      }
      if (r.data?.ok !== true || r.data.found !== true || r.data.source !== source || r.data.dry_run !== dryRun ||
          (dryRun && r.data.imported_count !== 0)) {
        throw new Error(dryRun ? "Gateway did not confirm a preview for this source." : "Gateway did not confirm this import. Check the destination before retrying.");
      }
      setOutput(JSON.stringify(r.data, null, 2));
      if (!dryRun) await scan(controller.signal);
    } catch (failure) {
      if (!controller.signal.aborted) {
        const fallback = dryRun ? "Could not preview the import." : "Could not complete the importer request.";
        setError(failure instanceof Error && failure.message ? failure.message : fallback);
      }
    } finally {
      if (activeRequest.current === controller) {
        activeRequest.current = null;
        setBusy(false);
      }
    }
  };

  return (
    <div className="jg-browser-settings">
      <header className="jg-browser-intro">
        <h1>Import from Other Agents</h1>
        <p>Live Hermes-donor migrator: discovers real skills, MCP configs, and instructions installed by other coding agents on this Mac.</p>
      </header>

      <Card title="Detected Agent Setups">
        {error && <p role="status">{error}</p>}
          <Row title={scanned ? "Agent setup scan complete" : busy ? "Checking agent setups…" : "Agent setup scan unavailable"} description={null}>
          <button type="button" className="jg-btn" disabled={busy} onClick={() => void load()}>
            <RefreshCw size={14} aria-hidden="true" /> Rescan
          </button>
        </Row>
        {sources.length === 0 ? (
          scanned && <p>No external agent installations detected.</p>
        ) : (
          sources.map((s) => (
            <Row
              key={s.source}
              title={s.name || s.source}
              description={`${s.path || ""} ${typeof s.skill_count === "number" ? `· ${s.skill_count} skill(s)` : ""}`}
            >
              <div className="jg-personal-actions">
                <button type="button" className="jg-btn" aria-label={`Preview (Dry-Run) for ${s.name || s.source}`} disabled={busy || !scanned} onClick={() => void runImport(s.source, true)}>
                  Preview (Dry-Run)
                </button>
                <button type="button" className="jg-btn jg-btn-primary" aria-label={`Import from ${s.name || s.source}`} disabled={busy || !scanned} onClick={() => void runImport(s.source, false)}>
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
  const [auditError, setAuditError] = useState("");
  const [busy, setBusy] = useState(true);
  const [status, setStatus] = useState("");

  const loadAudit = useCallback(async (signal?: AbortSignal) => {
    setBusy(true);
    setAuditError("");
    try {
      const r = await apiJson<Record<string, unknown>>(`${baseUrl}/v1/system/health-audit`, { signal });
      if (signal?.aborted) return;
      if (!r.ok || typeof r.data.healthy !== "boolean") {
        throw new Error(typeof r.data.error === "string" ? r.data.error : "");
      }
      setAudit(r.data);
    } catch (error) {
      if (!signal?.aborted) {
        setAudit(null);
        const detail = error instanceof Error && error.message ? ` ${error.message}` : "";
        setAuditError(`Could not audit Gateway health.${detail}`);
      }
    } finally {
      if (!signal?.aborted) setBusy(false);
    }
  }, [baseUrl]);

  useEffect(() => {
    const controller = new AbortController();
    void loadAudit(controller.signal);
    return () => controller.abort();
  }, [loadAudit]);

  const runHeal = async () => {
    setBusy(true);
    setStatus("");
    try {
      const r = await apiJson<{ ok?: boolean; actions_taken?: string[]; error?: string }>(`${baseUrl}/v1/system/self-heal`, {
        method: "POST",
        body: JSON.stringify({ restart_if_stale: false }),
      });
      if (!r.ok || r.data.ok !== true) {
        setStatus(r.data.error || "Self-heal failed.");
        return;
      }
      setStatus(`Self-heal complete: ${(r.data.actions_taken ?? []).join(", ") || "no repairs needed"}`);
      await loadAudit();
    } catch {
      setStatus("Could not run self-heal.");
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
      setStatus(r.ok && r.data.ok === true ? r.data.message || "Gateway restart requested." : r.data.error || "Gateway restart failed.");
    } catch {
      setStatus("Could not request a Gateway restart.");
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
      {auditError && <p role="status">{auditError}</p>}

      <Card title="Gateway Self-Health &amp; Recovery">
        <Row
          title={auditError ? "Gateway health unavailable" : healthy === null ? "Checking Gateway health…" : healthy ? "Gateway Healthy" : "Attention Needed"}
          description={issues.length ? issues.map((i) => `[${i.severity}] ${i.summary}`).join(" · ")
            : healthy ? "SQLite stores, tools, sandbox, and runtime checks passed." : null}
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
