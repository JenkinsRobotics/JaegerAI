/** Human-directed, deterministic playback on the primary runtime's existing scene player. */
import { useEffect, useRef, useState } from 'react';
import { call, Refused, said } from '../../api';
import { Avatar, type AvatarSettings } from '../../../Avatar';
import '../pages.css';
import './perform.css';

type Beat = { say?: string; wait?: number; listen?: string; cues?: Record<string, unknown>[] };
type State = { ready: boolean; status: string; voice: boolean; scene?: { waiting: boolean; expect: string } };
type SceneFile = { path: string; kind: string };
type Rehearsal = { validation: AbortController; submission?: Promise<unknown> };

const SAMPLE = 'emotion joy\nsay Hello! Welcome to the show.\nwait 1\nlisten Your introduction\nsay Let’s begin.\n';
const CUE_TYPES = ['say', 'wait', 'hold', 'emotion', 'action', 'look', 'on', 'listen'];
const DRAFT = 'agent-stage-draft';
const sceneFiles = async () => (await call<SceneFile[]>('/texts')).filter(row => row.kind === 'scene');

function readDraft() {
  try { return sessionStorage.getItem(DRAFT) ?? SAMPLE; }
  catch { return SAMPLE; }
}

async function submitRehearsal(path: string, body: object) {
  const result = await call<{ ok?: boolean; error?: string }>(path, body);
  if (result.ok === false) throw new Refused(result.error || 'The rehearsal request failed.');
}

