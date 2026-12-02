import {useEffect, useState} from 'react';
import { api } from "./api";
export type IdentityChoice={id:string;name:string;provider:string;slots:string[];asset?:string};
export function IdentityPicker({slot,value,onChange}:{slot:'app'|'menu';value:string;onChange:(value:string)=>void}) {
  const [choices,setChoices]=useState<IdentityChoice[]>([]),[error,setError]=useState('');
  useEffect(()=>{let active=true;void api<IdentityChoice[]>('/api/identity').then(c=>{if(active)setChoices(c);}).catch(e=>{if(active)setError(String(e));});return()=>{active=false;};},[]);
  if(error)return <p role="alert">{error}</p>;
  const items=choices.filter(c=>c.slots.includes(slot));
  if(slot==='menu')return <select aria-label="Menu icon" value={value} onChange={e=>onChange(e.target.value)}>{items.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}</select>;
  return <div className="identity-choices">{items.map(c=><button key={c.id} aria-pressed={value===c.id} onClick={()=>onChange(c.id)}>{c.asset?<img src={`/identity/${c.asset}`} alt=""/>:<span className="identity-avatar-symbol" aria-hidden="true">◉</span>}<span>{c.name}</span></button>)}</div>;
}
