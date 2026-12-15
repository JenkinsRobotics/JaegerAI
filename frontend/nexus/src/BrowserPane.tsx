import { createContext, useEffect, useRef, useState } from 'react';
import { FilePlus2, FileText, FolderOpen, GitPullRequest, Globe2, Search, Terminal } from 'lucide-react';
import './browser-pane.css';

export const BesideChat = createContext<((url: string) => void) | null>(null);

function resolveAddress(input: string) {
  const value = input.trim();
  const local = /^(localhost|127\.0\.0\.1|\[::1\])([:/]|$)/i.test(value);
  if (/^[a-z][\w+.-]*:/i.test(value) && !local && !/^https?:\/\//i.test(value)) throw Error('Enter an HTTP or HTTPS address.');
  let url: URL;
  try {
    url = new URL(/^https?:\/\//i.test(value) ? value : (local ? 'http://' : 'https://') + value);
  } catch {
    throw Error('Enter a valid web address or choose a matching file.');
  }
  if (url.username || url.password || url.origin === location.origin) throw Error('Choose a page outside this Nexus window.');
  return url.href;
}

function parseStartSeconds(raw: string | null): number {
  if (!raw) return 0;
  if (/^\d+$/.test(raw)) return Number(raw);
  let total = 0;
  const h = raw.match(/(\d+)h/i), m = raw.match(/(\d+)m/i), s = raw.match(/(\d+)s/i);
  if (h) total += Number(h[1]) * 3600;
  if (m) total += Number(m[1]) * 60;
  if (s) total += Number(s[1]);
  return total;
}

/** YouTube watch/shorts/youtu.be pages block iframes via X-Frame-Options; transform them to playable embed URLs. */
function toEmbedUrl(href: string): string {
  try {
    const u = new URL(href);
    const host = u.hostname.replace(/^www\./i, '').toLowerCase();
    let vid = '';
    if (host === 'youtu.be') {
      vid = u.pathname.split('/').filter(Boolean)[0] ?? '';
    } else if (host === 'youtube.com' || host === 'm.youtube.com' || host === 'music.youtube.com') {
      if (u.pathname === '/watch') vid = u.searchParams.get('v') ?? '';
      else {
        const m = u.pathname.match(/^\/(?:embed|shorts|live)\/([A-Za-z0-9_-]{6,})/);
        if (m) vid = m[1];
      }
    }
    if (vid && /^[A-Za-z0-9_-]{6,}$/.test(vid)) {
      const params = new URLSearchParams({ autoplay: '1', rel: '0', playsinline: '1' });
      const start = parseStartSeconds(u.searchParams.get('t') || u.searchParams.get('start'));
      if (start > 0) params.set('start', String(start));
      return `https://www.youtube.com/embed/${vid}?${params.toString()}`;
    }
  } catch { /* fall through */ }
  return href;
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
  const picker = useRef<HTMLInputElement>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [fileView, setFileView] = useState<{name: string; text: string} | null>(null);
  const fileRequest = useRef(0);
  const tab = tabs.find(t => t.id === selected)!;
  const href = tab.history[tab.at];
  function add(url = '') {
    if (url && tabs.length === 1 && !tabs[0].history[tabs[0].at]) {
      const id = tabs[0].id;
      setTabs([{ ...tabs[0], history: [url], at: 0, revision: tabs[0].revision + 1 }]);
      select(id);
      return;
    }
    const id = ++serial.current;
    setTabs(all => [...all, blank(id, url)]);
    select(id);
  }
  useEffect(() => {
    if (!target) return;
    try { add(resolveAddress(target.url)); } catch (err) { setError((err as Error).message); }
  }, [target]);
  useEffect(() => { setAddress(href); setError(''); }, [href, selected]);
  const query = address.trim().toLowerCase();
  const matchingFiles = query ? files.filter(file => file.name.toLowerCase().includes(query)) : files;
  function changeAddress(value: string) {
    setAddress(value);
    setError('');
  }
  function dismissFile() {
    fileRequest.current++;
    setFileView(null);
  }
  async function viewFile(file: File) {
    const request = ++fileRequest.current;
    setError('');
    try {
      const sample = await file.slice(0, 128 * 1024).text();
      if (request !== fileRequest.current) return;
      setFileView({
        name: file.name,
        text: sample.includes('\0') ? 'Preview is available for text files.' :
          sample + (file.size > 128 * 1024 ? '\n\n[Preview truncated]' : ''),
      });
    } catch {
      if (request === fileRequest.current) setError('Could not read this file.');
    }
  }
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
  return <aside id="nexus-browser-pane" className="nx-browser" data-open={open} hidden={!open} aria-label="Browser beside chat">
    <header className="browser-strip">
    <nav aria-label="Browser tabs">{tabs.map(t => {
      const url = t.history[t.at], label = url ? new URL(url).host : 'New tab';
      return <span key={t.id} className="browser-tab" data-current={t.id===selected}>
        <button aria-pressed={t.id===selected} title={url || label} onClick={() => { dismissFile(); select(t.id); }}><Globe2 size={15} aria-hidden="true" /><span>{label}</span></button>
        <button aria-label={'Close tab '+label} onClick={() => { if (t.id === selected) dismissFile(); remove(t.id); }}>×</button></span>;
    })}<button aria-label="New browser tab" onClick={() => { dismissFile(); add(); }}>＋</button></nav>
    <button aria-label="Close browser pane" onClick={close}>×</button>
    </header>
    {(href || tab.history.length > 1) && <form onSubmit={e => {e.preventDefault();navigate();}}>
      <button type="button" aria-label="Back" disabled={!tab.at} onClick={() => edit(t => ({...t,at:t.at-1}))}>‹</button>
      <button type="button" aria-label="Forward" disabled={tab.at===tab.history.length-1} onClick={() => edit(t => ({...t,at:t.at+1}))}>›</button>
      <button type="button" aria-label="Reload page" disabled={!href} onClick={() => edit(t => ({...t,revision:t.revision+1}))}>↻</button>
      <input aria-label="Browser address" placeholder="Enter a web address" value={address} onChange={e=>changeAddress(e.target.value)} />
      <button disabled={!address.trim()}>Go</button>
    </form>}
    {error && <p className="browser-error" role="alert">{error}</p>}
    {href && <div className="browser-links"><button onClick={()=>reference(href)}>Add link to chat</button>
      <a href={href} target="_blank" rel="noopener noreferrer">Open externally ↗</a></div>}
    <div className="browser-pages">
      {!href && <div className="browser-start">
        {fileView ? <section className="browser-file-view" aria-label="File preview">
          <button onClick={dismissFile}>‹ Back to files</button>
          <h2>{fileView.name}</h2>
          <pre>{fileView.text}</pre>
        </section> : <div className="browser-launcher">
          <form className="browser-search" onSubmit={event => {
            event.preventDefault();
            if (!query) return;
            if (matchingFiles.length === 1 && !/^(https?:\/\/|localhost[:/]|127\.0\.0\.1[:/])/i.test(query)) {
              void viewFile(matchingFiles[0]);
            } else navigate();
          }}>
            <Search size={19} aria-hidden="true" />
            <input ref={input} aria-label="Search files or enter a URL" placeholder="Search files or enter a URL" value={address} onChange={event => changeAddress(event.target.value)} />
          </form>
          <h2>Workspace shortcuts</h2>
          <div className="browser-shortcuts">
            <button disabled><Terminal aria-hidden="true" />Terminal<small>Unavailable</small></button>
            <button onClick={() => { add(); input.current?.focus(); }}><FilePlus2 aria-hidden="true" />New page</button>
            <button disabled><GitPullRequest aria-hidden="true" />Changes<small>Unavailable</small></button>
            <button onClick={() => picker.current?.click()}><FolderOpen aria-hidden="true" />Files</button>
          </div>
          {files.length > 0 && <section className="browser-file-list" aria-label="Selected files">
            <h2>Selected files</h2>
            {matchingFiles.length ? matchingFiles.map((file, index) => (
              <button key={index} onClick={() => void viewFile(file)}><FileText size={16} aria-hidden="true" />{file.name}</button>
            )) : <p>No matching files.</p>}
          </section>}
        </div>}
      </div>}
      <input ref={picker} type="file" multiple hidden onChange={event => {
        setFiles(Array.from(event.target.files ?? []));
        setAddress('');
        setError('');
        event.target.value = '';
      }} />
      {tabs.map(t => t.history[t.at] && <iframe key={t.id+':'+t.revision} hidden={t.id!==selected}
      title={'Browser page '+new URL(t.history[t.at]).host} src={toEmbedUrl(t.history[t.at])} referrerPolicy="strict-origin-when-cross-origin"
      allow="autoplay; encrypted-media; picture-in-picture; fullscreen; clipboard-write" allowFullScreen
      sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox"/>)}</div>
  </aside>;
}
