import {providerName} from '../gateway/modelCatalog.ts';
import type {ModelInfo} from '../gateway/index.ts';
export type Attachment={name:string;body:string};
export function safeLink(input:string){
  try{const u=new URL(input.trim());return /^https?:$/.test(u.protocol)&&!u.username&&!u.password?u.href:'';}catch{return '';}
}
export function withAttachments(text:string,items:Attachment[]){
  return [text.trim(),...items.map(a=>`Attachment: ${a.name}\n${a.body}`)].filter(Boolean).join('\n\n');
}
export function wakeCommand(text:string){return /^hey[, ]+jaeger\b[.,!?:\s-]*(.*)$/i.exec(text.trim())?.[1]??'';}
type ModelAction=(id:string)=>void;
export function modelSearchKey(key:string,shift:boolean,visible:ModelInfo[],highlighted:string,
  highlight:ModelAction,favorite:ModelAction,pick:ModelAction){
  if(!visible.length)return false;
  const index=Math.max(0,visible.findIndex(m=>m.id===highlighted));
  if(key==='ArrowDown')highlight(visible[Math.min(index+1,visible.length-1)].id);
  else if(key==='ArrowUp')highlight(visible[Math.max(index-1,0)].id);
  else if(key==='Enter')(shift?favorite:pick)(visible[index].id);
  else return false;
  return true;
}
export type Order='curated'|'alpha'|'recent'|'coding'|'everyday';
export function rankModels(models:ModelInfo[],query:string,provider:string,recent:string[],favorites:string[]|null,order:Order,routing:Record<string,unknown>|null){
  const first=order==='coding'?routing?.coding_model:order==='everyday'?routing?.primary:null;
  function rank(id:string){
    if(order==='recent')return recent.includes(id)?recent.indexOf(id):Infinity;
    return first===id?-1:0;
  }
  const score=(m:ModelInfo)=>order==='coding'||order==='everyday'?m.scores?.[order]??-Infinity:0;
  const filtered=models.filter(m=>(!provider||m.provider===provider)&&(!favorites||favorites.includes(m.id))&&
    `${m.label} ${m.id} ${m.provider??''} ${m.providerLabel??''} ${providerName(m)}`.toLowerCase().includes(query.trim().toLowerCase()));
  if(order==='curated')return filtered;
  return filtered.sort((a,b)=>score(b)-score(a)||rank(a.id)-rank(b.id)||a.label.localeCompare(b.label));
}