export function Perform({ go }: { go: (id: string) => void }) {
  const [scenes, setScenes] = useState<SceneFile[]>([]);
  const [script, setScript] = useState(readDraft);
  const [name, setName] = useState('');
  const [note, setNote] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [loadingScene, setLoadingScene] = useState(false);
  const [cueSheet, setCueSheet] = useState<{ script: string; beats: Beat[] }>();
  const [state, setState] = useState<State>();
  const [avatar, setAvatar] = useState<AvatarSettings>();
  const [command, setCommand] = useState('say');
  const [value, setValue] = useState('');
  const [cue, setCue] = useState('');
  const [stopping, setStopping] = useState(false);
  const [stopNotice, setStopNotice] = useState('');
  const [stopError, setStopError] = useState('');
  const actionPending = useRef(false);
  const stopPending = useRef(false);
  const rehearsal = useRef<Rehearsal | null>(null);

  useEffect(() => {
    let live = true;
    const report = (error: unknown) => { if (live) setError(said(error)); };
    void sceneFiles().then(rows => { if (live) setScenes(rows); }, report);
    void call<{ avatar: AvatarSettings }>('/api/settings').then(settings => {
      if (live) setAvatar(settings.avatar);
    }, report);
    const refresh = () => call<State>('/api/state').then(current => {
      if (live) setState(current);
    }, report);
    void refresh();
    const timer = setInterval(refresh, 1500);
    return () => {
      live = false;
      clearInterval(timer);
    };
  }, []);

  useEffect(() => {
    try { sessionStorage.setItem(DRAFT, script); }
    catch { /* Draft storage can be unavailable in a private window. */ }
  }, [script]);

  async function act(run: () => Promise<void>) {
    if (actionPending.current) return;
    actionPending.current = true;
    setBusy(true);
    setError('');
    setNote('');
    if (!stopPending.current) {
      setStopNotice('');
      setStopError('');
    }
    try { await run(); }
    catch (failure) { setError(said(failure)); }
    finally {
      actionPending.current = false;
      setBusy(false);
    }
  }

  async function validate(draft: string, signal?: AbortSignal) {
    const result = await call<{ beats: Beat[] }>('/api/scenes/check', { script: draft }, signal);
    if (!signal?.aborted) setCueSheet({ script: draft, beats: result.beats });
    return result.beats.length;
  }

  async function check() {
    const count = await validate(script);
    setNote(`${count} cues checked. Pack-specific actions are checked again before playback.`);
  }

  async function load(path: string) {
    if (!path || actionPending.current || !confirm('Replace the stage draft with this saved scene?')) return;
    await act(async () => {
      setLoadingScene(true);
      try {
        const file = await call<{ text: string }>('/texts/file?path=' + encodeURIComponent(path));
        setScript(file.text);
        setName((path.split('/').pop() || '').replace(/\.scene$/, ''));
        setCueSheet(undefined);
      } finally {
        setLoadingScene(false);
      }
    });
  }

  async function save() {
    const title = name.trim();
    if (!title || actionPending.current) return;
    const path = `scenes/${title}.scene`;
    const exists = scenes.some(scene => scene.path === path);
    if (exists && !confirm('Replace the saved scene ' + title + '?')) return;
    await act(async () => {
      await call('/texts/file', { path, text: script, create_only: !exists });
      setScenes(await sceneFiles());
      setNote('Scene saved.');
    });
  }

  async function runRehearsal(path: string, body: object, onAccepted: () => void, draft?: string) {
    if (stopPending.current) return;
    await act(async () => {
      const request: Rehearsal = { validation: new AbortController() };
      const { signal } = request.validation;
      rehearsal.current = request;
      try {
        if (draft !== undefined) await validate(draft, signal);
        if (signal.aborted) return;
        request.submission = submitRehearsal(path, body);
        await request.submission;
        if (!signal.aborted) onAccepted();
      } catch (failure) {
        if (!signal.aborted) throw failure;
      } finally {
        rehearsal.current = null;
      }
    });
  }

  async function stop() {
    if (stopPending.current) return;
    stopPending.current = true;
    setStopping(true);
    setStopNotice('');
    setStopError('');
    setNote('');
    setError('');
    const request = rehearsal.current;
    request?.validation.abort();
    const submission = request?.submission;
    const stopPlayback = () => submitRehearsal('/api/stop', {});
    try {
      const firstStop = stopPlayback().then(() => ({ ok: true as const }), failure => ({ ok: false as const, failure }));
      if (submission) {
        setStopNotice('Stop requested. Waiting for the pending rehearsal request to settle…');
        await submission.catch(() => undefined);
        await firstStop;
        // A scene request already sent may have been accepted after the first stop.
        await stopPlayback();
      } else {
        const result = await firstStop;
        if (!result.ok) throw result.failure;
      }
      setStopNotice('Playback stopped.');
    } catch (failure) {
      setStopNotice('');
      setStopError(said(failure));
    } finally {
      stopPending.current = false;
      setStopping(false);
    }
  }

  const waiting = Boolean(state?.scene?.waiting);
  return (
    <div className="tool-page stage-page">
      <header>
        <h2>Stage &amp; cues</h2>
        <p>Write the lines, plan expressions and timing, then rehearse. Scripted playback uses the voice and avatar directly, without model-generated dialogue.</p>
      </header>
      {(stopError || error) && <p role="alert" className="note">{stopError || error}</p>}
      {(stopNotice || note) && <p role="status" className="note ok">{stopNotice || note}</p>}
      <div className="stage-layout">
        <section className="stage-script">
          <div className="row">
            <label htmlFor="saved-scene">Saved scene</label>
            <select id="saved-scene" value="" disabled={busy} onChange={event => void load(event.target.value)}>
              <option value="">Choose a scene…</option>
              {scenes.map(scene => <option key={scene.path} value={scene.path}>{scene.path.split('/').pop()}</option>)}
            </select>
            <button onClick={() => go('scenes')}>Scene library</button>
          </div>
          <div className="panel">
            <label htmlFor="stage-script">Scene steps</label>
            <textarea id="stage-script" value={script} onChange={event => setScript(event.target.value)}
              spellCheck={false} maxLength={16000} disabled={loadingScene} />
            <form className="row" onSubmit={event => {
              event.preventDefault();
              if (loadingScene || (command !== 'listen' && !value.trim())) return;
              setScript(current => current.trimEnd() + '\n' + command + (value ? ' ' + value : '') + '\n');
              setValue('');
            }}>
              <select aria-label="Cue type" value={command} disabled={loadingScene} onChange={event => setCommand(event.target.value)}>
                {CUE_TYPES.map(type => <option key={type}>{type}</option>)}
              </select>
              <input aria-label="Cue value" value={value} disabled={loadingScene} onChange={event => setValue(event.target.value)}
                placeholder={command === 'listen' ? 'Expected human line (optional)' : 'Words, seconds or action name'} />
              <button disabled={loadingScene || (command !== 'listen' && !value.trim())}>Add cue</button>
            </form>
            <div className="row">
              <input aria-label="Scene name" placeholder="Scene name" maxLength={80} value={name}
                disabled={loadingScene} onChange={event => setName(event.target.value)} />
              <button disabled={busy || !name.trim()} onClick={() => void save()}>Save scene</button>
              <button disabled={busy} onClick={() => void act(check)}>Validate cues</button>
            </div>
          </div>
          {cueSheet && (
            <section className="panel">
              <h3>Cue sheet {cueSheet.script !== script ? '· needs revalidation' : ''}</h3>
              <ol className="cue-sheet">
                {cueSheet.beats.map((beat, index) => <li key={index}>
                  <b>{beat.listen !== undefined ? 'Human cue' : beat.say ? 'Dialogue' : 'Wait'}</b>
                  <span>{beat.listen === '' ? 'Any human cue' : beat.listen ?? beat.say ?? `${beat.wait} seconds`}</span>
                  {beat.cues?.map((item, i) => <small key={i}>{Object.entries(item).map(([key, val]) => `${key}: ${val}`).join(' · ')}</small>)}
                </li>)}
              </ol>
            </section>
          )}
          <details className="panel">
            <summary>Scene commands</summary>
            <p><b>say</b> speaks exact dialogue. <b>wait</b> pauses up to 30 seconds. <b>emotion</b>, <b>action</b> and <b>look</b> use the selected pack’s vocabulary. <b>hold</b> holds preceding moves during a pause. <b>on</b> places a move on a word in the preceding spoken line. <b>listen</b> waits for a spoken or typed human cue. The next line is still scripted.</p>
            <p>Motion sequences and bitmap assets have their own editors in Animatronics.</p>
          </details>
        </section>
        <aside className="stage-monitor">
          <div className="stage-avatar">{avatar && <Avatar settings={avatar} onSettings={setAvatar} />}</div>
          <div className="panel">
            <h3>Rehearsal</h3>
            <p role="status">{waiting ? 'Waiting for a human cue' : state?.status || 'Connecting…'}</p>
            {!state?.voice && <p>Enable voice and start the agent before playback. <a href="#voice">Voice settings</a></p>}
            <div className="row">
              <button className="primary" disabled={busy || stopping || !state?.ready || !state.voice || waiting}
                onClick={() => void runRehearsal('/perform', { script }, () => setNote('Performance queued.'), script)}>Play scene</button>
              <button disabled={stopping} onClick={() => void stop()}>Stop</button>
            </div>
            {waiting && (
              <form onSubmit={event => {
                event.preventDefault();
                if (!state?.ready) return;
                void runRehearsal('/api/scenes/cue', { text: cue || state.scene?.expect || 'Continue' }, () => setCue(''));
              }}>
                <p>{state?.scene?.expect || 'Give the next cue when ready.'}</p>
                <input aria-label="Human cue" value={cue} onChange={event => setCue(event.target.value)} />
                <button disabled={busy || stopping || !state?.ready}>Continue scene</button>
              </form>
            )}
          </div>
        </aside>
      </div>
    </div>
  );
}
