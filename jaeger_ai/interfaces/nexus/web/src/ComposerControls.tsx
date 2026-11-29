import { useEffect, useRef, useState } from 'react';
import { ICONS } from './app-shell/icons.js';
import { composerRequest } from './agent.ts';

type Models = { active?: string; models?: {id: string}[]; routing?: {reasoning_effort?: string} };
function modelLabel(id: string) {
  return id.replace(/:cloud$/, '').split('/').pop() || id;
}

const efforts = ['low', 'medium', 'high'];
type Policy = {id: string; label: string; description: string; disabled?: boolean};

export function ComposerControls({attach, clipboard, modelChanged}: {
  attach: () => void; clipboard: () => void; modelChanged: (id: string) => void;
}) {
  const [menu, setMenu] = useState(''), [models, setModels] = useState<Models>({});
  const [mode, setMode] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [policyError, setPolicyError] = useState('');
  const policyVersion = useRef(0);
  const selected = policies.find(p => p.id === mode);
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => {
    let alive = true;
    composerRequest('models').then(data => { if (alive) { setModels(data); modelChanged(data.active || ''); } }).catch(() => {});
    return () => { alive = false; };
  }, [modelChanged, menu === 'effort']);
  useEffect(() => {
    const version = ++policyVersion.current;
    composerRequest('permissions').then(data => {
      if (version !== policyVersion.current) return;
      setMode(data.autonomy_mode); setPolicies(data.modes); setPolicyError('');
    }).catch(() => {
      if (version === policyVersion.current) setPolicyError('Could not read the Gateway approval policy.');
    });
    return () => { policyVersion.current++; };
  }, [menu === 'permissions']);
  useEffect(() => {
    if (!menu) return;
    const outside = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setMenu(''); };
    const escape = (e: KeyboardEvent) => { if (e.key === 'Escape') {
      root.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]')?.focus(); setMenu('');
    } };
    document.addEventListener('pointerdown', outside); document.addEventListener('keydown', escape);
    return () => { document.removeEventListener('pointerdown', outside); document.removeEventListener('keydown', escape); };
  }, [menu]);
  function toggle(next: string) { setError(''); setMenu(menu === next ? '' : next); }
  async function save(action: string, value: string) {
    setBusy(true); setError('');
    try {
      const data = await composerRequest(action,{value});
      if (action === 'permission') {
        policyVersion.current++;
        if (data.ok !== true || data.autonomy_mode !== value) throw new Error(data.error || 'The Gateway did not save that policy.');
        setMode(data.autonomy_mode); setPolicies(data.modes); setPolicyError('');
      }
      else { setModels(prev => ({...prev,...data})); modelChanged(data.active || models.active || ''); }
      if (action !== 'effort') setMenu('');
    } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  }
  return <div className="compose-controls" ref={root}>
    <button className="compose-icon" aria-label="Add attachment" aria-expanded={menu === 'add'} onClick={() => toggle('add')}>＋</button>
    <button className="compose-icon approval" data-mode={mode} title={selected?.label || "Approval settings"} aria-label={selected ? "Approval settings: " + selected.label : "Approval settings"} aria-expanded={menu === 'permissions'} onClick={() => toggle('permissions')}>
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true"><path d="M12 3 4 6v6c0 5 4 8 8 10 4-2 8-5 8-10V6z"/><path d="m8.5 12 2.5 2.5 4.5-5"/></svg>
      {selected && <span className="compose-approval-label" aria-hidden="true">{selected.label}</span>}
    </button>
    <button className="compose-model" aria-label="Model and thinking effort" aria-expanded={menu === 'effort' || menu === 'models'} onClick={() => toggle(menu === 'models' ? 'models' : 'effort')}>
      <span title={models.active}>{modelLabel(models.active || 'Choose model')}</span>{models.routing?.reasoning_effort && <em> · {models.routing.reasoning_effort}</em>}
      <i aria-hidden="true" dangerouslySetInnerHTML={{__html:ICONS['chevron-down']}}/>
    </button>
    {menu && <div className={'compose-pop menu-' + menu + ' '+ (menu === 'models' || menu === 'effort' ? 'right' : '')}>
      {menu === 'add' && <><button onClick={() => {setMenu('');attach();}}>Attach file</button><button onClick={() => {setMenu('');clipboard();}}>Paste from clipboard</button></>}
      {menu === 'permissions' && <div role="group" aria-label="Approval policy">
        {policies.map(policy => <button key={policy.id} title={policy.description} aria-pressed={mode === policy.id}
          disabled={busy || policy.disabled} onClick={() => save('permission',policy.id)}>
          <span>{policy.label}</span><span aria-hidden="true">{mode === policy.id ? '✓' : ''}</span>
        </button>)}
        {policyError && <small role="alert">{policyError}</small>}
      </div>}
      {menu === 'effort' && <><strong>{models.routing?.reasoning_effort || 'medium'}</strong>
        <button className="model-drill" onClick={() => setMenu('models')} title={models.active}>{modelLabel(models.active || 'Choose model')} ›</button>
        <input type="range" aria-label="Thinking effort" aria-valuetext={models.routing?.reasoning_effort || 'medium'}
          min={0} max={2} step={1} disabled={busy}
          value={Math.max(0, efforts.indexOf(models.routing?.reasoning_effort || 'medium'))}
          onChange={e => save('effort', efforts[Number(e.target.value)])}/></>}
      {menu === 'models' && <><strong>Choose model</strong>{models.models?.length ? models.models.map(m => <button key={m.id} disabled={busy} aria-pressed={m.id === models.active} onClick={() => save('model',m.id)}><span title={m.id}>{modelLabel(m.id)}</span>{m.id === models.active && <span aria-hidden="true">✓</span>}</button>) : <span>Models unavailable</span>}</>}
      {error && <span role="alert">{error}</span>}
    </div>}
  </div>;
}
