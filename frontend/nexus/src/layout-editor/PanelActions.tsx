import { createContext, useContext, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { ListChecks, ChevronDown, FileDiff, Layers, Database, Ellipsis, Globe, PanelRight, SquareTerminal, PanelsTopLeft, Settings } from 'lucide-react';

import type { PanelId } from '../registry/panels.ts';

export const View = createContext<{splitOpen:boolean;setSplitOpen:(open:boolean)=>void;sideOpen:boolean;overviewOpen:boolean;terminalOpen:boolean;worldviewOpen?:boolean;rail:boolean;wide:boolean;toggleRail:()=>void;toggleOverview:()=>void;toggleWorldview?:()=>void;openPanel?:(panelId:PanelId,revealPath?:string)=>void;chatToggle:number;sidebar:()=>void; terminal:()=>void; layouts:()=>void; settings:()=>void; sessions:HTMLDivElement|null} | null>(null);
export function PanelActions({label='More options',sidebar,sideOpen,setup,context,review,tasks,pending,attention}:{
  context?:()=>void;review?:()=>void;tasks?:()=>void;pending?:boolean;attention?:boolean;setup?:()=>void;label?:string;sidebar?:()=>void;sideOpen?:boolean}) {
  const view = useContext(View);
  const [open,setOpen] = useState(false);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const id = useId();
  function close() { setOpen(false); trigger.current?.focus({preventScroll:true}); }
  function choose(run: () => void) { close(); run(); }
  useLayoutEffect(()=>{
    if (!open) return;
    const panel = menu.current!;
    const anchor = trigger.current!;
    function place() {
      const {right,top,bottom} = anchor.getBoundingClientRect();
      panel.style.left = `${Math.max(6,Math.min(innerWidth-6,right)-panel.offsetWidth)}px`;
      const y = bottom + 8 + panel.offsetHeight <= innerHeight ? bottom+8 : top-8-panel.offsetHeight;
      panel.style.top = `${Math.max(6,y)}px`;
    }
    place();
    panel.querySelector('button')?.focus({preventScroll:true});
    window.addEventListener('resize',place);
    window.addEventListener('scroll',place,true);
    return ()=>{ window.removeEventListener('resize',place); window.removeEventListener('scroll',place,true); };
  },[open]);
  useEffect(()=>{
    if(!open) return;
    const outside = (event: Event) => {
      const target = event.target as Node;
      if (!trigger.current?.contains(target) && !menu.current?.contains(target)) setOpen(false);
    };
    const key = (e: KeyboardEvent) => {
      if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close();return;}
      if(e.key==='Tab'){close();return;}
      if(!['ArrowDown','ArrowUp','Home','End'].includes(e.key))return;
      e.preventDefault();e.stopPropagation();
      const items = Array.from(menu.current!.querySelectorAll('button'));
      const i = items.indexOf(document.activeElement as HTMLButtonElement);
      const next = e.key==='Home' ? 0 : e.key==='End' ? items.length-1 : (i+(e.key==='ArrowDown'?1:-1)+items.length)%items.length;
      items[next]?.focus();
    };
    document.addEventListener('pointerdown',outside,true);
    document.addEventListener('focusin',outside,true);
    document.addEventListener('keydown',key,true);
    return ()=>{
      document.removeEventListener('pointerdown',outside,true);
      document.removeEventListener('focusin',outside,true);
      document.removeEventListener('keydown',key,true);
    };
  },[open]);
  if(!view) return null;
  return <div className="nx-chat-more">
    <button ref={trigger} type="button" className="nx-chat-icon-button" title={`${label} · Layout editor`} aria-label={label}
      aria-haspopup="menu" aria-expanded={open} aria-controls={open ? id : undefined} onClick={()=>setOpen(!open)}>
      {label === 'View' ? <ChevronDown size={14} aria-hidden="true"/> : <Ellipsis size={17} aria-hidden="true"/>}
      {(pending || attention) && <span className="nx-roster-trigger-badge" data-needs-you={attention || undefined}>{attention ? '!' : '1'}</span>}
    </button>
    {open && createPortal(<div ref={menu} id={id} className="nx-chat-more-menu nx-panel-menu" role="menu" aria-label={label}>
      <span>VIEW</span>
      <button role="menuitem" onClick={()=>choose(sidebar ?? view.toggleOverview)}><PanelRight/>Right sidebar{(sideOpen??(view.overviewOpen||view.sideOpen))&&<span style={{marginLeft:'auto'}}>✓</span>}</button>
      {view.openPanel && <button role="menuitem" onClick={()=>choose(() => view.openPanel?.('browser'))}><Globe/>Watch browser</button>}
      <button role="menuitem" onClick={()=>choose(view.terminal)}><SquareTerminal/>Terminal{view.terminalOpen&&<span style={{marginLeft:'auto'}}>✓</span>}</button>
      {view.toggleWorldview && <button role="menuitem" data-action="worldview" onClick={()=>choose(view.toggleWorldview!)}><Globe/>Worldview{view.worldviewOpen&&<span style={{marginLeft:'auto'}}>✓</span>}</button>}
      <hr/>
      <button role="menuitem" data-action="layouts" onClick={()=>choose(view.layouts)}><PanelsTopLeft/>Layout editor</button>
      <hr/>
      {context && <button role="menuitem" onClick={()=>choose(context)}><Database/>Active context</button>}
      {review && <button role="menuitem" onClick={()=>choose(review)}><FileDiff/>Review changes</button>}
      {tasks && <button role="menuitem" onClick={()=>choose(tasks)}><Layers/>Background tasks</button>}
      {setup && <button role="menuitem" onClick={()=>choose(setup)}><ListChecks/>Setup and suggestions</button>}
      <button role="menuitem" onClick={()=>choose(view.settings)}><Settings/>Open settings</button>
    </div>,document.body)}
  </div>;
}