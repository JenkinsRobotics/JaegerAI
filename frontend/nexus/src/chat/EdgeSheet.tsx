import {useEffect,useRef,type ReactNode} from 'react';
import {createPortal} from 'react-dom';
import {X} from 'lucide-react';
export function EdgeSheet({left=false,label,close,children}:{left?:boolean;label?:string;close:()=>void;children:ReactNode}){
  const ref=useRef<HTMLDivElement>(null);
  const dismiss=useRef(close);dismiss.current=close;
  useEffect(()=>{
    const panel=ref.current!;
    const trigger=document.activeElement;
    panel.focus({preventScroll:true});
    function outside(e:PointerEvent){
      if(!(e.target instanceof Element)||panel.contains(e.target)||e.target.closest('.nx-open-rail,.nx-side-toggle,.nx-chat-more,.nx-panel-menu,.nx-row[aria-label="Chats"],.nx-mark'))return;
      dismiss.current();
    }
    function escape(e:KeyboardEvent){
      if(e.key==='Escape'&&panel.querySelector('.nx-agent-actions')){e.preventDefault();e.stopPropagation();panel.querySelector<HTMLButtonElement>('.nx-agent-actions button')?.click();return;}
      if(panel.querySelector('dialog[open]')||e.key!=='Escape'||e.defaultPrevented||panel.querySelector('[role=menu],.nx-chat-rename,.nx-rail-search')||document.querySelector('.nx-panel-menu'))return;
      e.preventDefault();e.stopPropagation();dismiss.current();
      if(trigger instanceof HTMLElement)trigger.focus({preventScroll:true});
    }
    document.addEventListener('pointerdown',outside,true);document.addEventListener('keydown',escape,true);
    return()=>{document.removeEventListener('pointerdown',outside,true);document.removeEventListener('keydown',escape,true);};
  },[]);
  return createPortal(<div ref={ref} className="nx-edge-sheet nx-chat" data-narrow-overlay={left?'sessions':'files'} role="dialog" aria-label={label ?? (left?'chat list':'Files')} tabIndex={-1}>
    <button className="nx-edge-close" aria-label={label ? 'Close ' + label : left?'Close chat list':'Close right sidebar'} onClick={close}><X size={15}/></button>{children}
  </div>,document.body);
}