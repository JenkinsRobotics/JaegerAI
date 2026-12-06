import { useCallback, useEffect, useRef, useState } from 'react';
import { Cloud, Cpu, Sparkles, Paperclip, FolderOpen, Image, Globe, Telescope, PencilLine, FileText, FileSpreadsheet, Presentation, Shapes, Clipboard } from 'lucide-react';
import { ICONS } from './app-shell/icons.js';
import { composerRequest } from './agent.ts';
import { composerCapabilities, type Capability } from './composerCapabilities';

type RoutingSummary = {
  reasoning_effort?: string;
  routing_mode?: string;
  primary?: string;
  fallback?: string;
  coding_model?: string;
  research_model?: string;
  vision?: string;
  jev_local_model?: string;
  jev_cloud_model?: string;
};

type Models = {
  active?: string;
  jev_active?: boolean;
  models?: { id: string; provider?: string; is_cloud?: boolean }[];
  routing?: RoutingSummary;
};

function isCloudModel(id?: string, list?: Models['models']): boolean {
  const raw = (id || '').trim();
  if (!raw) return false;
  const hit = list?.find(m => m.id === raw);
  if (hit && typeof hit.is_cloud === 'boolean') return hit.is_cloud;
  if (hit?.provider && /cloud|openai|anthropic|gemini|openrouter/i.test(hit.provider)) return true;
  return /(:cloud|-cloud)$/i.test(raw) || /^(openai|anthropic|gemini|openrouter)\//i.test(raw);
}

function modelLabel(id: string) {
  return id.replace(/(:cloud|-cloud)$/i, '').split('/').pop() || id;
}

const efforts = ['low', 'medium', 'high'];
type Policy = { id: string; label: string; description: string; disabled?: boolean };

const capabilityIcons = { image: Image, web: Globe, research: Telescope, documents: FileText,
  pdf: FileText, spreadsheets: FileSpreadsheet, presentations: Presentation, templates: Shapes };

