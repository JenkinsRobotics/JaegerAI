import {useState,useEffect} from 'react';
import {PHONE_CHOICES,phoneTabs,type DestinationDef} from './destinations.ts';
const key = 'nexus.phone.tabs.v1';
export function usePhoneTabs(){
  const [tabs,setTabs] = useState(()=>{
    try { return phoneTabs(JSON.parse(localStorage.getItem(key) ?? 'null')); }
    catch { return phoneTabs(null); }
  });
  useEffect(()=>{
    const sync = (event: Event) => setTabs(phoneTabs((event as CustomEvent).detail));
    window.addEventListener('jaeger:phone-tabs',sync);
    return () => window.removeEventListener('jaeger:phone-tabs',sync);
  },[]);
  return [tabs,(ids:string[])=>{
    const next=phoneTabs(ids);
    window.dispatchEvent(new CustomEvent('jaeger:phone-tabs',{detail:next.map(d=>d.id)}));
    try { localStorage.setItem(key,JSON.stringify(next.map(d=>d.id))); return true; }
    catch { return false; }
  }] as const;
}
export function PhoneEditor({tabs,change}:{tabs:DestinationDef[];change:(ids:string[])=>boolean}){
  const [saved,save]=useState(true);
  return <details style={{padding:'0.75rem',fontSize:'0.85rem'}}>
    <summary style={{cursor:'pointer'}}>Phone tabs</summary>
    {tabs.map((d,i)=><label key={i} style={{display:'flex',alignItems:'center',gap:'0.5rem',minHeight:44}}>
      {i+1}<select aria-label={`Phone tab ${i+1}`} value={d.id} style={{minWidth:0,width:'100%',minHeight:36}} onChange={e=>{
        const ids=tabs.map(t=>t.id), j=ids.indexOf(e.target.value);
        if(j>=0)ids[j]=d.id;
        ids[i]=e.target.value;
        save(change(ids));
      }}>{PHONE_CHOICES.filter(t=>d.id!=='more'||tabs.includes(t)).map(t=><option key={t.id} value={t.id}>{t.label}</option>)}</select>
    </label>)}
    <button type="button" onClick={()=>save(change([]))}>Reset tabs</button>
    {!saved && <p role="status">Changed for this visit only.</p>}
  </details>;
}
