/* Adapted from Hermes Desktop capabilities/index.tsx and catalog/catalog-browser.tsx.
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.*/
import {useEffect, useState} from 'react';
import {ArrowLeft, Check, LayoutGrid, List, Package, Plus, Search} from 'lucide-react';
import type {MarketProps} from './shared';
import './market.css';

const tabs = {tools: 'Jaeger tools', plugins: 'Plugins', skills: 'Skills'};
type Tab = keyof typeof tabs;
type Kind = Exclude<Tab, 'tools'>;
type Entry = {id:string; label:string; description:string; installed:boolean; installable?:boolean};
// destinations.read('market', {kind: 'plugins'|'skills'}) -> {items: Entry[]} (public metadata only).
// destinations.action('market','install',{kind,id}) -> {id,installed:true}; re-read for authoritative state.
function isEntry(value: unknown): value is Entry {
  if (!value || typeof value !== 'object') return false;
  const e = value as Partial<Entry>;
  return typeof e.id === 'string' && !!e.id && typeof e.label === 'string' && !!e.label &&
    typeof e.description === 'string' && typeof e.installed === 'boolean';
}

function Catalog({gateway, kind, matches, clear}: Pick<MarketProps,'gateway'> & {
  kind: Kind; matches:(text:string)=>boolean; clear:()=>void;
}) {
  const [entries,setEntries] = useState<Entry[] | null>(null);
  const [revision,reload] = useState(0);
  const [message,setMessage] = useState('');
  const [pending,setPending] = useState<string>();
  const api = gateway.destinations;
  useEffect(() => {
    let current = true;
    setEntries(null);
    setMessage('');
    async function load() {
      try {
        const data = await api?.read('market',{kind});
        if (!Array.isArray(data?.items) || !data.items.every(isEntry)) throw Error();
        if (current) setEntries(data.items);
      } catch {
        if (current) setMessage(`${tabs[kind]} catalog unavailable.`);
      }
    }
    void load();
    return () => { current = false; };
  },[api,kind,revision]);

  async function install(entry:Entry) {
    if (pending || !window.confirm(`Install ${entry.label} in Jaeger? This will not add a sidebar shortcut.`)) return;
    setPending(entry.id);
    setMessage('');
    try {
      const result = await api?.action('market','install',{kind,id:entry.id});
      if (result?.id !== entry.id || result.installed !== true) throw Error();
      reload(r=>r+1);
    } catch {
      setMessage('Installation not confirmed. Refresh the catalog before trying again.');
    } finally { setPending(undefined); }
  }
  const visible = entries?.filter(e=>matches(`${e.label} ${e.description}`));
  return <>
    {message && <p role="status">{message} <button onClick={()=>reload(r=>r+1)}>Refresh</button></p>}
    {!entries && !message && <p role="status">Loading {kind}…</p>}
    {entries && !entries.length && <p>No {kind} available.</p>}
    {!!entries?.length && !visible?.length && <NoResults clear={clear}/>}
    <div className="nm-grid">{visible?.map(e=><article key={e.id}>
      <div className="nm-name"><Package size={20}/>{e.label}</div>
      <p>{e.description}</p>
      {e.installed ? <span>Installed</span> : e.installable === true ?
        <button disabled={!!pending || !!message} onClick={()=>void install(e)}>{pending===e.id?'Installing…':'Install'}</button> :
        <span>Install unavailable</span>}
    </article>)}</div>
  </>;
}

function NoResults({clear}:{clear:()=>void}) {
  return <p role="status">No matches. <button onClick={clear}>Clear search</button></p>;
}

export default function Page({gateway,go,back,items,pinned,busy,note,toggle}:MarketProps) {
  const [tab,setTab] = useState<Tab>('tools');
  const [query,setQuery] = useState('');
  const [list,setList] = useState(false);
  const [onlyPinned,setOnlyPinned] = useState(false);
  const matches = (text:string)=>text.toLowerCase().includes(query.trim().toLowerCase());
  const tools = items.filter(item=>matches(item.label) && (!onlyPinned || pinned.includes(item.id)));
  function clear() { setQuery(''); setOnlyPinned(false); }
  return <section className="nd-market" data-list={list} aria-label="Jaeger Market">
    <header>
      <button aria-label="Back" onClick={back}><ArrowLeft size={16}/></button>
      <h1>Jaeger Market</h1>
      <p>Open Jaeger tools and manage sidebar shortcuts. Plugins and skills install separately.</p>
    </header>
    <div className="nm-bar">
      <div className="nm-tabs" role="group" aria-label="Market sections">
        {(Object.keys(tabs) as Tab[]).map(key=><button key={key} aria-pressed={tab===key}
          onClick={()=>{if(tab!==key){clear();setTab(key);}}}>{tabs[key]}</button>)}
      </div>
      <div className="nm-controls">
        <label><Search size={15}/><input type="search" aria-label={`Search ${tabs[tab]}`} placeholder={`Search ${tabs[tab]}`}
          value={query} onChange={e=>setQuery(e.target.value)}/></label>
        {tab==='tools' && <button aria-pressed={onlyPinned} onClick={()=>setOnlyPinned(!onlyPinned)}>In sidebar</button>}
        <button aria-label={list?'Grid view':'List view'} onClick={()=>setList(!list)}>{list?<LayoutGrid size={16}/>:<List size={16}/>}</button>
      </div>
    </div>
    {tab!=='tools' ? <Catalog key={tab} kind={tab} gateway={gateway} matches={matches} clear={clear}/> : <>
      {(note || busy) && <p role="status">{note || 'Saving sidebar…'}</p>}
      {!items.length ? <p>Jaeger tools unavailable.</p> : !tools.length && <p role="status">
        {onlyPinned && !query.trim()?'No tools in the sidebar.':'No matching tools.'} <button onClick={clear}>Show all tools</button>
      </p>}
      <div className="nm-grid">{tools.map(item=>{
        const added = pinned.includes(item.id);
        const action = added?'Remove from sidebar':'Add to sidebar';
        return <article key={item.id}>
          <button className="nm-name" aria-label={`Open ${item.label}`} onClick={()=>go(item.id)}>{item.icon}{item.label}</button>
          <button disabled={busy} aria-label={`${action}: ${item.label}`} aria-pressed={added} onClick={()=>toggle(item.id)}>
            {added?<Check size={14}/>:<Plus size={14}/>}{action}
          </button>
        </article>;
      })}</div>
    </>}
  </section>;
}
