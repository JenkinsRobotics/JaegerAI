import { useEffect, useRef, useState } from 'react';
import { LogOut, PanelLeft, UserRound } from 'lucide-react';
import { EdgeSheet } from '../chat/EdgeSheet.tsx';
import { MarkdownImages } from '../chat/Markdown.tsx';
import { Transcript } from '../chat/Transcript.tsx';
import { Welcome } from '../chat/Welcome.tsx';
import { emptyState, type MessageRow } from '../chat/state.ts';
import { SessionExpired, type StandardSession, type Thread } from '../gateway/standard.ts';
import { Account, HistoryRail, TextComposer } from './Controls.tsx';

type Room = Awaited<ReturnType<StandardSession['state']>> & { id: string };
const narrow = window.matchMedia('(max-width: 760px)');

export function StandardChat({ session, exit }: { session: StandardSession; exit: (message?: string) => void }) {
  const [threads, setThreads] = useState<Thread[]>([]);
  const [room, setRoom] = useState<Room>();
  const [drafts, setDrafts] = useState(new Map<string, string>());
  const [account, setAccount] = useState(false);
  const [mobile, setMobile] = useState(narrow.matches);
  const [drawer, setDrawer] = useState(false);
  const [notice, setNotice] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const locked = useRef(false);
  const active = useRef(true);
  const id = room?.id ?? '';
  const text = drafts.get(id) ?? '';
  const setText = (value: string) => setDrafts(old => new Map(old).set(id, value));
  const title = threads.find(t => t.sessionId === id)?.title || 'New chat';

  // Serialize thread transitions, sends and account writes. Sign out always unmounts
  // the entire session, so an outstanding response cannot populate the next login.
  async function run(status: string, task: () => Promise<void>) {
    if (locked.current) return;
    locked.current = true;
    setBusy(true); setNotice(status); setError('');
    try { await task(); return true; }
    catch (e) {
      if (!active.current) return;
      if (e instanceof SessionExpired) exit(e.message);
      else setError(e instanceof Error ? e.message : 'Try again.');
    } finally {
      locked.current = false;
      setBusy(false); setNotice('');
    }
  }
  async function load(selected: string) {
    const state = await session.state(selected);
    setRoom({ ...state, id: selected });
    setDrawer(false);
  }
  async function refresh() {
    const list = await session.threads();
    setThreads(list);
    return list;
  }
  function start() {
    void run('Loading chats…', async () => {
      const first = (await refresh())[0];
      if (first) await load(first.sessionId);
      else await create();
    });
  }
  async function create() {
    const next = await session.create();
    await refresh();
    await load(next);
  }
  useEffect(() => {
    active.current = true;
    start();
    const resize = () => { setMobile(narrow.matches); setDrawer(false); };
    narrow.addEventListener('change', resize);
    return () => { active.current = false; narrow.removeEventListener('change', resize); };
  }, []);

  function send() {
    if (!room || !text.trim()) return;
    void run('Jaeger is thinking…', async () => {
      const history = await session.send(id, text);
      setRoom({ ...room, history });
      setText('');
      await refresh();
    });
  }
  const rows: MessageRow[] = (room?.history ?? []).map(({ role, content }, index) => ({
    kind: 'message', role, content, id: `${id}:${index}`, createdAt: 0,
  }));
  const rail = <HistoryRail threads={threads} id={id} busy={busy} open={selected =>
    void run('Loading chat…', () => selected ? load(selected) : create())} />;
  return (
    <div className="nx-chat standard-chat" data-simple="true">
      {!mobile ? rail : drawer && <EdgeSheet left close={() => setDrawer(false)}>{rail}</EdgeSheet>}
      <main className="nx-chat-main">
        <header className="nx-chat-bar">
          {mobile && <button className="nx-open-rail" aria-label="Open chat list" aria-expanded={drawer}
            onClick={() => setDrawer(!drawer)}><PanelLeft size={20} /></button>}
          <img src="jaeger-mark.svg" width="24" height="24" alt="Jaeger" />
          <h2 className="nx-chat-title">{title}</h2>
          <button aria-label="Account" title="Account" disabled={!room || busy}
            onClick={() => { setError(''); setAccount(true); }}><UserRound size={18} /><span>Account</span></button>
          <button aria-label="Sign out" title="Sign out" onClick={() => {
            void session.logout().then(() => exit(), () => exit('Sign in again.'));
          }}><LogOut size={18} /><span>Sign out</span></button>
        </header>
        {room && (rows.length ? (
          <MarkdownImages.Provider value={false}>
            <Transcript state={{ ...emptyState(), sessionId: id, rows }} onRetry={() => {}} />
          </MarkdownImages.Provider>
        ) : <Welcome name="Jaeger" />)}
        {!account && (error || notice) && <div className="standard-status" role={error ? 'alert' : 'status'}>
          {error || notice} {error && <button onClick={start}>Reload chats</button>}
        </div>}
        {room && <TextComposer busy={busy} text={text} setText={setText} send={send} />}
      </main>
      {room && account && <Account username={room.username} role={room.role} memory={room.memory} busy={busy}
        notice={error || notice} close={() => { setAccount(false); setNotice(''); setError(''); }}
        save={value => void run('Saving…', async () => {
          await session.memory(value);
          setRoom({ ...room, memory: value });
        }).then(saved => { if (saved) setNotice('Memory saved.'); })}
        change={value => void run('Changing password…', async () => {
          await session.password(value); exit('Password changed. Sign in again.');
        })} />}
    </div>
  );
}
