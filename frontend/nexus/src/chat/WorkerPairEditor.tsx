import {useState} from 'react';
import {providerName, selectable} from '../gateway/modelCatalog.ts';
import {effectiveEffort, effortLevels, fullEffortLabel} from './composer-model.ts';
import type {ComponentProps} from 'react';
import type {BarModels} from './BarModels.tsx';

const providers = new Set(['codex','grok','agy-gemini','agy-claude','google-ai-ultra']);

export function WorkerPairEditor({state, pick, refresh, close, back}: Pick<ComponentProps<typeof BarModels>,
    'state'|'pick'|'refresh'|'close'> & {back:()=>void}) {
  const models = state.models.filter(m => selectable(m) && providers.has(m.provider || '') && !m.id.includes('orchestrator'));
  const pair = state.routing?.worker_pair;
  const [lead, setLead] = useState(state.routing?.primary || '');
  const [worker, setWorker] = useState(pair?.model || '');
  const [level, setLevel] = useState(String(state.routing?.session_effort || state.routing?.reasoning_effort || 'medium'));
  const [speed, setSpeed] = useState(pair?.effort || 'medium');
  const [calls, setCalls] = useState(pair?.calls ?? 16);
  const [tokens, setTokens] = useState(pair?.tokens ?? 64000);
  const [busy, setBusy] = useState(false);
  const [error, report] = useState('');
  const planner = models.find(m => m.id === lead);
  const executor = models.find(m => m.id === worker);
  const chosen = (id:string, preference:string) => {
    const levels = effortLevels(models.find(m=>m.id===id));
    return levels.length ? effectiveEffort(levels, preference) : undefined;
  };
  function role(title:string, id:string, change:(s:string)=>void, preference:string, adjust:(s:string)=>void) {
    const levels = effortLevels(models.find(m=>m.id===id));
    return <div className="mp-pair-role">
      <label>{title}<select disabled={busy} value={id} onChange={e=>change(e.target.value)}>
        <option value="">Choose model</option>
        {[...new Set(models.map(providerName))].map(name=><optgroup label={name} key={name}>
          {models.filter(m=>providerName(m)===name).map(m=><option key={m.id} value={m.id}
            disabled={title==='Executor' && m.id===lead}>{m.label}</option>)}
        </optgroup>)}
      </select></label>
      {!!levels.length && <label>Effort<select aria-label={title+' effort'} disabled={busy} value={chosen(id,preference)}
        onChange={e=>adjust(e.target.value)}>{levels.map(v=><option key={v} value={v}>{fullEffortLabel(v)}</option>)}</select></label>}
    </div>;
  }
  const valid = planner && executor && lead!==worker && Number.isInteger(calls) && calls>=1 && calls<=40 &&
    Number.isInteger(tokens) && tokens>=1000 && tokens<=500000;
  async function save(remove=false) {
    if (busy || (!remove && !valid)) return;
    setBusy(true);
    try {
      const id = remove ? state.routing?.primary || '' : lead;
      const ok = await pick(id,chosen(id,remove ? String(state.routing?.session_effort || '') : level),
        remove || !executor ? null : {model:worker,provider:executor.provider || '',effort:chosen(worker,speed),calls,tokens});
      if (ok) close();
      else report('Could not confirm this pairing. Check the models and try again.');
    } finally { setBusy(false); }
  }
  return <div className="mp-pair">
    <div className="mp-pair-heading"><button type="button" disabled={busy} onClick={back}>‹ Models</button>
      <strong>Planner and executor</strong></div>
    {models.length<2 && <div role="status">
      {state.models.length ? 'Two available subscription models are needed.' : 'The model list is not ready.'}
      <button type="button" disabled={busy} onClick={()=>{setBusy(true);void refresh().catch(()=>report('Refresh failed.')).finally(()=>setBusy(false));}}>Refresh models</button>
    </div>}
    <small>The planner answers and reviews. Delegated steps use the executor. Named teammates keep their own model overrides.</small>
    {role('Planner',lead,setLead,level,setLevel)}
    {role('Executor',worker,setWorker,speed,setSpeed)}
    <div className="mp-pair-budget">
      <label>Calls per worker<input type="number" min={1} max={40} disabled={busy} value={calls||''} onChange={e=>setCalls(+e.target.value)}/></label>
      <label>Token threshold<input type="number" min={1000} max={500000} disabled={busy} value={tokens||''} onChange={e=>setTokens(+e.target.value)}/></label>
    </div>
    <small>Checks reported usage after each call. Both providers may receive chat context and use subscription allowance.</small>
    <div className="mp-pair-actions"><button type="button" disabled={busy || !valid} onClick={()=>void save()}>{busy?'Saving…':'Save for this chat'}</button>
    {pair && <button type="button" disabled={busy} onClick={()=>void save(true)}>Turn off pairing</button>}</div>
    {error && <small role="alert">{error}</small>}
  </div>;
}
