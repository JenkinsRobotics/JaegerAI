import {useEffect} from 'react';
import {subscribeStudioEvents} from '../sharedEvents';
export type AppPreferences={theme:'dark'|'light'|'system';text_size:'small'|'normal'|'large';reduce_motion:boolean;send_with_enter:boolean;show_chat_activity?:boolean;notify_tasks:boolean};
export function usePreferences(p?:AppPreferences){
 useEffect(()=>{if(!p)return;const q=matchMedia('(prefers-color-scheme: light)');const apply=()=>{document.documentElement.dataset.theme=p.theme==='system'?(q.matches?'light':'dark'):p.theme;document.documentElement.dataset.textSize=p.text_size;document.documentElement.dataset.reduceMotion=String(p.reduce_motion);};apply();q.addEventListener('change',apply);return()=>q.removeEventListener('change',apply);},[p]);
 useEffect(()=>{if(!p?.notify_tasks||!('Notification'in window))return;return subscribeStudioEvents(e=>{const row=JSON.parse(e.data);if(row.event!=='done'||!row.data?.request_id||!document.hidden||Notification.permission!=='granted')return;const key='agent-notified-'+row.data.request_id;try{if(localStorage.getItem(key))return;localStorage.setItem(key,'1');}catch{return;}new Notification('Jaeger AI',{body:'A task has finished. Open Agent space to review its result.',tag:row.data.request_id});});},[p?.notify_tasks]);
}