export function ComposerControls({ attachPhoto, attach, clipboard, input, selectCapability, modelChanged }: {
  attachPhoto: () => void; attach: () => void; clipboard: () => void; modelChanged: (id: string) => void;
  input: (kind: 'library' | 'sketch') => void; selectCapability: (capability: Capability) => void;
}) {
  const [menu, setMenu] = useState(''), [models, setModels] = useState<Models>({});
  const [mode, setMode] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false);
  const [policies, setPolicies] = useState<Policy[]>([]);
  const [policyError, setPolicyError] = useState('');
  const [capabilities, setCapabilities] = useState(() => composerCapabilities([], []));
  const [capabilityNote, setCapabilityNote] = useState('');
  const policyVersion = useRef(0);
  const selected = policies.find(p => p.id === mode);
  const root = useRef<HTMLDivElement>(null);

  const fetchModels = useCallback(() => {
    let alive = true;
    composerRequest('models').then(data => {
      if (alive) {
        setModels(data);
        modelChanged(data.active || '');
      }
    }).catch(() => {});
    return () => { alive = false; };
  }, [modelChanged]);

  useEffect(() => {
    const cancel = fetchModels();
    const onFocus = () => { fetchModels(); };
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') fetchModels();
    }, 15_000);
    window.addEventListener('focus', onFocus);
    return () => {
      cancel();
      window.clearInterval(timer);
      window.removeEventListener('focus', onFocus);
    };
  }, [fetchModels, menu === 'effort' || menu === 'models']);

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
    if (menu !== 'add') return;
    const controller = new AbortController();
    const load = async (key: 'tools' | 'skills') => {
      const r = await fetch('/workspace-api/v1/' + key, { signal: controller.signal });
      if (!r.ok) throw new Error(key);
      const rows = (await r.json())[key];
      if (!Array.isArray(rows)) throw new Error(key);
      return rows;
    };
    setCapabilities(composerCapabilities([], []));
    setCapabilityNote('Checking registered workflows…');
    void Promise.allSettled([load('tools'), load('skills')]).then(([tools, skills]) => {
      if (controller.signal.aborted) return;
      setCapabilities(composerCapabilities(tools.status === 'fulfilled' ? tools.value : [], skills.status === 'fulfilled' ? skills.value : []));
      setCapabilityNote(tools.status === 'rejected' || skills.status === 'rejected' ? 'Some capabilities could not be checked.' : '');
    });
    return () => controller.abort();
  }, [menu]);

  useEffect(() => {
    if (!menu) return;
    const outside = (e: PointerEvent) => { if (!root.current?.contains(e.target as Node)) setMenu(''); };
    const escape = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        root.current?.querySelector<HTMLButtonElement>('button[aria-expanded="true"]')?.focus();
        setMenu('');
      }
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('keydown', escape);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('keydown', escape);
    };
  }, [menu]);

  function toggle(next: string) { setError(''); setMenu(menu === next ? '' : next); }

  async function save(action: string, value: string) {
    setBusy(true); setError('');
    try {
      const data = await composerRequest(action, { value });
      if (action === 'permission') {
        policyVersion.current++;
        if (data.ok !== true || data.autonomy_mode !== value) throw new Error(data.error || 'The Gateway did not save that policy.');
        setMode(data.autonomy_mode); setPolicies(data.modes); setPolicyError('');
      } else {
        setModels(prev => ({ ...prev, ...data }));
        modelChanged(data.active || models.active || '');
      }
      if (action !== 'effort') setMenu('');
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  const routing = models.routing;
  const activeId = models.active || routing?.primary || '';
  const isAuto = routing?.routing_mode === 'jev' || Boolean(models.jev_active);
  const cloud = isCloudModel(activeId, models.models);
  const runtimeBadge = isAuto ? 'Auto' : cloud ? 'Cloud' : 'Local';
  const taskOverrides = [
    routing?.coding_model ? `Code: ${modelLabel(routing.coding_model)}` : '',
    routing?.research_model ? `Research: ${modelLabel(routing.research_model)}` : '',
  ].filter(Boolean);
  const pillTitle = isAuto
    ? `Adaptive Auto-Routing · Local: ${routing?.jev_local_model || 'auto'} · Cloud: ${routing?.jev_cloud_model || 'auto'}`
    : `${cloud ? 'Cloud' : 'On-Device Local'}: ${activeId || 'Default'}${routing?.fallback ? ` · Backup: ${routing.fallback}` : ''}`;

  return <div className="compose-controls" ref={root}>
    <button type="button" className="compose-icon" aria-label="Add attachment or choose capability" aria-expanded={menu === 'add'} onClick={() => toggle('add')}>＋</button>
    <button
      className="compose-icon approval"
      data-mode={mode}
      title={selected?.label || 'Approval settings'}
      aria-label={selected ? 'Approval settings: ' + selected.label : 'Approval settings'}
      aria-expanded={menu === 'permissions'}
      onClick={() => toggle('permissions')}
    >
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" aria-hidden="true">
        <path d="M12 3 4 6v6c0 5 4 8 8 10 4-2 8-5 8-10V6z" />
        <path d="m8.5 12 2.5 2.5 4.5-5" />
      </svg>
      {selected && <span className="compose-approval-label" aria-hidden="true">{selected.label}</span>}
    </button>
    <button
      className="compose-model"
      title={pillTitle}
      aria-label={`Model: ${runtimeBadge} ${modelLabel(activeId || 'Choose model')}`}
      aria-expanded={menu === 'effort' || menu === 'models'}
      onClick={() => toggle(menu === 'models' ? 'models' : 'effort')}
    >
      <span className={`compose-runtime-badge is-${runtimeBadge.toLowerCase()}`} aria-hidden="true">
        {isAuto ? <Sparkles size={11} /> : cloud ? <Cloud size={11} /> : <Cpu size={11} />}
        {runtimeBadge}
      </span>
      <span className="compose-model-name">{modelLabel(activeId || 'Choose model')}</span>
      {routing?.reasoning_effort && <em>· {routing.reasoning_effort}</em>}
      <i aria-hidden="true" dangerouslySetInnerHTML={{ __html: ICONS['chevron-down'] }} />
    </button>
    {menu && <div className={'compose-pop menu-' + menu + ' ' + (menu === 'models' || menu === 'effort' ? 'right' : '')}>
      {menu === 'add' && <div role="group" aria-label="Attachments and capabilities" className="compose-capabilities">
        <button type="button" onClick={() => { attach(); setMenu(''); }}><Paperclip /><span>Add photos &amp; files</span><small>Upload from this computer</small></button>
        <button type="button" onClick={() => { setMenu(''); input('library'); }}><FolderOpen /><span>Add from library</span><small>Browse Jaeger files</small></button>
        {capabilities.map((cap, index) => {
          const Icon = capabilityIcons[cap.id as keyof typeof capabilityIcons];
          return <div className="compose-capability-slot" key={cap.id}>
            {index === 3 && <button type="button" onClick={() => { setMenu(''); input('sketch'); }}><PencilLine /><span>Sketch</span><small>Draw and attach an image</small></button>}
            <button type="button" disabled={!cap.instruction} onClick={() => { setMenu(''); selectCapability(cap); }}>
              <Icon /><span>{cap.label}</span><small>{cap.instruction ? cap.description : 'No registered workflow'}</small>
            </button>
          </div>;
        })}
        <button type="button" onClick={() => { attachPhoto(); setMenu(''); }}><Image /><span>Photo / Camera</span></button>
        <button type="button" onClick={() => { setMenu(''); clipboard(); }}><Clipboard /><span>Paste from clipboard</span></button>
        {capabilityNote && <small role="status">{capabilityNote}</small>}
      </div>}
      {menu === 'permissions' && <div role="group" aria-label="Approval policy">
        {policies.map(policy => <button
          key={policy.id}
          title={policy.description}
          aria-pressed={mode === policy.id}
          disabled={busy || policy.disabled}
          onClick={() => save('permission', policy.id)}
        >
          <span>{policy.label}</span>
          <span aria-hidden="true">{mode === policy.id ? '✓' : ''}</span>
        </button>)}
        {policyError && <small role="alert">{policyError}</small>}
      </div>}
      {menu === 'effort' && <>
        <div className="compose-route-summary">
          <strong>{isAuto ? 'Adaptive Auto-Routing' : cloud ? 'Running on Cloud' : 'Running Local on Mac'}</strong>
          <small>
            {isAuto
              ? `Local: ${modelLabel(routing?.jev_local_model || 'auto')} · Cloud: ${modelLabel(routing?.jev_cloud_model || 'auto')}`
              : routing?.fallback
                ? `Offline backup: ${modelLabel(routing.fallback)} (Local)`
                : 'No offline backup set'}
          </small>
          {taskOverrides.length > 0 && <small>{taskOverrides.join(' · ')}</small>}
        </div>
        <button className="model-drill" onClick={() => setMenu('models')} title={activeId}>
          <span>{modelLabel(activeId || 'Choose model')} ({cloud ? 'Cloud' : 'Local'})</span> ›
        </button>
        <label className="compose-effort-wrap">
          <span>Thinking effort: <strong>{routing?.reasoning_effort || 'medium'}</strong></span>
          <input
            type="range"
            aria-label="Thinking effort"
            aria-valuetext={routing?.reasoning_effort || 'medium'}
            min={0}
            max={2}
            step={1}
            disabled={busy}
            value={Math.max(0, efforts.indexOf(routing?.reasoning_effort || 'medium'))}
            onChange={e => save('effort', efforts[Number(e.target.value)])}
          />
        </label>
      </>}
      {menu === 'models' && <>
        <strong>Choose model</strong>
        {models.models?.length ? models.models.map(m => {
          const mCloud = isCloudModel(m.id, models.models);
          return <button
            key={m.id}
            disabled={busy}
            aria-pressed={m.id === activeId}
            onClick={() => save('model', m.id)}
          >
            <span title={m.id}>{modelLabel(m.id)}</span>
            <small className="compose-opt-tag">{mCloud ? 'Cloud' : 'Local'}{m.id === activeId ? ' ✓' : ''}</small>
          </button>;
        }) : <span>Models unavailable</span>}
      </>}
      {error && <span role="alert">{error}</span>}
    </div>}
  </div>;
}
