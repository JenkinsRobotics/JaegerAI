import {sidebarKey,resolveDestinationId,ADDON_DESTINATIONS} from '../registry/destinations.ts';
import {useEffect,useRef,useState} from 'react';
import type {Gateway} from '../gateway/index.ts';
const key='nexus.market.sidebar.v1';
function load():string[]{
  try {const ids=JSON.parse(localStorage.getItem(key)??'[]');return Array.isArray(ids)?ids.filter(id=>typeof id==='string'):[];}
  catch{return [];}
}
export function useMarketTabs(api:Gateway['sidebarTabs']){
  const [ids,show]=useState(load),[note,report]=useState(''),[busy,setBusy]=useState(false);
  const changed=useRef(false);
  function remember(next:string[]){
    show(next);
    try{localStorage.setItem(key,JSON.stringify(next));return true;}catch{return false;}
  }
  useEffect(()=>{
    let live=true;
    api?.list().then(list=>{if(live&&!changed.current)remember([...new Set(list.map(resolveDestinationId).filter(id=>ADDON_DESTINATIONS.some(d=>d.id===id)))]);}).catch(()=>{});
    return()=>{live=false;};
  },[api]);
  async function toggle(id:string){
    if(busy)return;
    changed.current=true;
    const added=!ids.includes(id);
    const stored=remember(added?[...ids,id]:ids.filter(x=>x!==id));
    setBusy(true);report('');
    try{if(!api)throw Error();await api.set(sidebarKey(id),added);}
    catch{report(stored?'Sidebar saved on this device. Jaeger sync unavailable.':'Sidebar changed for this visit only.');}
    finally{setBusy(false);}
  }
  return {ids,toggle,note,busy};
}
