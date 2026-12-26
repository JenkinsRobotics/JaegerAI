// Adapted from Hermes Agent desktop app/agent-settings/{directory,overview}.tsx
// Copyright (c) 2025 Nous Research. MIT notice in agents.css.
import React, {useEffect, useRef, useState} from 'react';
import type {PageProps} from './shared';
import type {BotDmThreadResult, BotExchangeRecord, BotProfileRecord, NavigationAgent, SubagentRun, TaskBoardAttachment, TaskBoardComment, TaskBoardCommentKind, TaskBoardEvent, TaskBoardItem, TaskBoardMoveAction, TaskBoardNotification, TaskBoardReview, TaskLedgerStatus} from '../gateway/types';
import {ObjectivesSection} from './objectives';
import './agents.css';
import {panels,TeamPanel} from './specialist';
import {IdentityEditor, IdentityFields} from './native-identity';

type Agent = NavigationAgent;
type RecordData = Record<string,unknown>;
const record = (v:unknown):v is RecordData => !!v && typeof v==='object' && !Array.isArray(v);
const text = (v:unknown) => typeof v==='string' ? v.trim() : '';
// Optional destinations.read('agents', {}) -> {sections:string[], agents:[{id, machine, isDefault, section}]}.
// read('agents',{agentId}) -> {agentId, overview:{[field below]: safe display label or count}}.
// Never return raw instructions, credentials, provider configuration or transcripts.
// action('agents','createSection',{name}) -> {section:name}; 'importAgent',{} opens a
// host-owned picker and confirmation, returning {agentId} or {cancelled:true}.
const groups = [
  ['Who it is', [['name','Name'],['instructions','Instructions'],['style','Conversation style'],['voice','Voice']]],
  ['How it thinks', [['model','AI model'],['memory','Memory'],['usage','Usage']]],
  ['What it can use', [['connections','Connected apps'],['skills','Skills'],['actions','Actions'],['plugins','Plugins'],['browser','Browser'],['messaging','Messaging']]],
  ['How it works on its own', [['routines','Routines'],['approvals','Approvals']]],
  ['Advanced', [['workspace','Workspace'],['limits','Limits']]],
] as const;

function Overview({agent,gateway}:{agent:Agent;gateway:PageProps['gateway']}) {
  const [data,setData]=useState<RecordData|null>();
  const [attempt,retry]=useState(0);
  useEffect(()=>{
    let active=true;
    setData(undefined);
    async function load(){
      try {
        const result=await gateway.destinations?.read('agents',{agentId:agent.id});
        if(result?.agentId!==agent.id || !record(result.overview)) throw Error();
        if(active) setData(result.overview);
      } catch { if(active) setData(null); }
    }
    void load();
    return ()=>{active=false};
  },[gateway,agent.id,attempt]);
  return <div className="agent-overview-stack">
    {groups.map(([title,fields])=>{
      const rows=fields.map(([key,label])=>{
        const v=key==='name'?agent.name:data?.[key];
        const value=typeof v==='number' && Number.isFinite(v)?String(v):text(v);
        return value && <div key={key} className="agent-overview-row">{label}<span className="agent-overview-row-value" title={value}>{value}</span></div>;
      });
      return rows.some(Boolean) && <section key={title}><h2>{title}</h2>{rows}</section>;
    })}
    {!data && <div role="status">{data===undefined?'Loading agent details…':<>Additional agent details unavailable. <button onClick={()=>retry(i=>i+1)}>Retry</button></>}</div>}
  </div>;
}

type PaperclipAdapterRow = {
  adapter_type: string;
  label: string;
  billing_type?: string;
  description?: string;
  probe?: { available?: boolean; binary_or_url?: string; detail?: string };
};

