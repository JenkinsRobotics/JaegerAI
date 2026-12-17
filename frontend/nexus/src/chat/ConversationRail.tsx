// The chats column, laid out like Hermes's: a "Chats" wordmark with filter and search buttons, a
// New chat row, an "Agents" section holding one machine ("This device") and one card per agent, with
// the agent's conversations listed under it (title, relative time). Create, switch, rename (inline)
// and delete (a confirm step: the first click asks, the second confirms; anything else cancels).
import { useEffect, useRef, useState, type KeyboardEvent } from 'react';
import { Bot, Check, ChevronDown, ListFilter, MessageSquare, Pencil, Plus, Search, Trash2, X } from 'lucide-react';
import { relativeTime } from './format.ts';
import { AGE_BUCKETS, agentTag, chatCountLabel, filterSessions, isFiltering, machineLabel, NO_FILTER, type AgeBucket } from './rail-helpers.ts';
import type { ChatSearchHit, SessionSummary } from '../gateway/index.ts';
import { excerptParts, groupHits, type ChatSearchGroup } from './search-helpers.ts';
import type { ConnectionState } from './state.ts';
import './rail.css';

export type ConversationRailProps = {
  sessions: SessionSummary[];
  selectedId: string | null;
  loaded: boolean;
  onNew: () => void;
  api?:import('../gateway/index.ts').Gateway['navigation'];
  onStart?:(agents:string[],title?:string)=>Promise<void>;
  onDetails?:()=>void;
  onSelect: (sessionId: string) => void;
  onRename: (sessionId: string, title: string) => void;
  onDelete: (sessionId: string) => void;
  /** Full-text message search across chats (GET /v1/chat/search); null means unavailable. */
  onSearchMessages?: (query: string) => Promise<ChatSearchHit[] | null>;
  /** The gateway socket's state: "Connected" while it is open, "Offline" otherwise. Defaults to "open" when not supplied. */
  connection?: ConnectionState;
  /** The one agent the column lists; defaults to "Jaeger". */
  agentName?: string;
};

const MAC = typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform);

