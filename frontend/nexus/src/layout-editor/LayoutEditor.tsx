import { useEffect, useRef, useState, type PointerEvent } from 'react';
import { Plus, Save } from 'lucide-react';
import { PANE_NAMES, TEMPLATES, customByName, deleteCustom, diagramBoxes, movePane, removePane, saveAsTemplate, setMode, setTemplate,
  type Layout, type PaneId, type ZoneId, type Template } from './layout.ts';
import './layout.css';

type Props = { layout: Layout; onChange: (value: Layout) => void; onClose: () => void; onReset: () => void };
const zones = [['right','Right'],['bottom','Bottom left'],['bottom2','Bottom right']] as const;
const panes: PaneId[] = ['terminal','files','review','worldview','logs','browser','routines'];

// All miniatures include the navigation rail. Dotted slots indicate optional panes.
const previews: Record<string, number[][]> = {
  default: [[0,0,17,64],[19,0,58,64],[79,0,10,38],[91,0,9,38],[79,40,21,24]],
  basic: [[0,0,17,64],[19,0,57,46],[19,49,57,15,1],[79,0,9,64,1],[91,0,9,64,1]],
  focus: [[0,0,17,64],[19,0,81,46],[19,49,81,15,1]],
  'terminal-deck': [[0,0,17,46],[19,0,58,46],[79,0,21,46,1],[0,48,100,16]],
  quad: [[0,0,24,46],[26,0,74,46],[0,48,56,16],[58,48,42,16]],
};
function Diagram({template:t}: {template: Template}) {
  const boxes = previews[t.id] ?? diagramBoxes(t.zones);
  return <svg aria-hidden="true" viewBox="0 0 100 64" className="nxle-diagram">{boxes.map(([x,y,width,height,optional],i) =>
    <rect key={i} x={x} y={y} width={width} height={height} rx="2" fill={optional ? 'none' : 'currentColor'} stroke={optional ? '#777786' : 'none'} strokeDasharray="4 3" />)}</svg>;
}
export function LayoutEditor({ layout, onChange, onReset, onClose }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [editing,edit] = useState(false);
  const [naming,rename] = useState(false);
  const [name,setName] = useState('');
  const [over,hover] = useState<ZoneId | null>(null);
  useEffect(() => { const el = ref.current!; el.showModal(); return () => el.close(); }, []);
  function slot(e: PointerEvent) {
    const id = document.elementFromPoint(e.clientX,e.clientY)?.closest<HTMLElement>('[data-slot]')?.dataset.slot;
    return zones.find(([z])=>z===id)?.[0] ?? null;
  }
  function drag(pane: PaneId) {
    return {
      onPointerDown(e: PointerEvent<HTMLElement>) {
        if(e.button !== 0) return;
        e.currentTarget.setPointerCapture(e.pointerId);
      },
      onPointerMove(e: PointerEvent<HTMLElement>) {
        if(e.currentTarget.hasPointerCapture(e.pointerId)) hover(slot(e));
      },
      onPointerUp(e: PointerEvent<HTMLElement>) {
        if(!e.currentTarget.hasPointerCapture(e.pointerId)) return;
        const zone = slot(e);
        if (zone) onChange(movePane(layout,pane,zone));
        hover(null);
      },
      onLostPointerCapture: () => hover(null),
    };
  }
  function tile(t: Template) {
    const active = layout.template === t.id && zones.every(([z]) => layout.zones[z] === t.zones[z]);
    return <div key={t.id} className="nxle-template">
      <button type="button" className="nxle-pick" aria-pressed={active} title={t.name} onClick={() => onChange(setTemplate(layout,t.id))}>
        <Diagram template={t}/><span>{t.name}</span>
      </button>
      {!t.builtin && <button type="button" className="nxle-delete" aria-label={`Delete ${t.name}`} onClick={() => onChange(deleteCustom(layout,t.id))}>×</button>}
    </div>;
  }
  return <dialog className="nxle" aria-labelledby="nxle-title" ref={ref} onCancel={onClose} onClick={e => { const b=e.currentTarget.getBoundingClientRect(); if(e.target === ref.current && (e.clientX<b.left || e.clientX>b.right || e.clientY<b.top || e.clientY>b.bottom)) onClose(); }}>
    <header><h2 id="nxle-title">Layouts</h2><button onClick={() => {onReset(); edit(false); rename(false);}}>Reset</button><button className="nxle-done" onClick={onClose}>Done</button></header>
    <p>Pick a layout, or drag panes between zones.</p><kbd>⌘⇧\</kbd>
    <h3>Interface mode</h3>
    <div className="nxle-modes">
      <button aria-pressed={layout.mode==='simple'} onClick={() => {edit(false); rename(false); onChange(setMode(layout,'simple'));}}><b>Simple</b>For talking to your agent. Sidebar and chat; no terminal, file or diff panes.</button>
      <button aria-pressed={layout.mode==='advanced'} onClick={() => onChange(setMode(layout,'advanced'))}><b>Advanced</b>For developers. Terminal, files, diffs, statusbar and layouts, as you set them.</button>
    </div>
    <p className="nxle-note">Changes what is shown, not what the agent can do.</p>
    <h3>Templates</h3><div className="nxle-templates">{TEMPLATES.map(tile)}</div>
    <h3>Custom</h3>
    {!!layout.custom.length && <div className="nxle-templates">{layout.custom.map(tile)}</div>}
    <button className="nxle-new" aria-expanded={editing} onClick={() => { edit(!editing); rename(!editing); if(!editing) onChange(setMode(layout,'advanced')); }}><Plus size={14}/> New grid layout</button>
    {editing && <div className="nxle-editor">
      <p>Drag a pane or choose it from a list. Chat stays in the main area.</p>
      <div className="nxle-panes">{panes.map(p => <span key={p} data-pane={p} {...drag(p)}>{PANE_NAMES[p]}</span>)}</div>
      {zones.map(([z,label]) => <label key={z} data-slot={z} data-over={over===z}>
        {label}<select value={layout.zones[z] ?? ''} onChange={e=>onChange(e.target.value ? movePane(layout,e.target.value as PaneId,z) : removePane(layout,z))}>
          <option value="">Empty</option>{panes.map(p=><option key={p} value={p}>{PANE_NAMES[p]}</option>)}
        </select></label>)}
    </div>}
    {naming ? <form onSubmit={e=>{e.preventDefault();if(name.trim()){onChange(saveAsTemplate(layout,name));setName('');rename(false);edit(false);}}}>
      <input aria-label="Template name" autoFocus value={name} placeholder="Template name" maxLength={40} onChange={e=>setName(e.target.value)}/><button className="nxle-done" disabled={!name.trim()}>{customByName(layout, name) ? 'Replace' : 'Save'}</button>
    </form> : <button className="nxle-save" onClick={()=>{onChange(setMode(layout,'advanced'));rename(true);}}><Save size={12}/> Save current arrangement as a template</button>}
  </dialog>;
}