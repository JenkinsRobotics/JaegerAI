import { createContext, useEffect, useRef, useState } from 'react';

export const BesideChat = createContext<((url: string) => void) | null>(null);

function resolveAddress(input: string) {
  const value = input.trim();
  const local = /^(localhost|127\.0\.0\.1|\[::1\])([:/]|$)/i.test(value);
  const url = new URL(/^https?:\/\//i.test(value) ? value : (local ? 'http://' : 'https://') + value);
  if (/^[a-z][\w+.-]*:/i.test(value) && !local && !/^https?:\/\//i.test(value)) throw Error('Enter an HTTP or HTTPS address.');
  if (url.username || url.password || url.origin === location.origin) throw Error('Choose a page outside this Nexus window.');
  return url.href;
}

type BrowserTab = {id: number; history: string[]; at: number; revision: number};
const blank = (id: number, href = ''): BrowserTab => ({id, history: [href], at: 0, revision: 0});
export type BrowserTarget = { url: string; request: number };

export function BrowserPane({ open, target, close, reference }: {
  open: boolean; target: BrowserTarget | null; close: () => void; reference: (url: string) => void;
}) {
  const serial = useRef(1);
  const [tabs, setTabs] = useState<BrowserTab[]>([blank(1)]);
  const [selected, select] = useState(1);
  const [address, setAddress] = useState(''), [error, setError] = useState('');
  const input = useRef<HTMLInputElement>(null);
  const tab = tabs.find(t => t.id === selected)!;
  const href = tab.history[tab.at];
  function add(url = '') {
    const id = ++serial.current;
    setTabs(all => [...all, blank(id,url)]); select(id);
  }
  useEffect(() => {
    if (!target) return;
    try { add(resolveAddress(target.url)); } catch (err) { setError((err as Error).message); }
  }, [target]);
  useEffect(() => { setAddress(href); setError(''); if (open && !href) input.current?.focus(); }, [href, selected, open]);
  function edit(change: (t: BrowserTab) => BrowserTab) {
    setTabs(all => all.map(t => t.id === selected ? change(t) : t));
  }
  function navigate() {
    try {
      const url = resolveAddress(address);
      edit(t => ({...t, history:[...t.history.slice(0,t.at+1),url], at:t.at+1, revision:t.revision+1}));
      setError('');
    } catch (err) { setError((err as Error).message); }
  }
  function remove(id: number) {
    const rest = tabs.filter(t => t.id !== id);
    if (!rest.length) { const fresh=blank(++serial.current); setTabs([fresh]); select(fresh.id); }
    else { setTabs(rest); if (id === selected) select(rest[rest.length-1].id); }
  }
  return <aside id="nexus-browser-pane" className="nx-browser" hidden={!open} aria-label="Browser beside chat">
    <header><strong>Browser</strong><button aria-label="Close browser pane" onClick={close}>×</button></header>
    <nav aria-label="Browser tabs">{tabs.map(t => {
      const url = t.history[t.at], label = url ? new URL(url).host : 'New tab';
      return <span key={t.id} className="browser-tab" data-current={t.id===selected}>
        <button aria-pressed={t.id===selected} title={url || label} onClick={() => select(t.id)}>{label}</button>
        <button aria-label={'Close tab '+label} onClick={() => remove(t.id)}>×</button></span>;
    })}<button aria-label="New browser tab" onClick={() => add()}>＋</button></nav>
    <form onSubmit={e => {e.preventDefault();navigate();}}>
      <button type="button" aria-label="Back" disabled={!tab.at} onClick={() => edit(t => ({...t,at:t.at-1}))}>‹</button>
      <button type="button" aria-label="Forward" disabled={tab.at===tab.history.length-1} onClick={() => edit(t => ({...t,at:t.at+1}))}>›</button>
      <button type="button" aria-label="Reload page" disabled={!href} onClick={() => edit(t => ({...t,revision:t.revision+1}))}>↻</button>
      <input ref={input} aria-label="Browser address" placeholder="Enter a web address" value={address} onChange={e=>setAddress(e.target.value)} />
      <button disabled={!address.trim()}>Go</button>
    </form>
    {error && <p role="alert">{error}</p>}
    {href && <div className="browser-links"><button onClick={()=>reference(href)}>Add link to chat</button>
      <a href={href} target="_blank" rel="noopener noreferrer">Open externally ↗</a></div>}
    <div className="browser-pages">{tabs.map(t => t.history[t.at] && <iframe key={t.id+':'+t.revision} hidden={t.id!==selected}
      title={'Browser page '+new URL(t.history[t.at]).host} src={t.history[t.at]} referrerPolicy="no-referrer"
      sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox"/>)}</div>
  </aside>;
}