export function ConversationRail({ api,onStart,onDetails,sessions, selectedId, loaded, onNew, onSelect, onRename, onDelete, onSearchMessages, connection = 'open', agentName = 'Jaeger' }: ConversationRailProps) {
  // The latest callback, so an inline prop does not restart the debounced search on every render.
  const searchMessages = useRef(onSearchMessages);
  searchMessages.current = onSearchMessages;
  const [hits, setHits] = useState<{ query: string; groups: ChatSearchGroup[] | null } | null>(null);
  const [panel,pick]=useState<'choose'|'group'|'create'|'device'|'agent'|null>(null);
  const [deviceOpen,expand]=useState(true);
  const [agents,setAgents]=useState<{id:string;name:string}[]>([]);
  const [notice,report]=useState('');
  const [busy,working]=useState(false);
  useEffect(()=>{
    let live=true;report('');
    if(panel==='choose'||panel==='group')api?.agents().then(rows=>{if(live){setAgents(rows);if(panel==='group'&&rows.length<2)report('Group chat needs at least two agents.');}}).catch(()=>{if(live)report('Agent directory not connected.');});
    return()=>{live=false;};
  },[api,panel]);
  async function submit(ids:string[],title?:string){
    if(busy)return;
    working(true);
    try{
      if(panel==='create'&&api&&title){const agent=await api.createAgent(title);setAgents(old=>[...old,agent]);report('Created '+agent.name);}
      else if(onStart){await onStart(ids,title);pick(null);}
    }catch{report('Jaeger did not confirm this action.');}finally{working(false);}
  }
  const [renaming, setRenaming] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [confirming, setConfirming] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [filter, setFilter] = useState(NO_FILTER);
  const [filterOpen, setFilterOpen] = useState(false);
  // Close the filter menu on Escape (capture phase, so the chat root does not also treat it as "stop the reply") or on a press outside.
  const filterRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!filterOpen) return;
    const onKey = (e: globalThis.KeyboardEvent) => { if (e.key === 'Escape') { e.stopPropagation(); setFilterOpen(false); } };
    const onDown = (e: PointerEvent) => { if (!filterRef.current?.contains(e.target as Node)) setFilterOpen(false); };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onDown);
    return () => { document.removeEventListener('keydown', onKey, true); document.removeEventListener('pointerdown', onDown); };
  }, [filterOpen]);
  const [searchOpen, setSearchOpen] = useState(false);
  const [agentsOpen, setAgentsOpen] = useState(true);
  const [agentOpen, setAgentOpen] = useState(true);
  const input = useRef<HTMLInputElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const machine = connection === 'open' ? 'Connected' : 'Offline';
  const visible = loaded ? filterSessions(sessions, filter) : [];

  useEffect(() => {
    if (renaming) input.current?.focus();
  }, [renaming]);
  useEffect(() => {
    if (!confirming) return;
    const t = setTimeout(() => setConfirming(null), 6000); // the question goes away on its own
    return () => clearTimeout(t);
  }, [confirming]);
  useEffect(() => {
    if (searchOpen) search.current?.focus();
  }, [searchOpen]);
  const messageQuery = searchOpen && onSearchMessages ? filter.query.trim() : '';
  useEffect(() => {
    if (messageQuery.length < 2) { setHits(null); return; }
    let live = true;
    const timer = setTimeout(() => {
      const run = searchMessages.current;
      if (!run) return;
      void run(messageQuery).then((rows) => { if (live) setHits({ query: messageQuery, groups: rows ? groupHits(rows) : null }); });
    }, 250);
    return () => { live = false; clearTimeout(timer); };
  }, [messageQuery]);

  const startRename = (s: SessionSummary) => {
    setConfirming(null);
    setDraft(s.title);
    setRenaming(s.sessionId);
  };
  const commitRename = () => {
    if (renaming && draft.trim()) onRename(renaming, draft);
    setRenaming(null);
    setDraft('');
  };
  const onRenameKey = (e: KeyboardEvent<HTMLInputElement>) => {
    e.stopPropagation(); // Escape closes the rename instead of stopping a reply
    if (e.key === 'Enter') commitRename();
    if (e.key === 'Escape') { setRenaming(null); setDraft(''); }
  };
  const onSearchKey = (e: KeyboardEvent<HTMLInputElement>) => {
    e.stopPropagation(); // typing a title must not fire the chat shortcuts; Escape closes the search
    if (e.key === 'Escape') closeSearch();
  };

  const newChat = async () => {
    setCreating(true);
    await onNew();
    setCreating(false);
  };

  const closeSearch = () => {
    setSearchOpen(false);
    setFilter((f) => ({ ...f, query: '' }));
  };
  const toggleSearch = () => {
    if (searchOpen) closeSearch();
    else { setFilterOpen(false); setSearchOpen(true); }
  };
  const pickBucket = (id: AgeBucket) => {
    setFilter((f) => ({ ...f, bucket: id }));
    setFilterOpen(false);
  };

  const filtering = isFiltering(filter);
  const tag = agentTag(agentName);

  return (
    <aside className="nx-chat-rail nx-rail" aria-label="Chats">
      <div className="nx-chat-rail-head nx-rail-head">
        <h1 className="nx-chat-rail-heading nx-rail-wordmark">Chats</h1>
        <div className="nx-rail-head-actions">
          <button type="button" className="nx-rail-icon-button" aria-label="Filter chats" title="Filter chats" aria-haspopup="menu" aria-expanded={filterOpen} onClick={() => { setFilterOpen((o) => !o); }}>
            <ListFilter size={16} />
          </button>
          <button type="button" className="nx-rail-icon-button" aria-label="Search chats" title="Search chats" aria-pressed={searchOpen} onClick={toggleSearch}>
            <Search size={16} />
          </button>
          {filterOpen ? (
            <div ref={filterRef} className="nx-rail-menu" role="menu" aria-label="Filter chats by age">
              {AGE_BUCKETS.map((b) => (
                <button key={b.id} type="button" role="menuitemradio" aria-checked={filter.bucket === b.id} className="nx-rail-menu-item" onClick={() => pickBucket(b.id)}>
                  {b.label}
                  {filter.bucket === b.id ? <Check size={13} /> : null}
                </button>
              ))}
            </div>
          ) : null}
        </div>
      </div>
      {searchOpen ? (
        <label className="nx-rail-search">
          <Search size={16} />
          <input ref={search} type="search" placeholder="Search chats" value={filter.query} onChange={(e) => setFilter((f) => ({ ...f, query: e.target.value }))} onKeyDown={onSearchKey} aria-label="Search chats" />
          <button type="button" className="nx-rail-icon-button" aria-label="Close search" onClick={closeSearch}><X size={14} /></button>
        </label>
      ) : null}
      {messageQuery.length >= 2 ? (
        <section className="nx-rail-hits" aria-label="Messages matching the search" aria-live="polite">
          <h2>Messages</h2>
          {!hits || hits.query !== messageQuery ? <p>Searching…</p>
            : hits.groups === null ? <p>Message search unavailable.</p>
            : !hits.groups.length ? <p>No messages match.</p>
            : hits.groups.map((g) => (
              <button key={g.sessionId} type="button" className="nx-rail-hit" aria-current={g.sessionId === selectedId ? 'true' : undefined}
                onClick={() => { onSelect(g.sessionId); closeSearch(); }}>
                <strong>{g.title}</strong>
                {g.hits.map((h) => (
                  <span key={h.messageId} className="nx-rail-hit-excerpt">
                    {excerptParts(h.excerpt).map((part, i) => (part.hit ? <mark key={i}>{part.text}</mark> : <span key={i}>{part.text}</span>))}
                  </span>
                ))}
              </button>
            ))}
        </section>
      ) : null}
      <div className="nx-chat-rail-list nx-rail-list" role="listbox" aria-label="Conversation list">
        <div className="nx-chat-new nx-rail-new" role="group" aria-label="New chat">
          <button type="button" className="nx-rail-new-main" onClick={() => void newChat()} disabled={creating} title="New chat (⌃⌘N / Ctrl+K)">
            <MessageSquare size={16} className="nx-rail-new-icon" />
            <span className="nx-rail-new-label">New chat</span>
            <span className="nx-rail-keys" aria-hidden="true">
              {MAC ? <><kbd>⌃</kbd><kbd>⌘</kbd><kbd>N</kbd></> : <><kbd>Ctrl</kbd><kbd>K</kbd></>}
            </span>
          </button>
          <button type="button" className="nx-rail-new-agent" aria-label={`New chat in: ${agentName}`} title={`New chat in: ${agentName}`} aria-expanded={panel==='choose'} onClick={()=>pick(panel==='choose'?null:'choose')}>
            <span className="nx-rail-tag">{tag}</span>
            <ChevronDown size={12} className="nx-rail-chevron" />
          </button>
        </div>
        {panel&&<div className="nx-agent-actions" onKeyDown={e=>{if(e.key==='Escape'){e.stopPropagation();pick(null);}}}>
          <button aria-label="Close actions" style={{float:'right'}} onClick={()=>pick(null)}>×</button>
          {panel==='choose'&&<><strong>New chat in</strong><button onClick={()=>{pick(null);void newChat();}}>{agentName} · This device</button>
            {agents.map(a=><button key={a.id} disabled={busy} onClick={()=>void submit([a.id])}>{a.name}</button>)}</>}
          {panel==='device'&&<><strong>This device · {machine}</strong><button onClick={()=>pick('create')}>New agent</button><button onClick={()=>pick('group')}>New group chat</button></>}
          {panel==='agent'&&<><button onClick={()=>{pick(null);void newChat();}}>New chat</button><button onClick={()=>{pick(null);onDetails?.();}}>Agent details</button></>}
          {(panel==='create'||panel==='group')&&<form onSubmit={e=>{e.preventDefault();const data=new FormData(e.currentTarget);const title=String(data.get('name')||'').trim();const ids=data.getAll('member').map(String);if(panel==='group'&&ids.length<2){report('Select at least two agents.');return;}if(title)void submit(ids,title);}}>
            <strong>{panel==='create'?'New agent':'New group chat'}</strong>
            <input required name="name" placeholder="Name" aria-label="Name"/>
            {panel==='group'&&agents.map(a=><label key={a.id}><input name="member" type="checkbox" value={a.id}/>{a.name}</label>)}
            <button disabled={busy||panel==='group'&&agents.length<2}>Create</button></form>}
          {notice&&<small role="status">{notice}</small>}
        </div>}
        <section className="nx-rail-section" aria-label="Agents">
          <div className="nx-rail-section-header">
            <button type="button" className="nx-rail-section-title" aria-expanded={agentsOpen} onClick={() => setAgentsOpen((o) => !o)}>
              <span className="nx-rail-section-label">Agents</span>
              <ChevronDown size={16} className="nx-rail-chevron" />
            </button>
            <span className="nx-rail-count" aria-label="1 agent">1</span>
            <button className="nx-rail-icon-button" title="New group chat" aria-label="New group chat" onClick={()=>pick('group')}><Plus size={15}/></button>
          </div>
          {agentsOpen ? (
            <div className="nx-rail-section-body">
              <div className="nx-rail-machine">
                <div className="nx-rail-machine-head" data-tone={connection === 'open' ? 'online' : 'offline'}>
                  <button className="nx-rail-machine-row" aria-expanded={deviceOpen} aria-label={deviceOpen?'Collapse agents for This device':'Expand agents for This device'} onClick={()=>expand(!deviceOpen)}><i className="nx-rail-dot" /><span className="nx-rail-machine-name">This device</span></button>
                  <button aria-label="Device details and actions: This device" onClick={()=>pick('device')} className="nx-rail-machine-status" data-machine={machine}><span className="nx-rail-status-value">{machine}</span></button>
                  <button className="nx-rail-icon-button" aria-label="New agent: This device" onClick={()=>pick('create')}><Plus size={14}/></button>
                </div>
                <div className="nx-rail-agents" style={deviceOpen?undefined:{display:"none"}}>
                  <div className="nx-rail-agent" data-open={agentOpen || undefined}>
                    <div className="nx-rail-agent-head">
                      <span className="nx-rail-orb" aria-hidden="true"><Bot size={18} /></span>
                      <button className="nx-rail-agent-text" aria-label={`Agent actions: ${agentName}`} onClick={()=>pick('agent')}>
                        <span className="nx-rail-agent-name">{agentName}</span>
                        <span className="nx-rail-agent-sub" data-offline={connection === 'open' ? undefined : true}>{chatCountLabel(sessions.length)} · {connection === 'open' ? 'Ready' : 'Offline'}</span>
                      </button>
                      <button type="button" className="nx-rail-icon-button nx-rail-agent-caret" aria-label={agentOpen ? `Collapse: ${agentName}` : `Expand: ${agentName}`} aria-expanded={agentOpen} onClick={() => setAgentOpen((o) => !o)}>
                        <ChevronDown size={14} className="nx-rail-chevron" />
                      </button>
                    </div>
                    {agentOpen ? (
                      <div className="nx-rail-agent-sessions" role="group" aria-label={`Chats with ${agentName}`}>
                        {!loaded ? <div className="nx-chat-rail-empty">Loading conversations…</div> : null}
                        {loaded && sessions.length === 0 ? <div className="nx-chat-rail-empty">No conversations yet.</div> : null}
                        {loaded && sessions.length > 0 && visible.length === 0 ? <div className="nx-chat-rail-empty">No chats match this filter.</div> : null}
                        {visible.map((s) => {
                          const active = s.sessionId === selectedId;
                          if (renaming === s.sessionId) {
                            return (
                              <div key={s.sessionId} className="nx-chat-rail-item nx-chat-rail-item-active nx-chat-rail-item-editing">
                                <input ref={input} className="nx-chat-rename" value={draft} onChange={(e) => setDraft(e.target.value)} onBlur={commitRename} onKeyDown={onRenameKey} aria-label="Conversation title" />
                                <button type="button" className="nx-chat-icon-button" title="Save" aria-label="Save title" onMouseDown={(e) => e.preventDefault()} onClick={commitRename}><Check size={14} /></button>
                                <button type="button" className="nx-chat-icon-button" title="Cancel" aria-label="Cancel rename" onMouseDown={(e) => e.preventDefault()} onClick={() => { setRenaming(null); setDraft(''); }}><X size={14} /></button>
                              </div>
                            );
                          }
                          return (
                            <div key={s.sessionId} className={`nx-chat-rail-item nx-rail-row${active ? ' nx-chat-rail-item-active' : ''}`} role="option" aria-selected={active}>
                              <button type="button" className="nx-chat-rail-select" onClick={() => onSelect(s.sessionId)} title={s.title}>
                                <span className="nx-chat-rail-title">{s.title || 'Untitled'}</span>
                                <span className="nx-chat-rail-time">{relativeTime(s.updatedAt)}</span>
                              </button>
                              {confirming === s.sessionId ? (
                                <span className="nx-chat-rail-confirm" role="group" aria-label="Delete this conversation?">
                                  <button type="button" className="nx-chat-icon-button nx-chat-icon-danger" title="Yes, delete" aria-label="Yes, delete" onClick={() => { setConfirming(null); onDelete(s.sessionId); }}><Check size={14} /></button>
                                  <button type="button" className="nx-chat-icon-button" title="Keep it" aria-label="Keep it" onClick={() => setConfirming(null)}><X size={14} /></button>
                                  <span className="nx-chat-rail-confirm-text">Delete?</span>
                                </span>
                              ) : (
                                <span className="nx-chat-rail-actions">
                                  <button type="button" className="nx-chat-icon-button" title="Rename" aria-label="Rename conversation" onClick={() => startRename(s)}><Pencil size={13} /></button>
                                  <button type="button" className="nx-chat-icon-button nx-chat-icon-danger" title="Delete" aria-label="Delete conversation" onClick={() => setConfirming(s.sessionId)}><Trash2 size={13} /></button>
                                </span>
                              )}
                            </div>
                          );
                        })}
                      </div>
                    ) : null}
                  </div>
                </div>
              </div>
            </div>
          ) : null}
        </section>
        {filtering ? (
          <button type="button" className="nx-rail-clear" onClick={() => { setFilter(NO_FILTER); if (!searchOpen) closeSearch(); }}>
            <X size={12} /> Clear {filter.bucket !== 'all' ? AGE_BUCKETS.find((b) => b.id === filter.bucket)?.label : 'search'}{filter.bucket !== 'all' && filter.query.trim() ? ' and search' : ''}
          </button>
        ) : null}
      </div>
    </aside>
  );
}