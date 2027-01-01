import { useEffect, useState } from 'react';
import { listTeammates, patchTeammate, type TeammateRecord } from '../gateway/agentsManageClient.ts';
import { modelTitle, providerName, selectable } from '../gateway/modelCatalog.ts';
import type { ModelInfo, RoutingInfo } from '../gateway/types.ts';
import { ModelSelect } from '../ui/ModelSelect.tsx';
import { effortLevels, fullEffortLabel } from '../chat/composer-model.ts';
import type { TabProps } from './shared.ts';

export default function Page({gateway, open}: TabProps) {
  const [models, setModels] = useState<ModelInfo[]>([]);
  const [agents, setAgents] = useState<TeammateRecord[]>([]);
  const [primary, setPrimary] = useState('Primary agent');
  const [route, setRoute] = useState<RoutingInfo>();
  const [id, select] = useState('');
  const [refresh, reload] = useState(0);
  const [busy, wait] = useState(true);
  const [errors, report] = useState('');
  useEffect(() => {
    let live = true;
    wait(true);
    report('');
    Promise.allSettled([gateway.listModels(refresh > 0), gateway.getRouting(), listTeammates(), gateway.getIdentity?.()])
      .then(([catalog, routing, team, identity]) => {
        if (!live) return;
        const rows = team.status === 'fulfilled' ? team.value.filter(t => !t.retired && t.backend === 'jaeger_loop') : [];
        setAgents(rows);
        select(prev => rows.some(t => t.teammate_id === prev) ? prev : '');
        setModels(catalog.status === 'fulfilled' ? catalog.value : []);
        setRoute(routing.status === 'fulfilled' ? routing.value : undefined);
        setPrimary(identity.status === 'fulfilled' && identity.value?.identity.ai_name || 'Primary agent');
        report([catalog.status === 'rejected' && 'Catalog unavailable.', routing.status === 'rejected' && 'Routing unavailable.',
          team.status === 'rejected' && 'Teammates unavailable.'].filter(Boolean).join(' '));
        wait(false);
      });
    return () => {live = false;};
  }, [gateway, refresh]);

  const agent = agents.find(t => t.teammate_id === id);
  const current = agent ? agent.model_override : route?.primary || '';
  const name = agent?.name || primary;
  async function apply(model: string) {
    if (agent) {
      const updated = await patchTeammate(id, {model});
      const fresh = (await listTeammates()).find(t => t.teammate_id === id);
      if (updated.teammate_id !== id || !fresh || fresh.model_override !== model) throw Error();
      setAgents(prev => prev.map(t => t.teammate_id === id ? fresh : t));
    } else {
      if (id || !model || !route) throw Error();
      await gateway.setRouting({primary:model, primary_pinned:true});
      const fresh = await gateway.getRouting();
      if (fresh.primary !== model || !fresh.primaryPinned) throw Error();
      setRoute(fresh);
    }
  }
  return <>
    <section><h2>Agent models</h2><div className="ns-card">
      <div className="ns-line"><div><strong>Agent</strong>
        <p>{agent ? 'Only this teammate’s default changes.' : 'The primary agent shares the gateway default with teammates who inherit it.'} Chat overrides take priority.</p></div>
        <select aria-label="Agent" disabled={busy} value={id} onChange={e => select(e.target.value)}>
          <option value="">{primary} · Gateway default</option>
          {agents.map(t => <option key={t.teammate_id} value={t.teammate_id}>{t.name}</option>)}
        </select>
        <button disabled={busy} onClick={() => reload(v => v+1)}>Refresh</button>
      </div>
      {errors && <p role="alert">{errors}</p>}
      {route && <Editor key={id+'-'+refresh} {...{gateway,models,current,route,name,busy,wait,apply}} teammate={!!agent}/>}
      {!route && busy && <p role="status">Loading models…</p>}
    </div></section>
    <section><h2>Connections and routing</h2><div className="ns-card">
      <div className="ns-line"><div><strong>Providers</strong><p>{models.filter(selectable).length} available chat models</p></div>
        <button disabled={busy} onClick={() => open('providers')}>Manage providers</button></div>
      <div className="ns-line"><div><strong>Fallback and task routing</strong><p>Shared gateway settings</p></div>
        <button disabled={busy} onClick={() => open('control-plane')}>Control plane</button></div>
    </div></section>
  </>;
}

