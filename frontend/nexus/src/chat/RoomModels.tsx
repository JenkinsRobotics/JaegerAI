import { modelTitle } from '../gateway/modelCatalog.ts';
import { useEffect, useState } from 'react';
import type { ModelInfo } from '../gateway/types.ts';
import { CONVERSATION_MODE_OPTIONS } from './GroupRoomControls.tsx';

type Props = {
  agents: {id:string; name:string}[];
  load?: () => Promise<ModelInfo[]>;
  busy: boolean;
  submit: (ids:string[], title:string, locks?:Record<string,string>, mode?:string) => Promise<void>;
};

export function GroupCreator({agents, load, busy, submit}: Props) {
  const [selection, select] = useState<string[] | null>(null);
  const [mode, setMode] = useState<string>('natural');
  const [round, setRound] = useState(false);
  const [models, setModels] = useState<ModelInfo[] | null>(null);
  const [failed, setFailed] = useState(false);
  const [attempt, retry] = useState(0);
  const [choices, choose] = useState<Record<string,string>>({});
  // Preserve the user's exact selection order instead of forcing primary index 0!
  const members = selection === null
    ? (agents.length === 2 ? agents : [])
    : selection
        .map((id) => agents.find((a) => a.id === id))
        .filter((a): a is {id: string; name: string} => Boolean(a));
  const ids = members.map(a => a.id);
  const fallback = members.length === 2 ? members.map(a => a.name).join(' & ') : 'Group chat';

  useEffect(() => {
    if (!round || !load) return;
    let live = true;
    setFailed(false);
    setModels(null);
    load().then(all => {
      if (live) setModels(all.filter(m => m.roomCompany && m.available !== false));
    }).catch(() => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [round, load, attempt]);

  const available = new Set(models?.map(m => m.roomCompany)).size >= 2;
  const companies = new Set<string>();
  const locks: Record<string,string> = {};
  if (round && available) for (const id of ids) {
    const options = models?.filter(m => m.roomCompany && !companies.has(m.roomCompany));
    const model = options?.find(m => m.id === choices[id]) ?? options?.[0];
    if (model?.roomCompany) {
      locks[id] = model.id;
      companies.add(model.roomCompany);
    }
  }
  const issue = agents.length < 2 ? 'Two agents are needed. Check your Agents list.'
    : round && ids.length !== 2 ? 'Choose exactly two agents for Round Table.'
    : ids.length < 2 ? 'Choose at least two agents.'
    : !round ? '' : failed ? 'Couldn’t load models.' : !models ? 'Checking available models…'
    : companies.size < 2 ? 'Connect two different providers in Settings or turn off Round Table.' : '';

  return <form className="nx-group-form" onSubmit={e => {
    e.preventDefault();
    if (busy || issue) return;
    const name = String(new FormData(e.currentTarget).get('name') || '').trim();
    void submit(ids, name || fallback, round ? locks : undefined, mode);
  }}>
    <strong>New group chat</strong>
    <fieldset>
      <legend>Participants · {ids.length} selected</legend>
      {agents.map(a => <label key={a.id}>
        <input type="checkbox" checked={ids.includes(a.id)} onChange={e =>
          select(e.target.checked ? [...ids,a.id] : ids.filter(id => id !== a.id))} />{a.name}
      </label>)}
    </fieldset>
    <label className="nx-group-name">Group name (optional)
      <input name="name" placeholder={fallback} />
    </label>
    {!round && (
      <label className="nx-group-name">Conversation mode
        <select value={mode} onChange={e => setMode(e.target.value)}>
          {CONVERSATION_MODE_OPTIONS.map(opt => (
            <option key={opt.id} value={opt.id}>{opt.label}</option>
          ))}
        </select>
      </label>
    )}
    {load && <label><input type="checkbox" checked={round} onChange={e => setRound(e.target.checked)} />Round Table</label>}
    {round && <small>Each agent replies independently. Both providers receive this chat.</small>}
    {round && !issue && <details>
      <summary>Models · {[...companies].join(' + ')}</summary>
      {members.map(a => <label className="nx-group-name" key={a.id}>{a.name}
        <select value={locks[a.id]} onChange={e => {
          const value = e.target.value;
          const company = models?.find(m => m.id === value)?.roomCompany;
          const next = {...locks, [a.id]:value};
          const other = ids.find(id => id !== a.id);
          if (other && models?.find(m => m.id === locks[other])?.roomCompany === company)
            next[other] = locks[a.id];
          choose(next);
        }}>
          {models?.map(m => <option key={m.id} value={m.id}>{modelTitle(m)}</option>)}
        </select>
      </label>)}
    </details>}
    {issue && <small role="status">{issue}</small>}
    {round && failed && <button type="button" onClick={() => retry(attempt+1)}>Retry</button>}
    <button type="submit" disabled={busy || !!issue}>{busy ? 'Creating…' : 'Create group chat'}</button>
  </form>;
}