function PaperclipAdaptersSection({gateway}: {gateway: PageProps['gateway']}) {
  const [adapters, setAdapters] = useState<PaperclipAdapterRow[] | null>(null);
  const [probing, setProbing] = useState<string>('');
  const [importNote, setImportNote] = useState<string>('');
  const fileRef = useRef<HTMLInputElement>(null);

  async function loadAdapters() {
    try {
      const d = await gateway?.listAdapters?.();
      if (d && Array.isArray(d.adapters)) setAdapters(d.adapters as PaperclipAdapterRow[]);
      else setAdapters([]);
    } catch {
      setAdapters([]);
    }
  }

  useEffect(() => { void loadAdapters(); }, [gateway]);

  async function reprobe(adapterType: string) {
    setProbing(adapterType);
    try {
      await gateway?.probeAdapter?.(adapterType);
      await loadAdapters();
    } finally {
      setProbing('');
    }
  }

  async function handleImportFile(file: File) {
    setImportNote('');
    try {
      const raw = JSON.parse(await file.text()) as Record<string, unknown>;
      const d = await gateway?.importAgentProfile?.(raw);
      const profile = d?.profile as { name?: string } | undefined;
      setImportNote(d?.ok ? `Imported agent profile "${profile?.name || 'ok'}".` : (String(d?.error || '') || 'Import failed.'));
    } catch {
      setImportNote('Invalid JSON agent profile file.');
    }
  }

  if (!adapters || adapters.length === 0) return null;
  return (
    <section>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 12 }}>
        <h2>3rd-Party Agent Adapters <small>{adapters.length}</small></h2>
        <div>
          <input ref={fileRef} type="file" accept=".json" style={{ display: 'none' }} onChange={e => { const f = e.target.files?.[0]; if (f) void handleImportFile(f); e.target.value = ''; }} />
          <button type="button" onClick={() => fileRef.current?.click()}>Import JSON profile…</button>
        </div>
      </div>
      {importNote && <p role="status">{importNote}</p>}
      <div className="agent-directory-grid">
        {adapters.map(a => {
          const ok = a.probe?.available === true;
          return (
            <div key={a.adapter_type} className="agent-directory-card" style={{ cursor: 'default' }}>
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', width: '100%', gap: 8 }}>
                <div>
                  <div style={{ fontWeight: 600 }}>{a.label || a.adapter_type}</div>
                  <div style={{ fontSize: 12, opacity: 0.65 }}>{a.probe?.binary_or_url || a.description || a.adapter_type}</div>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: 12, color: ok ? '#34d399' : '#9ca3af', whiteSpace: 'nowrap' }}>
                    {ok ? '● Ready' : '○ Offline'}
                  </span>
                  <button type="button" disabled={probing === a.adapter_type} onClick={() => void reprobe(a.adapter_type)}>
                    {probing === a.adapter_type ? '…' : 'Probe'}
                  </button>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function formatTs(ts: number | null): string {
  if (!ts || !Number.isFinite(ts)) return "";
  const ms = ts > 1e12 ? ts : ts * 1000;
  try {
    return new Date(ms).toLocaleTimeString([], {hour: "2-digit", minute: "2-digit", second: "2-digit"});
  } catch {
    return "";
  }
}


function BotTeamSection({gateway, go, query, overview}: {query:string; overview:boolean; gateway: PageProps["gateway"]; go: PageProps["go"]}) {
  const [bots, setBots] = useState<BotProfileRecord[] | null>();
  const [includeDisabled, setIncludeDisabled] = useState(false);
  const [selectedId, setSelectedId] = useState("");
  const [tab, setTab] = useState<"dm" | "exchanges" | "profile" | typeof panels[number]>("dm");
  const [dmThread, setDmThread] = useState<BotDmThreadResult | null>(null);
  const [dmLoading, setDmLoading] = useState(false);
  const [dmText, setDmText] = useState("");
  const [dmMode, setDmMode] = useState<"work" | "consult">("work");
  const [peerId, setPeerId] = useState("");
  const [exchanges, setExchanges] = useState<BotExchangeRecord[]>([]);
  const [exLoading, setExLoading] = useState(false);
  const [exText, setExText] = useState("");
  const [exDispatch, setExDispatch] = useState(true);
  const [showNew, setShowNew] = useState(false);
  const [formBotId, setFormBotId] = useState("");
  const [formName, setFormName] = useState("");
  const [formSpecialty, setFormSpecialty] = useState("");
  const [formModel, setFormModel] = useState("");
  const [formInstructions, setFormInstructions] = useState("");
  const [formApproval, setFormApproval] = useState("full_access");
  const [formEnabled, setFormEnabled] = useState(true);
  const [busy, setBusy] = useState("");
  const [notice, setNotice] = useState("");
  const [err, setErr] = useState("");
  const [tick, setTick] = useState(0);

  const canList = typeof gateway.listBots === "function";

  useEffect(() => {
    if (!canList) {
      setBots(null);
      return;
    }
    let active = true;
    async function load() {
      try {
        const list = await gateway.listBots!({includeDisabled});
        if (active) setBots(list);
      } catch {
        if (active) setBots(null);
      }
    }
    void load();
    return () => { active = false; };
  }, [gateway, canList, includeDisabled, tick]);

  const selectedBot = bots?.find((b) => b.bot_id === selectedId) ?? null;

  useEffect(() => {
    if (!selectedBot) return;
    setFormBotId(selectedBot.bot_id);
    setFormName(selectedBot.name);
    setFormSpecialty(selectedBot.specialty);
    setFormModel(selectedBot.model_override);
    setFormInstructions(selectedBot.instructions);
    setFormApproval(selectedBot.approval_level || "full_access");
    setFormEnabled(selectedBot.enabled);
  }, [selectedBot]);

  useEffect(() => {
    if (!selectedId || tab !== "dm" || typeof gateway.getBotMessages !== "function") {
      return;
    }
    let active = true;
    setDmLoading(true);
    async function loadDm() {
      try {
        const res = await gateway.getBotMessages!(selectedId, {limit: 60});
        if (active) {
          setDmThread(res);
          setErr("");
        }
      } catch (e) {
        if (active) {
          setDmThread(null);
          setErr(e instanceof Error && e.message ? e.message : "Could not load bot DM thread.");
        }
      } finally {
        if (active) setDmLoading(false);
      }
    }
    void loadDm();
    return () => { active = false; };
  }, [gateway, selectedId, tab, tick]);

  useEffect(() => {
    if (!selectedId || tab !== "exchanges") return;
    const others = (bots ?? []).filter((b) => b.bot_id !== selectedId);
    if (!peerId || peerId === selectedId || !others.some((b) => b.bot_id === peerId)) {
      if (others.length > 0) setPeerId(others[0].bot_id);
      else setPeerId("");
    }
  }, [bots, selectedId, peerId, tab]);

  useEffect(() => {
    if (!selectedId || !peerId || tab !== "exchanges" || typeof gateway.listBotExchanges !== "function") {
      return;
    }
    let active = true;
    setExLoading(true);
    async function loadEx() {
      try {
        const res = await gateway.listBotExchanges!(selectedId, peerId, {limit: 50});
        if (active) {
          setExchanges(res.exchanges);
          setErr("");
        }
      } catch (e) {
        if (active) {
          setExchanges([]);
          setErr(e instanceof Error && e.message ? e.message : "Could not load bot-to-bot exchanges.");
        }
      } finally {
        if (active) setExLoading(false);
      }
    }
    void loadEx();
    return () => { active = false; };
  }, [gateway, selectedId, peerId, tab, tick]);

  if (!canList) return null;

  async function handleSaveBot(e: React.FormEvent, isCreate: boolean) {
    e.preventDefault();
    if (!gateway.upsertBot || !formName.trim()) return;
    setBusy("save");
    setErr("");
    setNotice("");
    try {
      const saved = await gateway.upsertBot({
        bot_id: isCreate ? (formBotId.trim() || undefined) : selectedId,
        name: formName.trim(),
        specialty: formSpecialty.trim(),
        model_override: formModel.trim(),
        instructions: formInstructions,
        approval_level: formApproval,
        enabled: formEnabled,
      });
      setNotice(isCreate ? "Created bot @" + saved.bot_id + "." : "Updated @" + saved.bot_id + ".");
      setShowNew(false);
      setSelectedId(saved.bot_id);
      setTick((t) => t + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : "Could not save bot profile.");
    } finally {
      setBusy("");
    }
  }

  async function handleDeleteBot(botId: string) {
    if (!gateway.deleteBot) return;
    setBusy("delete");
    setErr("");
    setNotice("");
    try {
      await gateway.deleteBot(botId);
      setNotice("Removed @" + botId + ".");
      setSelectedId("");
      setDmThread(null);
      setTick((t) => t + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : "Could not delete bot.");
    } finally {
      setBusy("");
    }
  }

  async function handleSendDm(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedId || !gateway.sendBotDm || !dmText.trim()) return;
    setBusy("dm");
    setErr("");
    setNotice("");
    try {
      const res = await gateway.sendBotDm(selectedId, {message: dmText.trim(), mode: dmMode});
      setDmText("");
      setNotice("Sent 1-on-1 DM to @" + selectedId + " (" + res.action + ").");
      setTick((t) => t + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : "Could not send DM.");
    } finally {
      setBusy("");
    }
  }

  async function handleSendExchange(e: React.FormEvent) {
    e.preventDefault();
    if (!selectedId || !peerId || !gateway.sendBotMessage || !exText.trim()) return;
    setBusy("exchange");
    setErr("");
    setNotice("");
    try {
      await gateway.sendBotMessage({
        source_bot_id: selectedId,
        target_bot_id: peerId,
        text: exText.trim(),
        dispatch: exDispatch,
      });
      setExText("");
      setNotice("Sent direct message @" + selectedId + " -> @" + peerId + ".");
      setTick((t) => t + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : "Could not send bot-to-bot message.");
    } finally {
      setBusy("");
    }
  }

  function openNewForm() {
    setTab('dm'); setDmThread(null); setDmText(''); setExText(''); setExchanges([]); setPeerId('');
    setShowNew((v) => !v);
    setSelectedId("");
    setFormBotId("");
    setFormName("");
    setFormSpecialty("");
    setFormModel("");
    setFormInstructions("");
    setFormApproval("ask");
    setFormEnabled(true);
    setErr("");
    setNotice("");
  }

  const otherBots = (bots ?? []).filter((b) => b.bot_id !== selectedId);
  const teamBots = (bots ?? []).filter(b => b.kind !== 'runner' && !b.is_chief);
  const matches = (b:BotProfileRecord) => [b.name,b.role,b.bot_id,b.specialty,...(b.aliases||[])].join(' ').toLowerCase().includes(query.toLowerCase());
  if(overview) return <section><h2>Overview</h2>{bots===undefined?<p role="status">Loading…</p>:bots===null?<p role="alert">Team unavailable.</p>:<>
    <p>{teamBots.length} agents · {teamBots.filter(b=>b.running_agent_id).length} working · {teamBots.reduce((n,b)=>n+b.waiting_count,0)} questions</p>
    {teamBots.map(b=><p key={b.bot_id}><strong>{b.name}</strong> · {b.status_line||b.presence}</p>)}
  </>}</section>;
  const runnerBots = (bots ?? []).filter((b) => b.kind === "runner");

  function renderBotCard(b: BotProfileRecord) {
    const isSelected = selectedId === b.bot_id;
    const cardClass = "bot-team-card" + (isSelected ? " selected" : "") + (!b.enabled ? " disabled" : "");
    const roleLabel = b.role && b.role.toLowerCase() !== b.name.toLowerCase() ? b.role : b.specialty;
    const metaParts = [
      "@" + b.bot_id,
      roleLabel,
      b.model_override,
    ].filter(Boolean);
    return (
      <button
        key={b.bot_id}
        type="button"
        className={cardClass}
        onClick={() => {
          setShowNew(false);
          setTab('dm'); setDmThread(null); setDmText(''); setExText(''); setExchanges([]); setPeerId('');
          setSelectedId(isSelected ? "" : b.bot_id);
          setNotice("");
          setErr("");
        }}
      >
        <span className="bot-team-avatar" style={{background: b.color}} aria-hidden>
          {Array.from(b.name)[0]?.toUpperCase() || "B"}
        </span>
        <span className="bot-team-copy">
          <span className="bot-team-head">
            <strong>{b.name}</strong>
            <span className={"bot-team-presence presence-" + b.presence}>{b.presence}</span>
            {b.kind === "runner" && <span className="bot-team-badge">runner</span>}
            {!b.enabled && <span className="bot-team-badge">disabled</span>}
            {b.waiting_count > 0 && <span className="bot-team-badge waiting">{b.waiting_count} waiting</span>}
          </span>
          <span className="bot-team-meta">
            {metaParts.join(" · ")}
          </span>
          {(b.last_message || b.status_line) && (
            <span className="bot-team-preview">{b.last_message || b.status_line}</span>
          )}
        </span>
      </button>
    );
  }

  return (
    <section className="bot-team-section">
      <div className="subagent-section-head">
        <h2>My Team <small>{teamBots.length}</small></h2>
        <div className="subagent-filters">
          <label className="bot-team-toggle">
            <input type="checkbox" checked={includeDisabled} onChange={(e) => setIncludeDisabled(e.target.checked)} />
            Show disabled
          </label>
          <button type="button" onClick={openNewForm}>{showNew ? "Close form" : "＋ Create agent"}</button>
          <button type="button" onClick={() => setTick((t) => t + 1)}>Refresh</button>
        </div>
      </div>

      {notice && <p role="status" className="subagent-notice">{notice}</p>}
      {err && <p role="alert">{err}</p>}

      {showNew && (
        <form className="bot-team-form" onSubmit={(e) => void handleSaveBot(e, true)}>
          <h3>Create agent</h3>
          <div className="bot-team-form-grid">
            <input aria-label="New agent ID" placeholder="Agent ID (optional, e.g. qa)" value={formBotId} disabled={!!busy} onChange={(e) => setFormBotId(e.target.value)} />
            <input required aria-label="New agent name" placeholder="Display name" value={formName} disabled={!!busy} onChange={(e) => setFormName(e.target.value)} />
            <input aria-label="New agent specialty" placeholder="Specialty (e.g. Testing, Security)" value={formSpecialty} disabled={!!busy} onChange={(e) => setFormSpecialty(e.target.value)} />
            <input aria-label="New agent model override" placeholder="Model override (optional)" value={formModel} disabled={!!busy} onChange={(e) => setFormModel(e.target.value)} />
          </div>
          <textarea aria-label="New agent instructions" rows={2} placeholder="Role instructions (optional)" value={formInstructions} disabled={!!busy} onChange={(e) => setFormInstructions(e.target.value)} />
          <div className="bot-team-form-actions">
            <button type="submit" className="agent-open-chat" disabled={!!busy || !formName.trim()}>
              {busy === "save" ? "Saving..." : "Create agent"}
            </button>
            <button type="button" disabled={!!busy} onClick={() => setShowNew(false)}>Cancel</button>
          </div>
        </form>
      )}

      {bots === undefined ? (
        <p role="status">Loading specialist bots…</p>
      ) : bots === null ? (
        <p role="alert">Specialist bot roster unavailable.</p>
      ) : bots.length === 0 ? (
        <p className="subagent-empty">No specialist bots configured yet.</p>
      ) : (
        <>
          {teamBots.length > 0 && (
            <>
              <h3 style={{margin: "12px 0 8px", fontSize: 13, fontWeight: 600, color: "var(--ink-secondary)"}}>
                Team Agents <small>{teamBots.length}</small>
              </h3>
              <div className="bot-team-grid">
                {teamBots.filter(matches).map(renderBotCard)}
              </div>
            </>
          )}
          {teamBots.length>0 && !teamBots.some(matches) && <p>No matching agents.</p>}
          {runnerBots.length > 0 && (
            <>
              <h3 style={{margin: "16px 0 8px", fontSize: 13, fontWeight: 600, color: "var(--ink-secondary)"}}>
                Execution Runners <small>{runnerBots.length}</small>
              </h3>
              <div className="bot-team-grid">
                {runnerBots.filter(matches).map(renderBotCard)}
              </div>
            </>
          )}
        </>
      )}

      {selectedBot && (
        <div className="bot-team-detail">
          <div className="bot-team-detail-head">
            <div>
              <strong>{selectedBot.name}</strong>{" "}
              {selectedBot.kind === "runner" && <span className="bot-team-badge">runner</span>}{" "}
              <span className="bot-team-meta">
                @{selectedBot.bot_id}
                {selectedBot.role && selectedBot.role.toLowerCase() !== selectedBot.name.toLowerCase() ? " · " + selectedBot.role : ""}
                {" · " + selectedBot.presence}
              </span>
            </div>
            <div className="subagent-filters">
              <button type="button" className={tab === "dm" ? "active" : ""} onClick={() => setTab("dm")}>Chat</button>
              {selectedBot.kind!=='runner' && panels.map(view=><button key={view} type="button" aria-pressed={view===tab} className={view===tab?'active':''} onClick={()=>setTab(view)}>{view}</button>)}
              <button type="button" className={tab === "exchanges" ? "active" : ""} onClick={() => setTab("exchanges")}>Bot-to-Bot</button>
              <button type="button" className={tab === "profile" ? "active" : ""} onClick={() => setTab("profile")}>Settings</button>
            </div>
          </div>

          {tab!=='dm' && tab!=='profile' && tab!=='exchanges' && selectedBot.kind!=='runner' && <TeamPanel key={selectedId+':'+tab} gateway={gateway} go={go} bot={selectedBot} view={tab}/>}
          {tab === "dm" && (
            <div className="bot-team-panel">
              {dmThread?.session_id && (
                <div className="bot-team-panel-bar">
                  <span className="bot-team-meta">Session: {dmThread.session_id}</span>
                  <button type="button" onClick={() => go("chat", dmThread.session_id)}>Open in Chat</button>
                </div>
              )}
              {selectedBot.pending_questions.length > 0 && (
                <div className="bot-team-callout" role="status">
                  Waiting on your reply: {selectedBot.pending_questions[0].question || selectedBot.pending_questions[0].title}
                </div>
              )}
              {dmLoading ? (
                <p role="status">Loading direct messages…</p>
              ) : (dmThread?.messages?.length ?? 0) === 0 ? (
                <p className="subagent-empty">No direct messages with @{selectedBot.bot_id} yet.</p>
              ) : (
                <div className="bot-team-messages">
                  {dmThread!.messages.slice(-20).map((m) => (
                    <div key={String(m.id)} className={"bot-team-msg role-" + m.role}>
                      <div className="bot-team-msg-meta">
                        <strong>{m.role === "user" ? "You" : selectedBot.name}</strong>
                        {m.created_at > 0 && <span>{formatTs(m.created_at)}</span>}
                      </div>
                      <div className="bot-team-msg-body">{m.content}</div>
                    </div>
                  ))}
                </div>
              )}
              <form className="bot-team-composer" onSubmit={(e) => void handleSendDm(e)}>
                <select aria-label="DM mode" value={dmMode} disabled={!!busy} onChange={(e) => setDmMode(e.target.value as "work" | "consult")}>
                  <option value="work">Work</option>
                  <option value="consult">Consult</option>
                </select>
                <input aria-label="Direct message" placeholder={"Message @" + selectedBot.bot_id + "…"} value={dmText} disabled={!!busy} onChange={(e) => setDmText(e.target.value)} />
                <button type="submit" className="agent-open-chat" disabled={!!busy || !dmText.trim()}>
                  {busy === "dm" ? "Sending…" : "Send DM"}
                </button>
              </form>
            </div>
          )}

          {tab === "exchanges" && (
            <div className="bot-team-panel">
              <div className="bot-team-panel-bar">
                <label className="bot-team-meta">
                  Direct peer:{" "}
                  <select aria-label="Peer bot" value={peerId} onChange={(e) => setPeerId(e.target.value)}>
                    {otherBots.map((o) => (
                      <option key={o.bot_id} value={o.bot_id}>{o.name} (@{o.bot_id})</option>
                    ))}
                  </select>
                </label>
                <span className="bot-team-meta">Direct 1-to-1 bot exchanges (replaces group rooms)</span>
              </div>
              {otherBots.length === 0 ? (
                <p className="subagent-empty">Add another specialist bot to inspect direct bot-to-bot exchanges.</p>
              ) : exLoading ? (
                <p role="status">Loading exchanges…</p>
              ) : exchanges.length === 0 ? (
                <p className="subagent-empty">No exchanges between @{selectedBot.bot_id} and @{peerId} yet.</p>
              ) : (
                <div className="bot-team-messages">
                  {exchanges.slice(-20).map((ex) => (
                    <div key={ex.exchange_id} className="bot-team-msg">
                      <div className="bot-team-msg-meta">
                        <strong>@{ex.source_bot_id} -&gt; @{ex.target_bot_id}</strong>
                        <span>{ex.status + (ex.created_at > 0 ? " · " + formatTs(ex.created_at) : "")}</span>
                      </div>
                      <div className="bot-team-msg-body">{ex.text}</div>
                    </div>
                  ))}
                </div>
              )}
              {otherBots.length > 0 && (
                <form className="bot-team-composer" onSubmit={(e) => void handleSendExchange(e)}>
                  <input aria-label="Bot-to-bot message" placeholder={"Send from @" + selectedBot.bot_id + " to @" + peerId + "…"} value={exText} disabled={!!busy} onChange={(e) => setExText(e.target.value)} />
                  <label className="bot-team-toggle">
                    <input type="checkbox" checked={exDispatch} disabled={!!busy} onChange={(e) => setExDispatch(e.target.checked)} />
                    Dispatch
                  </label>
                  <button type="submit" className="agent-open-chat" disabled={!!busy || !exText.trim() || !peerId}>
                    {busy === "exchange" ? "Sending…" : "Send"}
                  </button>
                </form>
              )}
            </div>
          )}

          {tab === "profile" && (
            <form className="bot-team-form" onSubmit={(e) => void handleSaveBot(e, false)}>
              <div className="bot-team-form-grid">
                <input required aria-label="Edit bot name" placeholder="Display name" value={formName} disabled={!!busy} onChange={(e) => setFormName(e.target.value)} />
                <input aria-label="Edit bot specialty" placeholder="Specialty" value={formSpecialty} disabled={!!busy} onChange={(e) => setFormSpecialty(e.target.value)} />
                <input aria-label="Edit bot model override" placeholder="Model override" value={formModel} disabled={!!busy} onChange={(e) => setFormModel(e.target.value)} />
                <select aria-label="Approval level" value={formApproval} disabled={!!busy} onChange={(e) => setFormApproval(e.target.value)}>
                  <option value="full_access">Full access</option>
                  <option value="ask">Ask</option>
                  <option value="read_only">Read only</option>
                </select>
              </div>
              <textarea aria-label="Edit bot instructions" rows={3} placeholder="Role instructions" value={formInstructions} disabled={!!busy} onChange={(e) => setFormInstructions(e.target.value)} />
              <div className="bot-team-form-actions">
                <label className="bot-team-toggle">
                  <input type="checkbox" checked={formEnabled} disabled={!!busy} onChange={(e) => setFormEnabled(e.target.checked)} />
                  Enabled
                </label>
                <button type="submit" className="agent-open-chat" disabled={!!busy || !formName.trim()}>
                  {busy === "save" ? "Saving…" : "Save profile"}
                </button>
                {!selectedBot.is_chief && typeof gateway.deleteBot === "function" && (
                  <button type="button" disabled={!!busy} onClick={() => void handleDeleteBot(selectedBot.bot_id)}>
                    {busy === "delete" ? "Removing…" : "Delete bot"}
                  </button>
                )}
              </div>
            </form>
          )}
        </div>
      )}
    </section>
  );
}

function SubagentRunsSection({gateway, go}: {gateway: PageProps["gateway"]; go: PageProps["go"]}) {
  const [runs, setRuns] = useState<SubagentRun[] | null>();
  const [filter, setFilter] = useState<"all" | "running" | "finished">("all");
  const [selectedId, setSelectedId] = useState("");
  const [detail, setDetail] = useState<SubagentRun | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [steerText, setSteerText] = useState("");
  const [resumeText, setResumeText] = useState("");
  const [busyAction, setBusyAction] = useState("");
  const [notice, setNotice] = useState("");
  const [err, setErr] = useState("");
  const [tick, setTick] = useState(0);

  const canList = typeof gateway.listSubagents === "function";

  useEffect(() => {
    if (!canList) {
      setRuns(null);
      return;
    }
    let active = true;
    async function load() {
      try {
        const list = await gateway.listSubagents!();
        if (active) setRuns(list);
      } catch {
        if (active) setRuns(null);
      }
    }
    void load();
    return () => { active = false; };
  }, [gateway, canList, tick]);

  useEffect(() => {
    if (!selectedId || typeof gateway.getSubagent !== "function") {
      setDetail(null);
      return;
    }
    let active = true;
    setDetailLoading(true);
    async function loadDetail() {
      try {
        const row = await gateway.getSubagent!(selectedId);
        if (active) {
          setDetail(row);
          setErr("");
        }
      } catch (e) {
        if (active) {
          setDetail(null);
          setErr(e instanceof Error && e.message ? e.message : "Could not load subagent detail.");
        }
      } finally {
        if (active) setDetailLoading(false);
      }
    }
    void loadDetail();
    return () => { active = false; };
  }, [gateway, selectedId, tick]);

  if (!canList) return null;

  const visibleRuns = (runs ?? []).filter((r) => {
    if (filter === "running") return r.status === "running";
    if (filter === "finished") return r.status !== "running";
    return true;
  });

  async function doSteer(e: React.FormEvent) {
    e.preventDefault();
    if (!detail || !steerText.trim() || !gateway.messageSubagent || busyAction) return;
    setBusyAction("steer");
    setErr("");
    setNotice("");
    try {
      await gateway.messageSubagent(detail.agentId, steerText.trim(), "steer");
      setSteerText("");
      setNotice("Steering message delivered.");
      setTick((n) => n + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : "Could not steer subagent.");
    } finally {
      setBusyAction("");
    }
  }

  async function doStop() {
    if (!detail || !gateway.stopSubagent || busyAction) return;
    setBusyAction("stop");
    setErr("");
    setNotice("");
    try {
      await gateway.stopSubagent(detail.agentId, "Stopped from Nexus Agents");
      setNotice("Stop requested.");
      setTick((n) => n + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : "Could not stop subagent.");
    } finally {
      setBusyAction("");
    }
  }

  async function doResume(e: React.FormEvent) {
    e.preventDefault();
    if (!detail || !resumeText.trim() || !gateway.resumeSubagent || busyAction) return;
    setBusyAction("resume");
    setErr("");
    setNotice("");
    try {
      const res = await gateway.resumeSubagent(detail.agentId, resumeText.trim());
      setResumeText("");
      setNotice("Resumed as " + res.agentId + ".");
      setSelectedId(res.agentId);
      setTick((n) => n + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : "Could not resume subagent.");
    } finally {
      setBusyAction("");
    }
  }

  const runningCount = (runs ?? []).filter((r) => r.status === "running").length;

  return (
    <section className="subagents-section">
      <div className="subagents-header">
        <h2>
          Subagent runs
          {runs && <small>{runs.length}{runningCount > 0 ? " · " + runningCount + " running" : ""}</small>}
        </h2>
        <div className="subagents-toolbar">
          <div className="subagents-filters" role="group" aria-label="Filter subagent runs">
            {(["all", "running", "finished"] as const).map((f) => (
              <button
                key={f}
                type="button"
                className={"subagents-chip" + (filter === f ? " active" : "")}
                onClick={() => setFilter(f)}
              >
                {f === "all" ? "All" : f === "running" ? "Running" : "Finished"}
              </button>
            ))}
          </div>
          <button type="button" className="subagents-btn" onClick={() => setTick((n) => n + 1)}>
            Refresh
          </button>
        </div>
      </div>

      {runs === undefined ? (
        <p role="status">Loading subagent runs…</p>
      ) : runs === null ? (
        <p role="alert">
          Subagent runs unavailable. <button type="button" onClick={() => setTick((n) => n + 1)}>Retry</button>
        </p>
      ) : visibleRuns.length === 0 ? (
        <p>{filter === "all" ? "No subagent runs recorded yet." : "No " + filter + " subagent runs."}</p>
      ) : (
        <div className="subagents-list">
          {visibleRuns.map((run) => {
            const isSelected = run.agentId === selectedId;
            const metaParts = [
              run.role,
              run.status,
              run.steps + (run.steps === 1 ? " step" : " steps"),
              run.project || "",
              formatTs(run.startedAt),
            ].filter(Boolean);
            return (
              <button
                key={run.agentId}
                type="button"
                className={"subagents-row" + (isSelected ? " selected" : "") + (run.status === "running" ? " running" : "")}
                onClick={() => {
                  setErr("");
                  setNotice("");
                  setSelectedId(isSelected ? "" : run.agentId);
                }}
              >
                <span className="subagents-dot" aria-hidden />
                <span className="subagents-row-copy">
                  <span className="subagents-row-title">{run.title}</span>
                  <span className="subagents-row-meta">{metaParts.join(" · ")}</span>
                </span>
                <span className="subagents-badge">{run.status}</span>
              </button>
            );
          })}
        </div>
      )}

      {selectedId && (
        <div className="subagents-detail" aria-live="polite">
          <div className="subagents-detail-head">
            <div>
              <strong>{detail?.title ?? selectedId}</strong>
              <span className="subagents-detail-id">{selectedId}</span>
            </div>
            <div className="subagents-detail-actions">
              <button
                type="button"
                className="subagents-btn"
                disabled={detailLoading || !!busyAction}
                onClick={() => setTick((n) => n + 1)}
              >
                {detailLoading ? "Checking…" : "Check"}
              </button>
              {detail?.originSession && (
                <button
                  type="button"
                  className="subagents-btn"
                  onClick={() => go("chat", detail.originSession)}
                >
                  Origin chat
                </button>
              )}
              {detail?.directSession && (
                <button
                  type="button"
                  className="subagents-btn"
                  onClick={() => go("chat", detail.directSession)}
                >
                  Direct chat
                </button>
              )}
              {detail?.canStop && (
                <button
                  type="button"
                  className="subagents-btn danger"
                  disabled={!!busyAction}
                  onClick={() => void doStop()}
                >
                  {busyAction === "stop" ? "Stopping…" : "Stop"}
                </button>
              )}
              <button
                type="button"
                className="subagents-btn"
                onClick={() => { setSelectedId(""); setErr(""); setNotice(""); }}
              >
                Close
              </button>
            </div>
          </div>

          {err && <p role="alert">{err}</p>}
          {notice && <p role="status">{notice}</p>}

          {detail && (
            <>
              <div className="subagents-meta-grid">
                <span>Role: <b>{detail.role}</b></span>
                <span>Status: <b>{detail.status}</b></span>
                <span>Steps: <b>{detail.steps}</b></span>
                {detail.selectedModel && <span>Model: <b>{detail.selectedModel}</b></span>}
                {detail.project && <span>Project: <b>{detail.project}{detail.readOnly ? " (read-only)" : ""}</b></span>}
                {detail.resumedFrom && <span>Resumed from: <b>{detail.resumedFrom}</b></span>}
                {detail.resultReady !== undefined && <span>Result ready: <b>{detail.resultReady ? "yes" : "no"}</b></span>}
              </div>

              {detail.progress.length > 0 && (
                <div className="subagents-progress">
                  <span className="subagents-progress-label">Recent progress</span>
                  <ul>
                    {detail.progress.map((ev, i) => (
                      <li key={i}>
                        <code>{ev.event}</code>
                        {ev.tool ? <> · <span>{ev.tool}</span>{ev.ok === false ? " (failed)" : ""}</> : null}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {detail.canStop && (
                <form className="subagents-action-form" onSubmit={(e) => void doSteer(e)}>
                  <input
                    aria-label="Steer running subagent"
                    placeholder="Send a live steering instruction…"
                    value={steerText}
                    disabled={!!busyAction}
                    onChange={(e) => setSteerText(e.target.value)}
                  />
                  <button
                    type="submit"
                    className="subagents-btn primary"
                    disabled={!!busyAction || !steerText.trim()}
                  >
                    {busyAction === "steer" ? "Sending…" : "Steer"}
                  </button>
                </form>
              )}

              {detail.canResume && (
                <form className="subagents-action-form" onSubmit={(e) => void doResume(e)}>
                  <input
                    aria-label="Resume subagent with follow-up prompt"
                    placeholder="Follow-up prompt to resume this subagent…"
                    value={resumeText}
                    disabled={!!busyAction}
                    onChange={(e) => setResumeText(e.target.value)}
                  />
                  <button
                    type="submit"
                    className="subagents-btn primary"
                    disabled={!!busyAction || !resumeText.trim()}
                  >
                    {busyAction === "resume" ? "Resuming…" : "Resume"}
                  </button>
                </form>
              )}
            </>
          )}
        </div>
      )}
    </section>
  );
}


const LEDGER_FILTERS: readonly {key: 'all' | TaskLedgerStatus; label: string}[] = [
  {key: 'all', label: 'All'},
  {key: 'queued', label: 'Queued'},
  {key: 'in_progress', label: 'In progress'},
  {key: 'for_review', label: 'For review'},
  {key: 'done', label: 'Done'},
  {key: 'canceled', label: 'Canceled'},
];

function safeExternalUrl(url?: string): string | null {
  if (!url) return null;
  const trimmed = url.trim();
  return /^https?:\/\//i.test(trimmed) ? trimmed : null;
}

function TaskLedgerSection({gateway, go}: {gateway: PageProps['gateway']; go: PageProps['go']}) {
  const [items, setItems] = useState<TaskBoardItem[] | null>();
  const [filter, setFilter] = useState<'all' | TaskLedgerStatus>('all');
  const [selectedId, setSelectedId] = useState('');
  const [lookupKey, setLookupKey] = useState('');
  const [showCreate, setShowCreate] = useState(false);
  const [newTitle, setNewTitle] = useState('');
  const [newKey, setNewKey] = useState('');
  const [newBot, setNewBot] = useState('');
  const [newBrief, setNewBrief] = useState('');
  const [reviewFeedback, setReviewFeedback] = useState('');
  const [linkSessionId, setLinkSessionId] = useState('');
  const [linkMessageId, setLinkMessageId] = useState('');
  const [linkLabel, setLinkLabel] = useState('');
  const [linkUrl, setLinkUrl] = useState('');
  const [busyAction, setBusyAction] = useState('');
  const [notice, setNotice] = useState('');
  const [err, setErr] = useState('');
  const [tick, setTick] = useState(0);
  // H7: board notifications inbox + selected task comments, attachments, events
  const [notifications, setNotifications] = useState<TaskBoardNotification[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);
  const [showInbox, setShowInbox] = useState(false);
  const [detailTab, setDetailTab] = useState<'reviews' | 'comments' | 'attachments' | 'events'>('comments');
  const [comments, setComments] = useState<TaskBoardComment[]>([]);
  const [attachments, setAttachments] = useState<TaskBoardAttachment[]>([]);
  const [events, setEvents] = useState<TaskBoardEvent[]>([]);
  const [detailTick, setDetailTick] = useState(0);
  const [commentBody, setCommentBody] = useState('');
  const [commentKind, setCommentKind] = useState<TaskBoardCommentKind>('comment');
  const [attName, setAttName] = useState('');
  const [attUrl, setAttUrl] = useState('');
  const [attPath, setAttPath] = useState('');
  const [attNote, setAttNote] = useState('');
  // H5: review queue + per-task review history, request review, approve, request changes
  const [pendingReviews, setPendingReviews] = useState<TaskBoardReview[]>([]);
  const [pendingReviewCount, setPendingReviewCount] = useState(0);
  const [showReviewsQueue, setShowReviewsQueue] = useState(false);
  const [itemReviews, setItemReviews] = useState<TaskBoardReview[]>([]);
  const [reqReviewer, setReqReviewer] = useState('');
  const [reqSummary, setReqSummary] = useState('');
  const [reqChecklist, setReqChecklist] = useState('');

  const canList = typeof gateway.listTaskBoard === 'function';

  const canNotifications = typeof gateway.listTaskBoardNotifications === 'function';
  const canComments = typeof gateway.listTaskBoardComments === 'function';
  const canAttachments = typeof gateway.listTaskBoardAttachments === 'function';
  const canEvents = typeof gateway.listTaskBoardEvents === 'function';
  const canReviews = typeof gateway.listTaskBoardReviews === 'function';

  useEffect(() => {
    if (!canList) {
      setItems(null);
      return;
    }
    let active = true;
    async function load() {
      try {
        const list = await gateway.listTaskBoard!();
        if (active) setItems(list);
      } catch {
        if (active) setItems(null);
      }
    }
    void load();
    return () => { active = false; };
  }, [gateway, canList, tick]);

  useEffect(() => {
    if (!canNotifications) {
      setNotifications([]);
      setUnreadCount(0);
      return;
    }
    let active = true;
    async function loadInbox() {
      try {
        const res = await gateway.listTaskBoardNotifications!({limit: 50});
        if (active) {
          setNotifications(res.notifications);
          setUnreadCount(res.unreadCount);
        }
      } catch {
        if (active) {
          setNotifications([]);
          setUnreadCount(0);
        }
      }
    }
    void loadInbox();
    return () => { active = false; };
  }, [gateway, canNotifications, tick, detailTick]);

  useEffect(() => {
    if (!canReviews) {
      setPendingReviews([]);
      setPendingReviewCount(0);
      return;
    }
    let active = true;
    async function loadPendingReviews() {
      try {
        const res = await gateway.listTaskBoardReviews!({status: 'pending', limit: 50});
        if (active) {
          setPendingReviews(res.reviews);
          setPendingReviewCount(res.pendingCount);
        }
      } catch {
        if (active) {
          setPendingReviews([]);
          setPendingReviewCount(0);
        }
      }
    }
    void loadPendingReviews();
    return () => { active = false; };
  }, [gateway, canReviews, tick, detailTick]);

  useEffect(() => {
    if (!selectedId) {
      setComments([]);
      setAttachments([]);
      setEvents([]);
      setItemReviews([]);
      return;
    }
    let active = true;
    async function loadDetail() {
      const [cRes, aRes, eRes, rRes] = await Promise.allSettled([
        canComments ? gateway.listTaskBoardComments!(selectedId, 100) : Promise.resolve([]),
        canAttachments ? gateway.listTaskBoardAttachments!(selectedId, 100) : Promise.resolve([]),
        canEvents ? gateway.listTaskBoardEvents!({itemId: selectedId, limit: 100}) : Promise.resolve([]),
        canReviews ? gateway.listTaskBoardReviews!({itemId: selectedId, limit: 50}) : Promise.resolve({reviews: [], pendingCount: 0}),
      ]);
      if (!active) return;
      setComments(cRes.status === 'fulfilled' ? cRes.value : []);
      setAttachments(aRes.status === 'fulfilled' ? aRes.value : []);
      setEvents(eRes.status === 'fulfilled' ? eRes.value : []);
      setItemReviews(rRes.status === 'fulfilled' ? rRes.value.reviews : []);
    }
    void loadDetail();
    return () => { active = false; };
  }, [gateway, selectedId, canComments, canAttachments, canEvents, canReviews, tick, detailTick]);

  if (!canList) return null;

  const list = items ?? [];
  const counts: Record<'all' | TaskLedgerStatus, number> = {
    all: list.length,
    queued: 0,
    in_progress: 0,
    for_review: 0,
    done: 0,
    canceled: 0,
  };
  for (const it of list) counts[it.ledgerStatus] += 1;

  const visible = filter === 'all' ? list : list.filter((it) => it.ledgerStatus === filter);
  const selected = list.find((it) => it.itemId === selectedId) ?? null;

  function upsertItem(updated: TaskBoardItem) {
    setItems((prev) => {
      const cur = prev ?? [];
      const exists = cur.some((x) => x.itemId === updated.itemId);
      return exists ? cur.map((x) => (x.itemId === updated.itemId ? updated : x)) : [updated, ...cur];
    });
    setSelectedId(updated.itemId);
  }

  async function doLookupKey(e: React.FormEvent) {
    e.preventDefault();
    const key = lookupKey.trim();
    if (!key || typeof gateway.getTaskByKey !== 'function') return;
    setBusyAction('lookup');
    setErr('');
    setNotice('');
    try {
      const found = await gateway.getTaskByKey(key);
      if (!found) {
        setNotice('No task found for key "' + key + '".');
      } else {
        upsertItem(found);
        setFilter('all');
        setNotice('Opened task "' + found.title + '" (' + found.taskKey + ').');
      }
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to look up task key.');
    } finally {
      setBusyAction('');
    }
  }

  async function doCreate(e: React.FormEvent) {
    e.preventDefault();
    const title = newTitle.trim();
    if (!title || typeof gateway.createTaskBoardItem !== 'function') return;
    setBusyAction('create');
    setErr('');
    setNotice('');
    try {
      const created = await gateway.createTaskBoardItem({
        title,
        ...(newKey.trim() ? {taskKey: newKey.trim()} : {}),
        ...(newBot.trim() ? {forBot: newBot.trim()} : {}),
        ...(newBrief.trim() ? {brief: newBrief.trim()} : {}),
      });
      upsertItem(created);
      setNewTitle('');
      setNewKey('');
      setNewBot('');
      setNewBrief('');
      setShowCreate(false);
      setNotice('Created task "' + created.title + '".');
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to create task.');
    } finally {
      setBusyAction('');
    }
  }

  async function doMove(action: TaskBoardMoveAction, textValue?: string) {
    if (!selected || typeof gateway.moveTaskBoardItem !== 'function') return;
    setBusyAction(action);
    setErr('');
    setNotice('');
    try {
      const updated = await gateway.moveTaskBoardItem(
        selected.itemId,
        action,
        textValue?.trim() ? {text: textValue.trim()} : undefined,
      );
      upsertItem(updated);
      if (action === 'request_changes') setReviewFeedback('');
      setNotice('Updated "' + updated.title + '" -> ' + updated.ledgerStatus.replace('_', ' ') + '.');
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to update task.');
    } finally {
      setBusyAction('');
    }
  }

  async function doLinkMessage(e: React.FormEvent) {
    e.preventDefault();
    if (!selected || typeof gateway.linkTaskBoardMessage !== 'function') return;
    if (!linkSessionId.trim() && !linkMessageId.trim() && !linkUrl.trim()) {
      setErr('Provide a session ID, message ID, or URL to attach.');
      return;
    }
    setBusyAction('link');
    setErr('');
    setNotice('');
    try {
      const updated = await gateway.linkTaskBoardMessage(selected.itemId, {
        ...(linkSessionId.trim() ? {sessionId: linkSessionId.trim()} : {}),
        ...(linkMessageId.trim() ? {messageId: linkMessageId.trim()} : {}),
        ...(linkLabel.trim() ? {label: linkLabel.trim()} : {}),
        ...(linkUrl.trim() ? {url: linkUrl.trim()} : {}),
      });
      upsertItem(updated);
      setLinkSessionId('');
      setLinkMessageId('');
      setLinkLabel('');
      setLinkUrl('');
      setDetailTick((n) => n + 1);
      setNotice('Attached message link to "' + updated.title + '".');
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to attach message link.');
    } finally {
      setBusyAction('');
    }
  }

  async function doAddComment(e: React.FormEvent) {
    e.preventDefault();
    if (!selected || typeof gateway.addTaskBoardComment !== 'function') return;
    const body = commentBody.trim();
    if (!body) return;
    setBusyAction('comment');
    setErr('');
    setNotice('');
    try {
      const added = await gateway.addTaskBoardComment(selected.itemId, {body, kind: commentKind});
      setComments((prev) => [...prev, added]);
      setCommentBody('');
      setDetailTick((n) => n + 1);
      setNotice('Posted ' + added.kind + ' on "' + selected.title + '".');
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to post comment.');
    } finally {
      setBusyAction('');
    }
  }

  async function doAddAttachment(e: React.FormEvent) {
    e.preventDefault();
    if (!selected || typeof gateway.addTaskBoardAttachment !== 'function') return;
    const name = attName.trim();
    const url = attUrl.trim();
    const path = attPath.trim();
    if (!name || (!url && !path)) {
      setErr('Provide an attachment name and either a URL or local path.');
      return;
    }
    setBusyAction('attachment');
    setErr('');
    setNotice('');
    try {
      const added = await gateway.addTaskBoardAttachment(selected.itemId, {
        name,
        ...(url ? {url} : {}),
        ...(path ? {path} : {}),
        ...(attNote.trim() ? {note: attNote.trim()} : {}),
      });
      setAttachments((prev) => [...prev, added]);
      setAttName('');
      setAttUrl('');
      setAttPath('');
      setAttNote('');
      setDetailTick((n) => n + 1);
      setNotice('Added attachment "' + added.name + '".');
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to add attachment.');
    } finally {
      setBusyAction('');
    }
  }

  async function doDeleteAttachment(attachmentId: string, name: string) {
    if (!selected || typeof gateway.deleteTaskBoardAttachment !== 'function') return;
    setBusyAction('del-att-' + attachmentId);
    setErr('');
    setNotice('');
    try {
      await gateway.deleteTaskBoardAttachment(selected.itemId, attachmentId);
      setAttachments((prev) => prev.filter((a) => a.attachmentId !== attachmentId));
      setDetailTick((n) => n + 1);
      setNotice('Removed attachment "' + name + '".');
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to remove attachment.');
    } finally {
      setBusyAction('');
    }
  }

  async function doAckNotification(notificationId: string) {
    if (typeof gateway.ackTaskBoardNotification !== 'function') return;
    setBusyAction('ack-' + notificationId);
    setErr('');
    try {
      const updated = await gateway.ackTaskBoardNotification(notificationId);
      setNotifications((prev) => prev.map((n) => (n.notificationId === notificationId ? updated : n)));
      setUnreadCount((c) => Math.max(0, c - 1));
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to mark notification read.');
    } finally {
      setBusyAction('');
    }
  }

  async function doAckAllNotifications() {
    if (typeof gateway.ackAllTaskBoardNotifications !== 'function') return;
    setBusyAction('ack-all');
    setErr('');
    try {
      await gateway.ackAllTaskBoardNotifications();
      const now = Math.floor(Date.now() / 1000);
      setNotifications((prev) => prev.map((n) => (n.read ? n : {...n, read: true, readAt: now})));
      setUnreadCount(0);
    } catch (e2) {
      setErr(e2 instanceof Error ? e2.message : 'Failed to mark all notifications read.');
    } finally {
      setBusyAction('');
    }
  }

  async function doRequestReview(e: React.FormEvent) {
    e.preventDefault();
    if (!selected || !gateway.requestTaskBoardReview || busyAction) return;
    setBusyAction('review-request');
    setErr('');
    setNotice('');
    try {
      const checklist = reqChecklist
        .split(/[\n,]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const res = await gateway.requestTaskBoardReview(selected.itemId, {
        ...(reqReviewer.trim() ? {reviewer: reqReviewer.trim()} : {}),
        ...(reqSummary.trim() ? {summary: reqSummary.trim()} : {}),
        ...(checklist.length > 0 ? {checklist} : {}),
      });
      upsertItem(res.item);
      setReqSummary('');
      setReqChecklist('');
      setNotice('Review requested (' + res.review.reviewId + ').');
      setDetailTick((n) => n + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : 'Could not request review.');
    } finally {
      setBusyAction('');
    }
  }

  async function doApproveReview(itemId: string, reviewId?: string, feedback?: string) {
    if (!gateway.approveTaskBoardReview || busyAction) return;
    setBusyAction('review-approve');
    setErr('');
    setNotice('');
    try {
      const res = await gateway.approveTaskBoardReview(itemId, {
        ...(reviewId ? {reviewId} : {}),
        ...(feedback?.trim() ? {feedback: feedback.trim()} : {}),
      });
      upsertItem(res.item);
      setReviewFeedback('');
      const unlockedNote = res.unlocked.length > 0 ? ' Unlocked: ' + res.unlocked.join(', ') + '.' : '';
      setNotice('Review approved — task marked done.' + unlockedNote);
      setDetailTick((n) => n + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : 'Could not approve review.');
    } finally {
      setBusyAction('');
    }
  }

  async function doRequestChanges(e: React.FormEvent, itemId: string, reviewId?: string) {
    e.preventDefault();
    if (!gateway.requestTaskBoardChanges || busyAction) return;
    if (!reviewFeedback.trim()) {
      setErr('Feedback is required when requesting changes.');
      return;
    }
    setBusyAction('review-changes');
    setErr('');
    setNotice('');
    try {
      const res = await gateway.requestTaskBoardChanges(itemId, {
        feedback: reviewFeedback.trim(),
        ...(reviewId ? {reviewId} : {}),
      });
      upsertItem(res.item);
      setReviewFeedback('');
      setNotice('Changes requested — task returned to queue.');
      setDetailTick((n) => n + 1);
    } catch (ex) {
      setErr(ex instanceof Error && ex.message ? ex.message : 'Could not request changes.');
    } finally {
      setBusyAction('');
    }
  }

  const isTerminal = selected ? ['done', 'failed', 'cancelled'].includes(selected.state) : false;
  const activePendingReview = itemReviews.find((r) => r.status === 'pending') ?? null;

  return (
    <section className="task-ledger-section">
      <div className="subagents-head">
        <h2>Task ledger <small>{items ? visible.length : ''}</small></h2>
        <div className="subagents-controls">
          <div className="subagents-filters" role="tablist" aria-label="Filter tasks by ledger status">
            {LEDGER_FILTERS.map((f) => (
              <button
                key={f.key}
                type="button"
                role="tab"
                aria-selected={filter === f.key}
                className={filter === f.key ? 'active' : ''}
                onClick={() => setFilter(f.key)}
              >
                {f.label} ({counts[f.key]})
              </button>
            ))}
          </div>
          {canReviews && (
            <button
              type="button"
              className={'subagents-btn' + (pendingReviewCount > 0 ? ' primary' : '')}
              onClick={() => setShowReviewsQueue((v) => !v)}
            >
              {showReviewsQueue ? 'Hide reviews' : pendingReviewCount > 0 ? ('Reviews (' + pendingReviewCount + ' pending)') : 'Reviews'}
            </button>
          )}
          {canNotifications && (
            <button
              type="button"
              className={'subagents-btn' + (unreadCount > 0 ? ' primary' : '')}
              onClick={() => setShowInbox((v) => !v)}
            >
              {showInbox ? 'Hide inbox' : unreadCount > 0 ? ('Inbox (' + unreadCount + ' unread)') : 'Inbox'}
            </button>
          )}
          {typeof gateway.createTaskBoardItem === 'function' && (
            <button
              type="button"
              className="subagents-btn"
              onClick={() => setShowCreate((v) => !v)}
            >
              {showCreate ? 'Close form' : '+ New task'}
            </button>
          )}
          <button type="button" className="subagents-refresh" onClick={() => setTick((n) => n + 1)}>
            Refresh
          </button>
        </div>
      </div>

      {showReviewsQueue && canReviews && (
        <div className="task-ledger-inbox" aria-label="Pending task reviews">
          <div className="task-ledger-inbox-head">
            <strong>Pending reviews <small>({pendingReviewCount} pending)</small></strong>
          </div>
          {pendingReviews.length === 0 ? (
            <p className="subagents-empty">No pending task reviews.</p>
          ) : (
            <ul className="task-ledger-inbox-list">
              {pendingReviews.map((rev) => (
                <li key={rev.reviewId} className="is-unread">
                  <div className="task-ledger-inbox-main">
                    <strong>
                      {rev.itemTitle || rev.itemId}
                      {rev.itemTaskKey && <span className="task-ledger-link-meta"> {rev.itemTaskKey}</span>}
                    </strong>
                    {rev.summary && <span className="task-ledger-inbox-body">{rev.summary}</span>}
                    <span className="task-ledger-inbox-meta">
                      reviewer: {rev.reviewer} · requested by {rev.requestedBy}
                      {rev.checklist.length > 0 ? ' · ' + rev.checklist.length + ' checklist item(s)' : ''}
                      {rev.createdAt > 0 ? ' · ' + formatTs(rev.createdAt) : ''}
                    </span>
                  </div>
                  <div className="task-ledger-inbox-actions">
                    <button
                      type="button"
                      className="subagents-btn"
                      onClick={() => {
                        setFilter('all');
                        setSelectedId(rev.itemId);
                        setDetailTab('reviews');
                      }}
                    >
                      Open review
                    </button>
                    {typeof gateway.approveTaskBoardReview === 'function' && (
                      <button
                        type="button"
                        className="subagents-btn primary"
                        disabled={!!busyAction}
                        onClick={() => void doApproveReview(rev.itemId, rev.reviewId)}
                      >
                        {busyAction === 'review-approve' ? 'Approving…' : 'Approve'}
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {showInbox && canNotifications && (
        <div className="task-ledger-inbox" aria-label="Task board notifications">
          <div className="task-ledger-inbox-head">
            <strong>Notifications <small>({unreadCount} unread)</small></strong>
            {unreadCount > 0 && typeof gateway.ackAllTaskBoardNotifications === 'function' && (
              <button
                type="button"
                className="subagents-btn"
                disabled={!!busyAction}
                onClick={() => void doAckAllNotifications()}
              >
                {busyAction === 'ack-all' ? 'Marking…' : 'Mark all read'}
              </button>
            )}
          </div>
          {notifications.length === 0 ? (
            <p className="subagents-empty">No task notifications yet.</p>
          ) : (
            <ul className="task-ledger-inbox-list">
              {notifications.map((n) => (
                <li key={n.notificationId} className={n.read ? 'is-read' : 'is-unread'}>
                  <div className="task-ledger-inbox-main">
                    <strong>{n.title}</strong>
                    {n.body && <span className="task-ledger-inbox-body">{n.body}</span>}
                    <span className="task-ledger-inbox-meta">
                      {n.eventType}{n.createdAt > 0 ? ' · ' + formatTs(n.createdAt) : ''}
                    </span>
                  </div>
                  <div className="task-ledger-inbox-actions">
                    <button
                      type="button"
                      className="subagents-btn"
                      onClick={() => {
                        setFilter('all');
                        setSelectedId(n.itemId);
                      }}
                    >
                      Open task
                    </button>
                    {!n.read && typeof gateway.ackTaskBoardNotification === 'function' && (
                      <button
                        type="button"
                        className="subagents-btn"
                        disabled={!!busyAction}
                        onClick={() => void doAckNotification(n.notificationId)}
                      >
                        Mark read
                      </button>
                    )}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      {typeof gateway.getTaskByKey === 'function' && (
        <form className="task-ledger-lookup" onSubmit={(e) => void doLookupKey(e)}>
          <input
            aria-label="Lookup task by durable key"
            placeholder="Lookup by durable task_key…"
            value={lookupKey}
            disabled={!!busyAction}
            onChange={(e) => setLookupKey(e.target.value)}
          />
          <button type="submit" className="subagents-btn" disabled={!!busyAction || !lookupKey.trim()}>
            {busyAction === 'lookup' ? 'Finding…' : 'Find key'}
          </button>
        </form>
      )}

      {showCreate && (
        <form className="task-ledger-create" onSubmit={(e) => void doCreate(e)}>
          <div className="task-ledger-form-row">
            <input
              required
              aria-label="Task title"
              placeholder="Task title…"
              value={newTitle}
              disabled={!!busyAction}
              onChange={(e) => setNewTitle(e.target.value)}
            />
            <input
              aria-label="Durable task key (optional)"
              placeholder="task_key (optional)"
              value={newKey}
              disabled={!!busyAction}
              onChange={(e) => setNewKey(e.target.value)}
            />
            <input
              aria-label="Assignee bot (optional)"
              placeholder="for_bot (optional)"
              value={newBot}
              disabled={!!busyAction}
              onChange={(e) => setNewBot(e.target.value)}
            />
          </div>
          <div className="task-ledger-form-row">
            <input
              aria-label="Task brief (optional)"
              placeholder="Brief / acceptance notes (optional)…"
              value={newBrief}
              disabled={!!busyAction}
              onChange={(e) => setNewBrief(e.target.value)}
            />
            <button type="submit" className="subagents-btn primary" disabled={!!busyAction || !newTitle.trim()}>
              {busyAction === 'create' ? 'Creating…' : 'Create task'}
            </button>
          </div>
        </form>
      )}

      {notice && <p className="subagents-notice" role="status">{notice}</p>}
      {err && <p role="alert">{err}</p>}

      {items === undefined ? (
        <p role="status">Loading task ledger…</p>
      ) : items === null ? (
        <p role="alert">
          Task ledger unavailable. <button type="button" onClick={() => setTick((n) => n + 1)}>Retry</button>
        </p>
      ) : visible.length === 0 ? (
        <p className="subagents-empty">No tasks in this ledger status.</p>
      ) : (
        <div className="subagents-list">
          {visible.map((it) => {
            const active = selectedId === it.itemId;
            return (
              <button
                key={it.itemId}
                type="button"
                className={'subagents-row' + (active ? ' selected' : '')}
                onClick={() => { setSelectedId(active ? '' : it.itemId); setErr(''); setNotice(''); }}
              >
                <span className={'task-ledger-dot status-' + it.ledgerStatus} aria-hidden />
                <span className="subagents-row-main">
                  <span className="subagents-row-title">
                    {it.title}
                    {it.taskKey && <code className="task-ledger-key">{it.taskKey}</code>}
                  </span>
                  <span className="subagents-row-meta">
                    {[
                      it.humanStatus,
                      it.forBot ? 'bot: ' + it.forBot : '',
                      it.messageLinks.length ? it.messageLinks.length + ' link' + (it.messageLinks.length === 1 ? '' : 's') : '',
                      formatTs(it.updatedAt),
                    ].filter(Boolean).join(' · ')}
                  </span>
                </span>
                <span className="subagents-pill">{it.ledgerStatus.replace('_', ' ')}</span>
              </button>
            );
          })}
        </div>
      )}

      {selected && (
        <div className="subagents-detail" aria-label="Task ledger detail">
          <div className="subagents-detail-head">
            <div>
              <strong>{selected.title}</strong>
              <span className="subagents-detail-id">
                {selected.itemId}{selected.taskKey ? ' · key: ' + selected.taskKey : ''}
              </span>
            </div>
            <div className="subagents-detail-actions">
              {(selected.state === 'ready' || selected.state === 'working') && (
                <button
                  type="button"
                  className="subagents-btn"
                  disabled={!!busyAction}
                  onClick={() => void doMove('submit_review')}
                >
                  {busyAction === 'submit_review' ? 'Submitting…' : 'Submit for review'}
                </button>
              )}
              {(selected.state === 'ready' || selected.state === 'working' || selected.state === 'for_review') && (
                <button
                  type="button"
                  className="subagents-btn primary"
                  disabled={!!busyAction}
                  onClick={() => void doMove('done')}
                >
                  {busyAction === 'done' ? 'Approving…' : 'Mark done'}
                </button>
              )}
              {!isTerminal ? (
                <button
                  type="button"
                  className="subagents-btn danger"
                  disabled={!!busyAction}
                  onClick={() => void doMove('cancel')}
                >
                  {busyAction === 'cancel' ? 'Canceling…' : 'Cancel'}
                </button>
              ) : (
                <button
                  type="button"
                  className="subagents-btn"
                  disabled={!!busyAction}
                  onClick={() => void doMove('reopen')}
                >
                  {busyAction === 'reopen' ? 'Reopening…' : 'Reopen'}
                </button>
              )}
            </div>
          </div>

          <div className="subagents-meta-grid">
            <span>Ledger: <b>{selected.ledgerStatus.replace('_', ' ')}</b></span>
            <span>State: <b>{selected.state}</b></span>
            {selected.forBot && <span>Bot: <b>{selected.forBot}</b></span>}
            {selected.holder && <span>Holder: <b>{selected.holder}</b></span>}
            <span>Priority: <b>P{selected.priority}</b></span>
            {selected.updatedAt > 0 && <span>Updated: <b>{formatTs(selected.updatedAt)}</b></span>}
          </div>

          {selected.brief && <p className="task-ledger-text">{selected.brief}</p>}
          {selected.question && <p className="task-ledger-text"><strong>Question:</strong> {selected.question}</p>}
          {selected.result && <p className="task-ledger-text"><strong>Result:</strong> {selected.result}</p>}

          {(selected.state === 'for_review' || activePendingReview) && (
            <form
              className="subagents-action-form"
              onSubmit={(e) => {
                if (typeof gateway.requestTaskBoardChanges === 'function') {
                  void doRequestChanges(e, selected.itemId, activePendingReview?.reviewId);
                } else {
                  e.preventDefault();
                  void doMove('request_changes', reviewFeedback);
                }
              }}
            >
              <input
                aria-label="Review decision feedback"
                placeholder="Review feedback (required for request changes, optional for approve)…"
                value={reviewFeedback}
                disabled={!!busyAction}
                onChange={(e) => setReviewFeedback(e.target.value)}
              />
              {typeof gateway.approveTaskBoardReview === 'function' && (
                <button
                  type="button"
                  className="subagents-btn primary"
                  disabled={!!busyAction}
                  onClick={() => void doApproveReview(selected.itemId, activePendingReview?.reviewId, reviewFeedback)}
                >
                  {busyAction === 'review-approve' ? 'Approving…' : 'Approve review'}
                </button>
              )}
              <button
                type="submit"
                className="subagents-btn"
                disabled={!!busyAction || (typeof gateway.requestTaskBoardChanges === 'function' && !reviewFeedback.trim())}
              >
                {busyAction === 'review-changes' || busyAction === 'request_changes' ? 'Sending…' : 'Request changes'}
              </button>
            </form>
          )}

          <div className="task-ledger-links">
            <span className="subagents-progress-label">
              Message links ({selected.messageLinks.length})
            </span>
            {selected.messageLinks.length > 0 && (
              <ul className="task-ledger-links-list">
                {selected.messageLinks.map((lnk, idx) => {
                  const extUrl = safeExternalUrl(lnk.url);
                  const caption = lnk.label || lnk.messageId || lnk.sessionId || lnk.url || 'Link';
                  return (
                    <li key={idx}>
                      <span>{caption}</span>
                      {lnk.channel && <span className="task-ledger-link-meta">{lnk.channel}</span>}
                      {lnk.sessionId && (
                        <button
                          type="button"
                          className="subagents-btn"
                          onClick={() => go('chat', lnk.sessionId!)}
                        >
                          Open chat
                        </button>
                      )}
                      {extUrl && (
                        <a href={extUrl} target="_blank" rel="noreferrer noopener" className="task-ledger-ext-link">
                          Open URL
                        </a>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}

            {typeof gateway.linkTaskBoardMessage === 'function' && (
              <form className="task-ledger-link-form" onSubmit={(e) => void doLinkMessage(e)}>
                <input
                  aria-label="Link session ID"
                  placeholder="session_id"
                  value={linkSessionId}
                  disabled={!!busyAction}
                  onChange={(e) => setLinkSessionId(e.target.value)}
                />
                <input
                  aria-label="Link message ID"
                  placeholder="message_id"
                  value={linkMessageId}
                  disabled={!!busyAction}
                  onChange={(e) => setLinkMessageId(e.target.value)}
                />
                <input
                  aria-label="Link label"
                  placeholder="label"
                  value={linkLabel}
                  disabled={!!busyAction}
                  onChange={(e) => setLinkLabel(e.target.value)}
                />
                <input
                  aria-label="Link URL"
                  placeholder="https://…"
                  value={linkUrl}
                  disabled={!!busyAction}
                  onChange={(e) => setLinkUrl(e.target.value)}
                />
                <button
                  type="submit"
                  className="subagents-btn"
                  disabled={!!busyAction || (!linkSessionId.trim() && !linkMessageId.trim() && !linkUrl.trim())}
                >
                  {busyAction === 'link' ? 'Linking…' : 'Link message'}
                </button>
              </form>
            )}
          </div>

          {(canReviews || canComments || canAttachments || canEvents) && (
            <div className="task-ledger-h7" aria-label="Task reviews, comments, attachments, and activity">
              <div className="subagents-filters" role="tablist" aria-label="Task detail sections">
                {canReviews && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={detailTab === 'reviews'}
                    className={detailTab === 'reviews' ? 'active' : ''}
                    onClick={() => setDetailTab('reviews')}
                  >
                    Reviews ({itemReviews.length})
                  </button>
                )}
                {canComments && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={detailTab === 'comments'}
                    className={detailTab === 'comments' ? 'active' : ''}
                    onClick={() => setDetailTab('comments')}
                  >
                    Comments ({comments.length})
                  </button>
                )}
                {canAttachments && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={detailTab === 'attachments'}
                    className={detailTab === 'attachments' ? 'active' : ''}
                    onClick={() => setDetailTab('attachments')}
                  >
                    Attachments ({attachments.length})
                  </button>
                )}
                {canEvents && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={detailTab === 'events'}
                    className={detailTab === 'events' ? 'active' : ''}
                    onClick={() => setDetailTab('events')}
                  >
                    Activity ({events.length})
                  </button>
                )}
              </div>

              {detailTab === 'comments' && canComments && (
                <div className="task-ledger-h7-panel">
                  {comments.length === 0 ? (
                    <p className="subagents-empty">No comments on this task yet.</p>
                  ) : (
                    <ul className="task-ledger-comments-list">
                      {comments.map((c) => (
                        <li key={c.commentId}>
                          <div className="task-ledger-comment-head">
                            <strong>{c.author}</strong>
                            <span className="task-ledger-link-meta">{c.kind}</span>
                            {c.createdAt > 0 && <span className="task-ledger-inbox-meta">{formatTs(c.createdAt)}</span>}
                          </div>
                          <p className="task-ledger-text">{c.body}</p>
                        </li>
                      ))}
                    </ul>
                  )}
                  {typeof gateway.addTaskBoardComment === 'function' && (
                    <form className="task-ledger-comment-form" onSubmit={(e) => void doAddComment(e)}>
                      <select
                        aria-label="Comment kind"
                        value={commentKind}
                        disabled={!!busyAction}
                        onChange={(e) => setCommentKind(e.target.value as TaskBoardCommentKind)}
                      >
                        <option value="comment">comment</option>
                        <option value="review">review</option>
                        <option value="status">status</option>
                      </select>
                      <input
                        aria-label="Add task comment"
                        placeholder="Add a comment or review note…"
                        value={commentBody}
                        disabled={!!busyAction}
                        onChange={(e) => setCommentBody(e.target.value)}
                      />
                      <button type="submit" className="subagents-btn" disabled={!!busyAction || !commentBody.trim()}>
                        {busyAction === 'comment' ? 'Posting…' : 'Post comment'}
                      </button>
                    </form>
                  )}
                </div>
              )}

              {detailTab === 'attachments' && canAttachments && (
                <div className="task-ledger-h7-panel">
                  {attachments.length === 0 ? (
                    <p className="subagents-empty">No attachments on this task yet.</p>
                  ) : (
                    <ul className="task-ledger-links-list">
                      {attachments.map((att) => {
                        const extUrl = safeExternalUrl(att.url);
                        return (
                          <li key={att.attachmentId}>
                            <strong>{att.name}</strong>
                            <span className="task-ledger-link-meta">{att.mimeType}</span>
                            {att.sizeBytes > 0 && <span className="task-ledger-inbox-meta">{att.sizeBytes} B</span>}
                            {att.path && <code className="task-ledger-key">{att.path}</code>}
                            {extUrl && (
                              <a href={extUrl} target="_blank" rel="noreferrer noopener" className="task-ledger-ext-link">
                                Open URL
                              </a>
                            )}
                            {att.note && <span className="task-ledger-inbox-meta">{att.note}</span>}
                            {typeof gateway.deleteTaskBoardAttachment === 'function' && (
                              <button
                                type="button"
                                className="subagents-btn danger"
                                disabled={!!busyAction}
                                onClick={() => void doDeleteAttachment(att.attachmentId, att.name)}
                              >
                                Remove
                              </button>
                            )}
                          </li>
                        );
                      })}
                    </ul>
                  )}
                  {typeof gateway.addTaskBoardAttachment === 'function' && (
                    <form className="task-ledger-link-form" onSubmit={(e) => void doAddAttachment(e)}>
                      <input
                        aria-label="Attachment name"
                        placeholder="name (e.g. spec.md)"
                        value={attName}
                        disabled={!!busyAction}
                        onChange={(e) => setAttName(e.target.value)}
                      />
                      <input
                        aria-label="Attachment URL"
                        placeholder="https://… (or path)"
                        value={attUrl}
                        disabled={!!busyAction}
                        onChange={(e) => setAttUrl(e.target.value)}
                      />
                      <input
                        aria-label="Attachment path"
                        placeholder="/path/to/file (optional)"
                        value={attPath}
                        disabled={!!busyAction}
                        onChange={(e) => setAttPath(e.target.value)}
                      />
                      <input
                        aria-label="Attachment note"
                        placeholder="note (optional)"
                        value={attNote}
                        disabled={!!busyAction}
                        onChange={(e) => setAttNote(e.target.value)}
                      />
                      <button
                        type="submit"
                        className="subagents-btn"
                        disabled={!!busyAction || !attName.trim() || (!attUrl.trim() && !attPath.trim())}
                      >
                        {busyAction === 'attachment' ? 'Adding…' : 'Add attachment'}
                      </button>
                    </form>
                  )}
                </div>
              )}

              {detailTab === 'reviews' && canReviews && (
                <div className="task-ledger-h7-panel">
                  {!isTerminal && typeof gateway.requestTaskBoardReview === 'function' && (
                    <form className="task-ledger-review-form" onSubmit={(e) => void doRequestReview(e)}>
                      <div className="task-ledger-form-row">
                        <input
                          aria-label="Reviewer (optional)"
                          placeholder="Reviewer (default: owner)"
                          value={reqReviewer}
                          disabled={!!busyAction}
                          onChange={(e) => setReqReviewer(e.target.value)}
                        />
                        <input
                          aria-label="Review summary"
                          placeholder="What should be reviewed?"
                          value={reqSummary}
                          disabled={!!busyAction}
                          onChange={(e) => setReqSummary(e.target.value)}
                        />
                      </div>
                      <div className="task-ledger-form-row">
                        <input
                          aria-label="Review checklist items"
                          placeholder="Checklist items (comma-separated, optional)…"
                          value={reqChecklist}
                          disabled={!!busyAction}
                          onChange={(e) => setReqChecklist(e.target.value)}
                        />
                        <button type="submit" className="subagents-btn primary" disabled={!!busyAction}>
                          {busyAction === 'review-request' ? 'Requesting…' : 'Request review'}
                        </button>
                      </div>
                    </form>
                  )}
                  {itemReviews.length === 0 ? (
                    <p className="subagents-empty">No reviews recorded for this task yet.</p>
                  ) : (
                    <ul className="task-ledger-comments-list">
                      {itemReviews.map((rev) => (
                        <li key={rev.reviewId}>
                          <div className="task-ledger-comment-head">
                            <span className={'task-ledger-review-badge status-' + rev.status}>
                              {rev.status.replace('_', ' ')}
                            </span>
                            <strong>reviewer: {rev.reviewer}</strong>
                            <span className="task-ledger-inbox-meta">
                              by {rev.requestedBy}{rev.createdAt > 0 ? ' · ' + formatTs(rev.createdAt) : ''}
                            </span>
                          </div>
                          {rev.summary && <p className="task-ledger-text">{rev.summary}</p>}
                          {rev.checklist.length > 0 && (
                            <ul className="task-ledger-checklist">
                              {rev.checklist.map((item, idx) => (
                                <li key={idx}>
                                  <span aria-hidden>{item.passed ? '☑' : '☐'}</span> {item.label}
                                </li>
                              ))}
                            </ul>
                          )}
                          {rev.feedback && (
                            <p className="task-ledger-text">
                              <strong>Decision{rev.decidedBy ? ' (' + rev.decidedBy + ')' : ''}:</strong> {rev.feedback}
                            </p>
                          )}
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}

              {detailTab === 'events' && canEvents && (
                <div className="task-ledger-h7-panel">
                  {events.length === 0 ? (
                    <p className="subagents-empty">No activity recorded for this task yet.</p>
                  ) : (
                    <ul className="task-ledger-events-list">
                      {events.map((ev) => (
                        <li key={ev.eventId}>
                          <span className="task-ledger-link-meta">{ev.eventType}</span>
                          <span>{ev.summary || ev.eventType}</span>
                          <span className="task-ledger-inbox-meta">
                            {ev.actor}{ev.createdAt > 0 ? ' · ' + formatTs(ev.createdAt) : ''}
                          </span>
                        </li>
                      ))}
                    </ul>
                  )}
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

export default function Page({gateway,go,back}:PageProps) {
  const views=['Overview','My Team','Group Chats','Projects','Task Board','Automations','Shared Knowledge','Administration'] as const;
  const [view,setView]=useState<typeof views[number]>('My Team');
  const nav=gateway.navigation;
  const api=gateway.destinations;
  const [roster,setRoster]=useState<Agent[]|null>();
  const [meta,setMeta]=useState(new Map<string,RecordData>());
  const [sections,setSections]=useState<string[]>([]);
  const [query,setQuery]=useState('');
  const [selected,select]=useState('');
  const [revision,refresh]=useState(0);
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState('');
  const [mode,setMode]=useState<'agent'|'section'>('agent');
  const [name,setName]=useState('');
  const [machineName,setMachineName]=useState('Local machine');
  const [draft,setDraft]=useState<Record<string,string>>({});
  const dialog=useRef<HTMLDialogElement>(null);
  const page=useRef<HTMLDivElement>(null);
  const generation=useRef(0);
  const current=roster?.find(a=>a.id===selected);
  useEffect(()=>{
    let active=true;
    async function loadMachine(){
      try {
        const info=await gateway.health?.();
        const resolved=text(info?.machineName);
        if(active && resolved) setMachineName(resolved);
      } catch { /* Keep 'Local machine' fallback when offline/unavailable. */ }
    }
    void loadMachine();
    return ()=>{active=false};
  },[gateway]);
  useEffect(()=>{
    const version=++generation.current;
    setRoster(undefined); setMeta(new Map()); setSections([]);
    async function load(){
      try {
        const agents=await nav?.agents();
        if(!Array.isArray(agents)) throw Error();
        if(version===generation.current) setRoster(agents);
      } catch { if(version===generation.current) setRoster(null); }
    }
    async function labels(){
      try {
        const info=await api?.read('agents',{});
        if(!info || version!==generation.current) return;
        if(Array.isArray(info.agents)) setMeta(new Map(info.agents.filter(record).map(a=>[text(a.id),a])));
        if(Array.isArray(info.sections)) setSections([...new Set(info.sections.map(text).filter(Boolean))]);
      } catch { /* Optional machine labels must not block the roster. */ }
    }
    void load(); void labels();
    return ()=>{generation.current++};
  },[nav,api,revision]);
  useEffect(()=>{if(page.current) page.current.scrollTop=0},[selected]);
  function open(id:string){setError(''); select(id)}
  function promptFor(kind:typeof mode){
    setDraft({});setMode(kind);setName('');setError('');dialog.current?.showModal();
  }
  async function run(kind:'agent'|'section'|'import'|'chat'){
    if(busy) return;
    const version=generation.current;
    const label=name.trim();
    setBusy(true); setError('');
    try {
      if(kind==='chat'){
        if(!current || !nav) throw Error();
        const session=await nav.chat(current.id);
        if(!session.sessionId) throw Error();
        if(version===generation.current) go('chat',session.sessionId);
        return;
      }
      let id='';
      if(kind==='agent'){
        const created=Object.keys(draft).length ? await nav?.createAgent(label,draft) : await nav?.createAgent(label);
        if(!created?.id || created.name!==label) throw Error();
        id=created.id;
      } else if(kind==='import'){
        const result=await api?.action('agents','importAgent',{});
        if(result?.cancelled===true) return;
        id=text(result?.agentId);
        if(!id) throw Error();
      } else {
        const result=await api?.action('agents','createSection',{name:label});
        if(result?.section!==label) throw Error();
      }
      if(version!==generation.current) return;
      if(id){
        const agents=await nav?.agents();
        if(!agents?.some(a=>a.id===id)) throw Error();
        if(version!==generation.current) return;
        setRoster(agents); setQuery(''); open(id);
      } else refresh(i=>i+1);
      dialog.current?.close();
    } catch {
      if(version===generation.current) setError(kind==='chat'?'Could not open this agent’s chat.':'Could not confirm this change. Check the directory before trying again.');
    } finally {if(version===generation.current) setBusy(false)}
  }
  const resolveMachine=(raw:unknown)=>{
    const value=text(raw);
    if(!value) return '';
    return value.toLocaleLowerCase()==='this device'?machineName:value;
  };
  const needle=query.trim().toLocaleLowerCase();
  const visible=roster?.filter(a=>`${a.callsign||''} ${a.name} ${a.role||''} ${resolveMachine(meta.get(a.id)?.machine)}`.toLocaleLowerCase().includes(needle))??[];
  const visibleTeamAgents=visible.filter(a=>a.kind!=='runner');
  const visibleRunnerAgents=visible.filter(a=>a.kind==='runner');
  const agentOptionLabel=(a:Agent)=>{
    const primary=(a.callsign&&a.callsign.trim())||a.name;
    const role=a.role?.trim();
    return role&&role.toLocaleLowerCase()!==primary.toLocaleLowerCase()?`${primary} · ${role}`:primary;
  };
  const grid=(agents:Agent[])=><div className="agent-directory-grid">{agents.map(a=>{
    const info=meta.get(a.id);
    const title=(a.callsign&&a.callsign.trim())||a.name;
    const roleLabel=a.role?.trim()&&a.role.trim().toLocaleLowerCase()!==title.toLocaleLowerCase()?a.role.trim():'';
    const subtitle=[roleLabel,a.kind==='runner'?'Execution runner':'',info?.isDefault===true?'Default':'',resolveMachine(info?.machine)].filter(Boolean).join(' · ');
    return <button key={a.id} disabled={busy} className="agent-directory-card" onClick={()=>open(a.id)}>
      <span className="orb" aria-hidden>{Array.from(title)[0]}</span>
      <span className="agent-directory-card-copy"><span className="agent-directory-card-name">{title}</span>
        {subtitle && <span className="agent-directory-card-meta">{subtitle}</span>}</span>
      <span className="agent-directory-card-chevron" aria-hidden>›</span>
    </button>;
  })}</div>;
  const prefs=<button className="agent-directory-settings-link" onClick={()=>go('settings:agents')}>Open in Settings</button>;
  return <div ref={page} className="nd-agents agent-directory-scroll"><div className="frame">
    <button className="crumb" disabled={busy} onClick={()=>current?open(''):back()}>‹ {current?'Agents':'Back'}</button>
    {current ? <>
      <header><h1><select aria-label="Switch agent" value={current.id} disabled={busy} onChange={e=>open(e.target.value)}>
        {roster?.map(a=><option key={a.id} value={a.id}>{agentOptionLabel(a)}</option>)}
      </select></h1>{prefs}<button className="agent-open-chat" disabled={busy} onClick={()=>void run('chat')}>{busy?'Opening…':'Open chat'}</button></header>
      {error && <p role="alert">{error}</p>}
      {nav?.agentIdentity && <IdentityEditor key={current.id} id={current.id} request={nav.agentIdentity}/>}
      <Overview key={current.id} gateway={gateway} agent={current}/>
    </> : <>
      <header><div><h1>Agents</h1><p>Team and workspaces · {machineName}</p></div>
        {view==='Administration' && <><button disabled={!api||busy} onClick={()=>promptFor('section')}>Add section</button>
        <button disabled={!api||busy} onClick={()=>void run('import')}>Import agent from file…</button>
        <button disabled={!nav||busy} onClick={()=>promptFor('agent')}>Create machine profile</button></> }
      </header>
      {error && !dialog.current?.open && <p role="alert">{error}</p>}
      <nav className="subagent-filters" aria-label="Agents">{views.map(v=><button key={v} aria-pressed={v===view} className={v===view?'active':''} onClick={()=>setView(v)}>{v}</button>)}</nav>
      {(view==='My Team'||view==='Administration') && <input type="search" aria-label="Search agents" placeholder="Search" value={query} onChange={e=>setQuery(e.target.value)} onKeyDown={e=>{if(e.key==='Escape')setQuery('')}}/>}
      <div className="agent-directory-sections">
      {(view==='My Team'||view==='Overview') && <BotTeamSection key={view} gateway={gateway} go={go} query={needle} overview={view==='Overview'}/>}
      {view==='Task Board' && <TaskLedgerSection gateway={gateway} go={go}/>}
      {view==='Automations' && <section><button onClick={()=>go('routines')}>Manage routines</button><ObjectivesSection gateway={gateway}/></section>}
      {(view==='Group Chats'||view==='Projects'||view==='Shared Knowledge') && <TeamPanel key={view} view={view} gateway={gateway} go={go}/>}
      {view==='Administration' && <><section><h2>Machine profiles <small>{roster && visible.length}</small></h2>
        {roster===undefined?<p role="status">Loading agents…</p>:roster===null?<p role="alert">Agent list unavailable. <button onClick={()=>refresh(i=>i+1)}>Retry</button></p>:<>
          {!visible.length && <p>{needle?'No results':'No agents yet.'}</p>}
          {needle?<>
            {visibleTeamAgents.length>0 && grid(visibleTeamAgents)}
            {visibleRunnerAgents.length>0 && <details open><summary>Execution Runners <small>{visibleRunnerAgents.length}</small></summary>{grid(visibleRunnerAgents)}</details>}
          </>:<>
            {grid(visibleTeamAgents.filter(a=>!sections.includes(text(meta.get(a.id)?.section))))}
            {sections.map(section=><details key={section} open><summary>{section}</summary>{grid(visibleTeamAgents.filter(a=>meta.get(a.id)?.section===section))}</details>)}
            {visibleRunnerAgents.length>0 && <details open><summary>Execution Runners <small>{visibleRunnerAgents.length}</small></summary>{grid(visibleRunnerAgents)}</details>}
          </>}
        </>}
      </section><PaperclipAdaptersSection gateway={gateway}/><SubagentRunsSection gateway={gateway} go={go}/><section><h2>All agents</h2><div className="agent-directory-shared-row"><div><div>AI accounts &amp; keys</div><div style={{fontSize:12,opacity:0.65}}>Shared by all your agents. Managed in Settings.</div></div> {prefs}</div></section></>}</div>
    </>}
    <dialog ref={dialog} aria-label={`Create ${mode}`} onCancel={e=>{if(busy)e.preventDefault()}} onClose={()=>setError('')}>
      <form onSubmit={e=>{e.preventDefault(); if(name.trim()) void run(mode)}}>
        <h2>Create {mode}</h2><input required autoFocus aria-label="Name" placeholder="Name" value={name} disabled={busy} onChange={e=>setName(e.target.value)}/>
        {mode==='agent' && nav?.agentIdentity && <details><summary>Customize identity</summary>
          <p>Enter an area of expertise to guide the template, or leave fields untouched for automatic defaults.</p>
          <IdentityFields data={draft} change={setDraft} busy={busy}/>
        </details>}
        {error && <p role="alert">{error}</p>}
        <footer><button type="button" disabled={busy} onClick={()=>dialog.current?.close()}>Cancel</button><button className="agent-open-chat" disabled={busy||!name.trim()}>{busy?'Creating…':'Create'}</button></footer>
      </form>
    </dialog>
  </div></div>;
}