function Editor({gateway, models, current, route, name, busy, wait, apply, teammate}: {
  gateway:TabProps['gateway']; models:ModelInfo[]; current:string; route:RoutingInfo; name:string;
  busy:boolean; wait:(v:boolean)=>void; apply:(id:string)=>Promise<void>; teammate:boolean;
}) {
  const [draft, change] = useState(current);
  const [provider, filter] = useState('');
  const [notice, show] = useState('');
  const options = models.filter(selectable);
  const providers = new Map(options.map(m => [m.provider, providerName(m)]));
  const visible = options.filter(m => !provider || provider === m.provider);
  const inherited = teammate && !draft;
  const choice = options.find(m => m.id === (inherited ? route.primary : draft));
  const saved = models.find(m => m.id === (current || route.primary));
  const title = choice ? modelTitle(choice) : '';
  const canSave = draft !== current && (inherited || !!choice);
  async function run(test: boolean) {
    if (busy || (test ? !choice : !canSave)) return;
    if (!test && !window.confirm(teammate ? 'Set '+name+' to '+(inherited?'inherit the gateway default':title)+'?' :
      'Pin '+title+' for '+name+' and all chats inheriting the gateway default?')) return;
    wait(true);
    show(test ? 'Waiting for '+title+'…' : 'Checking saved model…');
    try {
      if (test && choice) {
        const ok = await gateway.checkChatModel?.(choice.id);
        show(ok ? title+' replied.' : 'No verified reply from '+title+'. Check Providers.');
      } else {
        await apply(draft);
        show('Saved and confirmed for '+name+'.');
      }
    } catch { show(test ? 'Model test failed. Check Providers.' : 'Save unconfirmed. Refresh to check the current model.'); }
    finally { wait(false); }
  }
  return <>
    <div className="ns-line"><div><strong>Current model</strong><p>{!current && teammate && 'Inherited · '}{saved ? modelTitle(saved) : current || route.primary}</p></div></div>
    <div className="ns-line"><strong>Provider</strong>
      <select aria-label="Provider" value={provider} disabled={busy} onChange={e => {
        const next = e.target.value;
        filter(next); show('');
        if (next && choice?.provider !== next) change(options.find(m => m.provider === next)?.id || '');
      }}>
        <option value="">All providers</option>
        {[...providers].map(([id,label]) => <option key={id} value={id}>{label}</option>)}
      </select>
    </div>
    <div className="ns-line"><div><strong>Model</strong>
      {choice && <p>{providerName(choice)}{choice.capabilities?.context_tokens && ' · '+choice.capabilities.context_tokens.toLocaleString()+' tokens'}</p>}
      {!!effortLevels(choice).length && <p>Effort · {effortLevels(choice).map(fullEffortLabel).join(', ')}</p>}
    </div>
      <ModelSelect models={visible} label="Model" value={draft} change={v => {change(v);show('');if (!v) filter('');}}
        disabled={busy} inherit={teammate ? 'Use gateway default' : undefined}/>
      <button disabled={busy || !canSave} onClick={() => void run(false)}>Apply</button>
    </div>
    {gateway.checkChatModel && <div className="ns-line"><div><strong>Live check</strong>
      <p>Sends “Reply with OK” to the selected model. Uses provider quota and leaves defaults unchanged.</p></div>
      <button disabled={busy || !choice} onClick={() => void run(true)}>Test model</button></div>}
    {notice && <div className="ns-line" role="status">{notice}</div>}
  </>;
}
