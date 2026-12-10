import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { type AgentSettings, type Model, type Settings, type State, type Tool } from "./App";
import { api } from "./api";
import { Icon } from "./app-shell/AppShell";
import { isStudioCanonicalWsEnabled, isStudioOperatorHostAvailable } from "./canonical/wsTransportFlag";
import { ChatAdd } from "./ChatAdd";
import {
  classifyModelProvider,
  groupChatModels,
  isLocalProviderOrModel,
  type ModelResidency,
} from "./chatModelGroups";
import { accessLevel, type Access } from "./access";

export type ChatMenu = "" | "add" | "models" | "voice" | "tools" | "permissions";

const ACCESS: [Access, string, string][] = [
  ["chat", "Chat only", "No tools: it can only talk"],
  ["read", "Read only", "Tools that look things up; none that change or send anything"],
  ["full", "Full access", "Enable available tools under the robot’s permission policy"],
];
const ACCESS_NAME: Record<Access, string> = { chat: "Chat only", read: "Read only", full: "Full access", custom: "Custom access" };

export function ChatControls({ settings, state, menu, onMenu, onSaved, onAttach, onPage, attachmentBudget = 16000, leftSlot }: {
  attachmentBudget?: number;
  settings: Settings; state: State; menu: ChatMenu; onMenu: (menu: ChatMenu) => void;
  /** Text to put at the end of the message being written, and opening one of the app's pages: for the "+" menu. */
  onAttach: (text: string) => boolean | void; onPage: (id: string) => void;
  onSaved: (settings: Settings, state: State) => void;
  leftSlot?: ReactNode;
}) {
  const root = useRef<HTMLDivElement>(null);
  const modelSearch = useRef<HTMLInputElement>(null);
  const settingsRef = useRef(settings);
  settingsRef.current = settings;
  const [draft, setDraft] = useState(settings);
  const [models, setModels] = useState<Model[]>([]);
  const [tools, setTools] = useState<Tool[]>([]);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [filter, setFilter] = useState("");
  const [residencyScope, setResidencyScope] = useState<"all" | ModelResidency>("all");
  const bareGatewayMode = isStudioCanonicalWsEnabled() && !isStudioOperatorHostAvailable();
  useEffect(() => {
    if (bareGatewayMode) return;
    let active = true;
    api<Tool[]>("/api/tools").then(t => { if (active) setTools(t); }).catch(() => { if (active) setTools([]); });
    return () => { active = false; };
  }, [bareGatewayMode, settings.agent.disabled_tools, settings.integrations]);
  useEffect(() => {
    if (!menu) return;
    let active = true;
    setLoading(true); setError(""); setNotice(""); setFilter(""); setResidencyScope("all");
    const fetchModelsList = async (): Promise<Model[]> => {
      if (bareGatewayMode) {
        const res = await api<{ models?: Model[] }>("/v1/models");
        return (res.models || []).map(row => ({ ...row, source: row.provider || row.source || "Gateway" }));
      }
      return api<Model[]>("/api/models");
    };
    Promise.all([
      bareGatewayMode ? Promise.resolve(settingsRef.current) : api<Settings>("/api/settings"),
      menu === "models" ? fetchModelsList() : Promise.resolve([]),
      !bareGatewayMode && (menu === "tools" || menu === "permissions") ? api<Tool[]>("/api/tools") : Promise.resolve(null),
    ]).then(([s, m, t]) => { if (active) { setDraft(s); setModels(m); if (t) setTools(t); } })
      .catch(e => { if (active) setError(e.message); })
      .finally(() => { if (active) setLoading(false); });
    const outside = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) onMenu(""); };
    const escape = (e: KeyboardEvent) => {
      if (e.key === "Escape") { root.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]')?.focus(); onMenu(""); }
    };
    document.addEventListener("pointerdown", outside); document.addEventListener("keydown", escape);
    return () => { active = false; document.removeEventListener("pointerdown", outside); document.removeEventListener("keydown", escape); };
  }, [bareGatewayMode, menu, onMenu]);
  const blocked = saving || loading || state.status === "working" || state.status === "starting" || state.queued > 0;
  const changeAgent = (patch: Partial<AgentSettings>) => setDraft(d => ({ ...d, agent: { ...d.agent, ...patch } }));
  const changeVoice = (patch: Partial<Settings["voice"]>) => setDraft(d => ({ ...d, voice: { ...d.voice, ...patch } }));
  async function save(patch: { agent?: Partial<AgentSettings>; voice?: Partial<Settings["voice"]> }) {
    setSaving(true); setError(""); setNotice("");
    try {
      if (bareGatewayMode && patch.agent?.model) {
        const selected = await api<{ active?: string }>("/v1/models/select", { model: patch.agent.model });
        const nextModel = selected.active || patch.agent.model;
        const meta = classifyModelProvider({ id: nextModel, source: "" });
        const nextSettings = { ...draft, agent: { ...draft.agent, model: nextModel, provider: meta.providerKey } };
        const nextState = { ...state, model: nextModel, provider: meta.providerKey };
        setDraft(nextSettings); onSaved(nextSettings, nextState);
        setNotice("Saved. Ready for your next message.");
        return;
      }
      const result = await api<{settings: Settings; state: State; restarted: boolean}>("/api/chat/settings", patch);
      const wsMode = isStudioCanonicalWsEnabled();
      // In canonical WS mode, Gateway /v1/models/select already applied the change synchronously;
      // do not let legacy operator runtime restart status ("starting") lock out the WS chat UI.
      const mergedState = wsMode
        ? {
            ...result.state,
            ready: state.ready,
            status: state.status,
            session: state.session || result.state.session,
            model: result.state.model || patch.agent?.model || state.model,
          }
        : result.state;
      setDraft(result.settings); onSaved(result.settings, mergedState);
      setNotice(!wsMode && result.restarted ? "Applying your selection. Chat stays here while the agent loads." : "Saved. Ready for your next message.");
    } catch (e) { setError((e as Error).message); }
    finally { setSaving(false); }
  }
  const toggle = (next: ChatMenu) => onMenu(menu === next ? "" : next);
  const local = isLocalProviderOrModel(state.provider, state.model);
  const allGroupedSections = useMemo(() => groupChatModels(models, "", "all", state.model), [models, state.model]);
  const localCount = allGroupedSections.find(s => s.residency === "local")?.count ?? 0;
  const cloudCount = allGroupedSections.find(s => s.residency === "cloud")?.count ?? 0;
  const visibleSections = useMemo(
    () => groupChatModels(models, filter, residencyScope, state.model),
    [models, filter, residencyScope, state.model],
  );
  const selectModelOption = (m: Model) => {
    const isManagedGatewayPrefix = /^(gguf|mlx|omlx|ollama|gemini|anthropic|openai|openrouter|xai|deepseek):/i.test(m.id);
    const agentPatch = m.path && !isManagedGatewayPrefix
      ? { provider: "llama_cpp", model: m.id, model_path: m.path, base_url: "", api_key_env: "" }
      : { model: m.id, model_path: "" };
    return save({ agent: agentPatch });
  };
  const refreshModelsList = async () => {
    try {
      setError("");
      if (bareGatewayMode) {
        const res = await api<{ models?: Model[] }>("/v1/models");
        setModels((res.models || []).map(row => ({ ...row, source: row.provider || row.source || "Gateway" })));
        return;
      }
      setModels(await api<Model[]>("/api/models/discover", {}));
    } catch (e) {
      setError((e as Error).message);
    }
  };
  // The access level, from the settings alone where it can be told (chat only, full), and from the tool list for read only.
  const notRead = tools.filter(t => t.side_effect !== "read").map(t => t.name);
  const access = accessLevel(draft.agent, tools);
  const shownAccess = accessLevel(settings.agent, tools);
  const isGatewayDefault = state.product === 'jaeger-ai' && shownAccess === 'full';
  const shownLabel = isGatewayDefault ? 'Permissions' : ACCESS_NAME[shownAccess];
  const accessAria = isGatewayDefault ? 'Agent access: Gateway permissions' : `Agent access: ${ACCESS_NAME[shownAccess]}`;
  const speaking = settings.voice.enabled && settings.voice.speak_replies !== false;
  return <div className="chat-controls" ref={root}>
    <button type="button" className="composer-icon" aria-label="Add to the message" title="Add files, tools, skills, or integrations" aria-expanded={menu === "add" || menu === "tools"} onClick={() => toggle("add")}><Icon name="plus" /></button>
    {leftSlot}
    <button type="button" className="composer-access" data-level={isGatewayDefault ? "gateway" : shownAccess} aria-label={accessAria} title={isGatewayDefault ? "Gateway permissions · click to adjust" : `${shownLabel} · click to adjust`} aria-expanded={menu === "permissions"} onClick={() => toggle("permissions")}>{shownLabel}</button>
    <button type="button" className="composer-model" aria-label={`${local ? "Local " : ""}${state.model || "Choose model"} — Choose chat model`} title={state.model ? `Model: ${state.model} (${local ? "Local" : state.provider})` : "Choose chat model"} aria-expanded={menu === "models"} onClick={() => toggle("models")}>
      {local ? <span className="chat-runtime">Local</span> : null}
      <span className="chat-model-name">{state.model || "Choose model"}</span>
      <span className="chat-model-caret" aria-hidden="true">⌄</span>
    </button>
    <button type="button" className={`composer-icon chat-voice ${speaking ? "on" : ""}`} aria-label="Chat voice controls" title={speaking ? "Speaking on · click for voice controls" : "Speaking off · click for voice controls"} aria-expanded={menu === "voice"} onClick={() => toggle("voice")}><Icon name="audio" /></button>
    {menu && <div className="chat-popover" data-menu={menu} role="dialog" aria-label={{add:"Add", models:"Chat model", voice:"Chat voice", tools:"Chat tools", permissions:"Chat permissions"}[menu]}>
      <header><strong>{{add:"Add", models:"Model & response", voice:"Voice & speaking", tools:"Tools & integrations", permissions:"Agent controls"}[menu]}</strong><button type="button" aria-label="Close chat controls" onClick={() => onMenu("")}><Icon name="close" /></button></header>
      {loading ? <p>Loading…</p> : <>
        {menu === "add" && <ChatAdd budget={attachmentBudget} onAttach={onAttach} onPage={onPage} onTools={() => onMenu("tools")} onClose={() => onMenu("")} />}
        {menu === "models" && <>
          <label>Search models<input ref={modelSearch} value={filter} onChange={e => setFilter(e.target.value)} placeholder="Search by model or provider (local, cloud, ollama, gemini…)" /></label>
          {filter && <button type="button" onClick={() => { setFilter(""); modelSearch.current?.focus(); }}>Clear model search</button>}
          {(localCount > 0 || cloudCount > 0) && (
            <div className="chat-model-scope" role="group" aria-label="Filter models by local or cloud">
              <button type="button" aria-pressed={residencyScope === "all"} onClick={() => setResidencyScope("all")}>All ({localCount + cloudCount})</button>
              <button type="button" aria-pressed={residencyScope === "local"} onClick={() => setResidencyScope("local")}>Local ({localCount})</button>
              <button type="button" aria-pressed={residencyScope === "cloud"} onClick={() => setResidencyScope("cloud")}>Cloud ({cloudCount})</button>
            </div>
          )}
          <div className="chat-options chat-model-groups">
            {visibleSections.length === 0 ? (
              <p className="dim">No matching chat models found.</p>
            ) : (
              visibleSections.map(section => (
                <div key={section.residency} className="chat-model-section" data-residency={section.residency}>
                  <div className="chat-model-section-head">
                    <span>{section.title}</span>
                    <small>{section.count}</small>
                  </div>
                  {section.groups.map(group => (
                    <div key={`${section.residency}:${group.providerKey}`} className="chat-model-provider-group" data-provider={group.providerKey}>
                      <div className="chat-model-provider-head">{group.providerLabel}</div>
                      {group.models.map(m => {
                        const isActive = m.id === state.model;
                        const detail = [
                          typeof m.size_gb === "number" && m.size_gb > 0 ? `${m.size_gb.toFixed(1)} GB` : "",
                          isActive ? "✓" : "",
                        ].filter(Boolean).join(" ");
                        return (
                          <button
                            type="button"
                            disabled={blocked}
                            key={`${m.source}:${m.id}`}
                            aria-pressed={isActive}
                            onClick={() => void selectModelOption(m)}
                          >
                            <span>{m.id}</span>
                            {detail ? <small>{detail}</small> : null}
                          </button>
                        );
                      })}
                    </div>
                  ))}
                </div>
              ))
            )}
          </div>
          <button type="button" disabled={loading || saving} onClick={() => void refreshModelsList()}>Refresh provider models</button>
          {state.product === 'jaeger-ai' ? <button type="button" onClick={()=>{onMenu('');onPage('models');}}>Providers, routing & model settings</button> : <details><summary>Model configuration</summary>
            <label>Provider<select value={draft.agent.provider} onChange={e => changeAgent({provider:e.target.value, model_path:["llama_cpp","mlx"].includes(e.target.value) ? draft.agent.model_path : ""})}>{["llama_cpp","mlx","openai","ollama","lmstudio","anthropic","gemini"].map(p=><option key={p}>{p}</option>)}</select></label>
            <label>Model ID<input value={draft.agent.model} onChange={e=>changeAgent({model:e.target.value})} /></label>
            <label>Local model path<input value={draft.agent.model_path} onChange={e=>changeAgent({model_path:e.target.value})} /></label>
            <label>Provider endpoint<input value={draft.agent.base_url} onChange={e=>changeAgent({base_url:e.target.value})} /></label>
            <label>API key environment variable<input value={draft.agent.api_key_env} onChange={e=>changeAgent({api_key_env:e.target.value})} /></label>
          <div className="chat-field-row"><label>Reply tokens<input type="number" min="1" value={draft.agent.max_tokens} onChange={e=>changeAgent({max_tokens:Number(e.target.value)})} /></label><label>Temperature<input type="number" min="0" max="2" step="0.1" value={draft.agent.temperature} onChange={e=>changeAgent({temperature:Number(e.target.value)})} /></label></div>
          <button type="button" className="primary" disabled={blocked} onClick={()=>save({agent:{provider:draft.agent.provider,model:draft.agent.model,model_path:draft.agent.model_path,base_url:draft.agent.base_url,api_key_env:draft.agent.api_key_env,max_tokens:draft.agent.max_tokens,temperature:draft.agent.temperature}})}>Apply model settings</button>
          </details>}
        </>}
        {menu === "voice" && <>
          <label className="chat-toggle"><span>Speak replies</span><input type="checkbox" checked={draft.voice.enabled && draft.voice.speak_replies !== false} disabled={blocked} onChange={e=>save({voice:{speak_replies:e.target.checked}})} /></label>
          <details><summary>Voice & microphone settings</summary>
          <label>Voice<input list="chat-voices" value={draft.voice.voice} onChange={e=>changeVoice({voice:e.target.value})} /></label>
          <datalist id="chat-voices">{["af_heart","af_bella","af_nicole","af_sarah","af_sky","am_adam","am_michael","bf_emma","bf_isabella","bm_george","bm_lewis"].map(v=><option key={v} value={v}/>)}</datalist>
          <label className="chat-toggle"><span>Live microphone</span><input type="checkbox" checked={draft.voice.microphone_enabled} onChange={e=>changeVoice({microphone_enabled:e.target.checked})} /></label>
          <button type="button" className="primary" disabled={blocked} onClick={()=>save({voice:{enabled:true,voice:draft.voice.voice,microphone_enabled:draft.voice.microphone_enabled}})}>Apply voice settings</button>
          </details>
        </>}
        {menu === "permissions" && <>
          <small>Choose which tools can run. Enabled tools may write locally; external and hardware actions still require their permissions.</small>
          <div className="chat-options chat-access">
            {ACCESS.map(([level, title, hint]) => <button type="button" key={level} disabled={blocked} aria-pressed={access === level} data-level={level}
              onClick={() => save({agent: level === "chat" ? {tools_enabled: false, read_only_tools:false} : {tools_enabled: true, read_only_tools:level === "read", disabled_tools: level === "read" ? notRead : []}})}>
              <span><b>{title}</b><small>{hint}</small></span><span>{access === level ? "✓" : ""}</span></button>)}
          </div>
          {access === "custom" ? <small>Custom: {draft.agent.disabled_tools.length} tools are off. Choose them under + → Tools.</small> : null}
          <details><summary>Task limits & helpers</summary>
          <label className="chat-toggle"><span>Allow delegation</span><input type="checkbox" checked={draft.agent.helpers_enabled} onChange={e=>changeAgent({helpers_enabled:e.target.checked})}/></label>
          <label>Tool calls per turn<input type="number" min="1" value={draft.agent.max_tool_calls} onChange={e=>changeAgent({max_tool_calls:Number(e.target.value)})}/></label>
          {state.product !== 'jaeger-ai' && <label>Turn timeout (seconds)<input type="number" min="1" value={draft.agent.turn_timeout_s} onChange={e=>changeAgent({turn_timeout_s:Number(e.target.value)})}/></label>}
          {state.product === 'jaeger-ai' && <small>Gateway permissions, model budgets and resource limits remain authoritative.</small>}
          <small>Existing tool permissions and explicit integration grants still apply.</small>
          <button type="button" className="primary" disabled={blocked} onClick={()=>save({agent:{tools_enabled:draft.agent.tools_enabled,helpers_enabled:draft.agent.helpers_enabled,max_tool_calls:draft.agent.max_tool_calls,turn_timeout_s:draft.agent.turn_timeout_s}})}>Apply agent controls</button>
          </details>
        </>}
        {menu === "tools" && <>
          <label>Search tools<input value={filter} onChange={e=>setFilter(e.target.value)}/></label>
          <div className="chat-tool-list">{tools.filter(t=>t.name.toLowerCase().includes(filter.toLowerCase())).map(t=><label className="chat-toggle" key={t.name}><span title={t.description}>{t.name}<small>{t.permission} · {t.available ? t.side_effect : "Unavailable"}</small></span><input type="checkbox" disabled={!t.available} checked={!draft.agent.disabled_tools.includes(t.name)} onChange={e=>changeAgent({disabled_tools:e.target.checked ? draft.agent.disabled_tools.filter(n=>n!==t.name) : [...draft.agent.disabled_tools,t.name]})}/></label>)}</div>
          <small>{draft.integrations.length} configured integration(s). This list includes granted integration tools. Applying a custom selection replaces Read only access.</small>
          <button type="button" className="primary" disabled={blocked} onClick={()=>save({agent:{disabled_tools:draft.agent.disabled_tools,read_only_tools:false}})}>Apply tool selection</button>
        </>}
      </>}
      {state.status === "working" && <small>Finish or stop the current task before applying changes.</small>}
      {error && <p className="error" role="alert">{error}</p>}{notice && <p className="dim" role="status">{notice}</p>}
    </div>}
  </div>;
}
