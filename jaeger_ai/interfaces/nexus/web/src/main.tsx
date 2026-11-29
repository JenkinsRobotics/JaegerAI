import { Bot, Brain, Building2, Clapperboard, Compass, Cpu, Film, MessageSquare, Plug, SlidersHorizontal, Sparkles, Target, Users, Workflow, Wrench } from 'lucide-react';
// Jaeger AI's NexusUI screen, copied from Omni's, in the NexusUI app shell (app-shell/: Aether Studio's sidebar, no header).
// Chat: the avatar (the face it wears: Jaeger Avatar's flat face in Jaeger's own frozen look, or a pack's VRM such as
// Vita, speaking with Jaeger Agent's Kokoro voice) beside the chat, which runs on the Gateway. The other pages are the Swift app's native surfaces (INVENTORY.md).
// `#pill` is Quick Ask.
import { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import './aether-tokens.css';
import './app.css';
import { health, hear, interrupt, listen, loadConfig, newChat, pending, say, sayWithImages, wear, type Config, type Health } from './agent.ts';
import { attach } from './attach.ts';
import { recordClip } from './mic.ts';
import { empty, onEvent, sent, type AgentEvent, type Chat as ChatState } from './chat.ts';
import { useRunState } from './RunControls';
import { Chat } from './Chat.tsx';
import { Settings, Shell } from './Shell.tsx';
import { FacePicker, Stage } from './Stage.tsx';
import { moodFor } from './mood.ts';
import { voice } from './voice.ts';
import { BesideChat, BrowserPane, type BrowserTarget } from './BrowserPane.tsx';
import { AppShell, type ShellSection } from './app-shell/AppShell.tsx';

const speaker = voice();   // her voice: each reply's sound, played here; the face's mouth follows its loudness
type Seen = { at: string; kind: string; text: string };
const PILL = location.hash === '#pill';
type Destination = { id: string; label: string; icon: React.ReactNode; path?: string };
const SECTIONS: (Omit<ShellSection, 'items'> & { items: Destination[] })[] = [
  { id: 'workspace', title: 'Workspace', items: [
    { id: 'chat', label: 'Chat', icon: <MessageSquare strokeWidth={1.8} /> },
    { id: 'office', label: 'Office', icon: <Building2 strokeWidth={1.8} />, path: '/office' },
    { id: 'tasks', label: 'Tasks', icon: <Workflow strokeWidth={1.8} /> },
    { id: 'goals', label: 'Goals', icon: <Target strokeWidth={1.8} />, path: '/goals' },
  ] },
  { id: 'studio', title: 'Studio', items: [
    { id: 'youtube', label: 'YouTube', icon: <Clapperboard strokeWidth={1.8} />, path: '/youtube' },
    { id: 'studio', label: 'Media Studio', icon: <SlidersHorizontal strokeWidth={1.8} />, path: '/studio' },
    { id: 'media', label: 'Media & Outputs', icon: <Film strokeWidth={1.8} />, path: '/library' },
    { id: 'research', label: 'Research', icon: <Compass strokeWidth={1.8} />, path: '/research' },
  ] },
  { id: 'system', title: 'System', items: [
    { id: 'characters', label: 'Characters', icon: <Users strokeWidth={1.8} />, path: '/characters' },
    { id: 'tools', label: 'Tools', icon: <Wrench strokeWidth={1.8} />, path: '/tools' },
    { id: 'skills', label: 'Skills', icon: <Sparkles strokeWidth={1.8} />, path: '/skills' },
    { id: 'memory', label: 'Memory', icon: <Brain strokeWidth={1.8} />, path: '/memory' },
    { id: 'integrations', label: 'Integrations', icon: <Plug strokeWidth={1.8} />, path: '/integrations' },
    { id: 'models', label: 'Models', icon: <Cpu strokeWidth={1.8} />, path: '/models' },
    { id: 'droid', label: 'Droid', icon: <Bot strokeWidth={1.8} /> },
  ] },
  { id: 'mac', title: 'Mac shell', items: [
    { id: 'activity', label: 'Activity', icon: 'history' },
    { id: 'status', label: 'Status & stack', icon: 'dashboard' },
    { id: 'mac', label: 'Mac', icon: 'display' },
  ] },
];
const destinations: Destination[] = SECTIONS.flatMap(section => section.items);

function useAgent() {
  const [chat, setChat] = useState<ChatState>(empty);
  const [stopNotice, setStopNotice] = useState('');
  const stopVersion = useRef(0);
  const clearStop = () => { stopVersion.current++; setStopNotice(''); };
  const [seen, setSeen] = useState<Seen[]>([]);
  const [mic, setMic] = useState(false);
  const [pendingPics, setPendingPics] = useState<string[]>([]);
  const [mood, setMood] = useState('neutral');
  const stopMic = useRef<(() => Promise<string>) | null>(null);
  useEffect(() => listen((e: AgentEvent & { pcm?: string; rate?: number }) => {
    if (['user', 'done', 'reset'].includes(e.event ?? '')) clearStop();
    setChat(c => onEvent(c, e));
    const m = moodFor({ ...e, text: e.text?.toLowerCase() }, 'neutral');
    if (m) setMood(m);
    if (e.event === 'voice' && e.pcm && e.rate) {   // her reply, spoken: the mouth moves while it plays, then she rests
      speaker.play(e.pcm, e.rate);
      if (/\[(laugh|giggle)/i.test(e.text ?? '')) setMood('laughing');   // Kokoro plays a recorded laugh for these
      void speaker.idle().then(() => setMood('neutral'));
    }
    if (e.event && !['history', 'thinking', 'delta', 'assistant', 'user', 'reset', 'voice'].includes(e.event))
      setSeen(s => (s[0]?.kind === e.event && s[0]?.text === (e.text ?? '') ? s   // one line per stretch of thinking, not per token
        : [{ at: new Date().toLocaleTimeString(), kind: e.event!, text: e.text ?? '' }, ...s].slice(0, 80)));
  }), []);
  const note = (text: string) => setChat(c => onEvent(onEvent(c, { event: 'status', text: `error: ${text}` }), { event: 'done' }));
  const send = (text: string, pics?: string[]) => {
    clearStop();
    const all = pics?.length ? pics : pendingPics;
    if (!chat.busy) setChat(c => sent(c, text, all.length ? all : undefined));

    return (all.length ? sayWithImages(text, all) : say(text)).then(result => {
      if (all.length) setPendingPics(current => current.filter(pic => !all.includes(pic)));
      return result;
    }).catch(e => {
      if (chat.busy) setStopNotice(e.message); else note(e.message);
      throw e;
    });
  };
  const heard = (pcm: string) => {
    setChat(c => ({ ...c, busy: true, status: 'Hearing you' }));
    hear(pcm).then(t => { if (!t) note('nothing was heard'); }, e => note(e.message));
  };
  return {
    chat, seen, mic, mood, send, pendingPics, dropPic: (i: number) => setPendingPics(p => p.filter((_, k) => k !== i)),
    stopNotice,
    stop: async () => {
      speaker.stop();
      const version = ++stopVersion.current;
      setStopNotice('Requesting stop…');
      try {
        const result = await interrupt();
        if (version === stopVersion.current)
          {
            setStopNotice(result.cancelled ? 'Stopping at the next safe point…' : 'No active run at the Gateway');
            if (!result.cancelled) setChat(c => onEvent(c, {event: 'done'}));
          }
      } catch (error) {
        if (version === stopVersion.current) setStopNotice(`Could not stop: ${(error as Error).message}`);
      }
    },
    fresh: () => newChat().catch(e => note(e.message)),
    file: async (f: File) => {
      const got = await attach(f).catch(() => []);
      const clip = got.find(a => a.kind === 'sound');
      if (clip) { heard(clip.data); return; }
      const pics = got.filter(a => a.kind === 'picture').map(a => a.data);
      if (pics.length) {
        // pictures join the composer as pending attachments (thumbnails), sent with the next message
        setPendingPics(p => [...p, ...pics].slice(0, 6));
        return;
      }
      note(`${f.name}: the Gateway takes text, text files, pictures, video keyframes and sound clips`);
    },
    toggleMic: async () => {
      if (!stopMic.current && speaker.playing()) return note('she is speaking: the mic opens when she is done (half duplex)');
      if (stopMic.current) { const done = stopMic.current; stopMic.current = null; setMic(false); return heard(await done()); }
      try { stopMic.current = await recordClip(); setMic(true); } catch (err) { note(`no microphone (${(err as Error).message})`); }
    },
  };
}

function applyAppearance() {
  const get = (key: string) => localStorage.getItem('jaeger.webui.' + key) || '';
  const root = document.documentElement;
  const mode = get('mode') || 'System';
  root.dataset.light = String(mode === 'Light' || (mode === 'System' && matchMedia('(prefers-color-scheme: light)').matches));
  const accents: Record<string,string> = {White: '#dedee4', Blue: '#3589ff', Green: '#25855e'};
  root.style.setProperty('--aether-color-accent', accents[get('accent')] || '');
  root.style.setProperty('--aether-color-bg-app', get('background'));
  root.style.setProperty('--aether-color-text', get('foreground'));
  root.style.setProperty('--aether-font-family', ({Serif:'ui-serif, serif',Monospace:'ui-monospace, monospace'} as Record<string,string>)[get('font')] || '');
}

function App() {
  useEffect(() => {
    const scheme = matchMedia('(prefers-color-scheme: light)');
    applyAppearance();
    scheme.addEventListener('change', applyAppearance);
    window.addEventListener('storage', applyAppearance);
    return () => { scheme.removeEventListener('change', applyAppearance); window.removeEventListener('storage', applyAppearance); };
  }, []);
  const [cfg, setCfg] = useState<Config | null>(null);
  const [h, setH] = useState<Health | null>(null);
  const [page, setPage] = useState('chat');
  const [avatarPosition, setAvatarPosition] = useState(() => {
    const saved = localStorage.getItem('nexus.avatar.position');
    return saved === 'above' || saved === 'beside' || saved === 'hidden' ? saved
      : matchMedia('(max-width: 960px)').matches ? 'hidden' : 'beside';
  });
  const [deviceSettings, setDeviceSettings] = useState(false);
  const [browserOpen, setBrowserOpen] = useState(false);
  const [browserTarget, setBrowserTarget] = useState<BrowserTarget | null>(null);
  const [reference, setReference] = useState<BrowserTarget | null>(null);
  const request = useRef(0);
  const openBeside = (url: string) => { setBrowserTarget({url, request:++request.current}); setBrowserOpen(true); };
  const [worn, setWorn] = useState('');
  const a = useAgent();
  const run = useRunState(h?.session);
  useEffect(() => { loadConfig().then(c => { setCfg(c); setWorn(c.worn); document.title = PILL ? 'Ask Jaeger' : c.title; }); }, []);
  useEffect(() => {
    const tick = () => { health().then(setH); if (!PILL) pending().then(p => { if (p.destination) setPage(p.destination.target === 'notifications' ? 'tasks' : 'chat'); }); };
    tick(); const t = setInterval(tick, 3000); return () => clearInterval(t);
  }, []);
  if (!cfg) return <div className="loading">Loading…</div>;
  const face = cfg.faces.find(f => f.id === worn) ?? cfg.faces[0];
  const onWear = (id: string) => { wear(id).then(() => setWorn(id), () => undefined); };

  const chat = <Chat reference={reference} clearReference={setReference} name={face.name} chat={a.chat} suggestions={cfg.suggestions} mic={a.mic} compact={PILL}
    run={run} stopNotice={a.stopNotice} pendingPics={a.pendingPics} onDropPic={a.dropPic}
    onSend={a.send} onStop={a.stop} onNew={a.fresh} onMic={a.toggleMic} onFile={a.file} />;
  if (PILL) return <div className="pill-app"><div className="pill-orb"><span className={`dot ${a.chat.busy ? 'busy' : h?.ready ? 'ok' : ''}`} /></div>{chat}</div>;

  const agent = (
    <div className="agentic">
      <h3>Agent</h3>
      <dl>
        <dt>Brain</dt><dd>{h?.brain ?? '—'}</dd>
        <dt>Gateway</dt><dd>{cfg.gateway}</dd>
        <dt>Session</dt><dd>{h?.session ?? '—'}</dd>
        <dt>Hearing</dt><dd>{h?.hearing ?? '—'}</dd>
        <dt>Voice</dt><dd>{h?.voice ?? '—'}</dd>
        {h?.why ? <><dt>Why</dt><dd>{h.why}</dd></> : null}
      </dl>
      <h3>Activity</h3>
      <ol className="activity">{a.seen.length ? a.seen.map((s, i) => <li key={i}><time>{s.at}</time><b>{s.kind}</b> {s.text}</li>) : <li className="dim">Nothing yet.</li>}</ol>
    </div>
  );
  const stage = <section className="pane stage avatar"><Stage look={face} mood={a.mood} level={speaker.level} playing={speaker.current} />
    <FacePicker faces={cfg.faces} worn={face.id} onWear={onWear} />
    <div className="voice-line"><span className={`dot ${h?.voice && !h.voice.startsWith('no voice') ? 'ok' : ''}`} />{h?.voice ?? 'Voice: —'}</div></section>;
  const destination = destinations.find(item => item.id === page);
  const body = page === 'chat' ? <>{stage}<section className="pane">{chat}</section></>
    : destination?.path ? <section className="pane">
        <iframe key={destination.id} className="tab-page" title={destination.label} src={destination.path + '?nexus=1'} />
      </section>
    : <section className="pane page">{page === 'activity' ? agent : page === 'settings' ? <div className="nx-workspace-settings">
        <div className="nx-settings-tabs"><button aria-pressed={!deviceSettings} onClick={()=>setDeviceSettings(false)}>Workspace</button>
          <button aria-pressed={deviceSettings} onClick={()=>setDeviceSettings(true)}>This Mac</button></div>
        {deviceSettings ? <Settings /> : <iframe className="tab-page" title="Workspace settings" src="/settings?nexus=1" />}</div> : <Shell webui={location.origin} only={page} />}</section>;

  const up = h?.ready ? 'connected' as const : 'offline' as const;
  return (
    <AppShell id="jaeger-ai" brand={{ name: 'Jaeger', suffix: 'AI', mark: 'jaeger-mark.svg' }} sections={SECTIONS} current={page} onSelect={setPage}
      settings={{ id: 'settings', label: 'Settings', icon: 'settings' }}
      profile={{ name: face.name, detail: h?.brain ?? 'Connecting…', avatar: face.kind === 'vrm' && face.card ? face.card : 'jaeger-mark.svg', connection: up }}
      status={{ name: cfg.title, connection: up, message: h?.voice ?? '', company: cfg.company }}>
      <BesideChat.Provider value={openBeside}>
        <div className="nx-workspace" data-browser={browserOpen}>
          <div className="workspace-topbar">
            {page === 'chat' && <label className="avatar-position">Avatar
              <select aria-label="Avatar position" value={avatarPosition} onChange={event => {
                const position = event.target.value;
                setAvatarPosition(position);
                localStorage.setItem('nexus.avatar.position', position);
              }}>
                <option value="above">Above chat</option>
                <option value="beside">Beside chat</option>
                <option value="hidden">Hidden</option>
              </select>
            </label>}
            <button type="button" className="browser-toggle" aria-controls="nexus-browser-pane"
              aria-expanded={browserOpen} aria-label="Toggle browser pane" title={browserOpen ? 'Hide browser pane' : 'Show browser pane'}
              onClick={() => setBrowserOpen(open => !open)}>
              <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" strokeWidth="1.8" aria-hidden="true">
                <rect x="3" y="4" width="18" height="16" rx="3" /><path d="M15 4v16" />
              </svg>
            </button>
          </div>
          <div data-stage={avatarPosition} className={`panes ${page === 'chat' ? 'avatar-chat' : 'one'}`}>{body}</div>
          <BrowserPane open={browserOpen} target={browserTarget} close={()=>setBrowserOpen(false)} reference={url=>{
            setPage('chat'); setReference({url,request:++request.current});
          }} />
        </div>
      </BesideChat.Provider>
    </AppShell>
  );
}

createRoot(document.getElementById('root')!).render(<App />);
