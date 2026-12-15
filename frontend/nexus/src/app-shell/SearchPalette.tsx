import {useEffect,useRef,useState} from 'react';
import type {SessionSummary} from '../gateway/index.ts';
export function SearchPalette({load,views,select,close}:{load:()=>Promise<SessionSummary[]>;views:{id:string;label:string}[];select:(id:string,sid?:string)=>void;close:()=>void}){
  const dialog=useRef<HTMLDialogElement>(null);
  const [query,type]=useState(''),[index,focus]=useState(0);
  const [rows,setRows]=useState<SessionSummary[]>([]),[failed,fail]=useState(false);
  useEffect(()=>{
    const el=dialog.current!;let live=true;el.showModal();
    load().then(data=>{if(live)setRows(data);}).catch(()=>{if(live)fail(true);});
    return()=>{live=false;el.close();};
  },[]);
  const options=[...rows.map(s=>({id:'chat',sid:s.sessionId,label:s.title,kind:'Chats'})),...views.map(v=>({...v,sid:undefined,kind:'Views'})),{id:'layouts',label:'Layout editor',sid:undefined,kind:'Actions'},{id:'new',label:'New chat',sid:undefined,kind:'Actions'}]
    .filter(x=>x.label.toLowerCase().includes(query.trim().toLowerCase()));
  function run(i:number){const choice=options[i];if(choice){close();select(choice.id,choice.sid);}}
  return <dialog ref={dialog} className="nx-command" aria-label="Command palette" onCancel={close} onClick={e=>{if(e.target===dialog.current)close();}}>
    <input autoFocus type="search" aria-label="Search chats, views, and actions" placeholder="Search chats, views, and actions" value={query}
      onChange={e=>{type(e.target.value);focus(0);}} onKeyDown={e=>{
        if(e.key==='Enter'){e.preventDefault();run(index);}
        if(options.length&&['ArrowUp','ArrowDown'].includes(e.key)){
          e.preventDefault();const next=(index+(e.key==='ArrowDown'?1:-1)+options.length)%options.length;focus(next);
          dialog.current?.querySelectorAll('button')[next]?.scrollIntoView({block:'nearest'});
        }
      }}/>
    <div>{failed&&<p>Chat search unavailable.</p>}{!options.length&&<p>No matches</p>}
      {options.map((item,i)=><button key={item.sid||item.id} data-active={index===i} onClick={()=>run(i)}><span>{item.label}</span><small>{item.kind}</small></button>)}
    </div>
  </dialog>;
}
