/** Product navigation: agent work, scripted performances, then embodiment. */
import type {ReactNode} from 'react';
import type {ShellSection} from './app-shell/AppShell';
import {SETTINGS_ITEMS,SETTINGS_ALIASES} from './settings/catalog';
const item=(id:string,label:string,icon:string,group?:string)=>({id,label,icon,group});
export function sections(history:(close:()=>void,floating:boolean)=>ReactNode):ShellSection[]{return [
  {id:'chat',title:'Chat',icon:'comment',controls:'conversation-history',items:[{...item('chat','Conversation','comment'),hidden:true}],panel:history},
  {id:'space',title:'Agent space',icon:'folder',items:[item('rooms','Group rooms','comment'),item('pages','Live pages','edit'),item('routines','Bot routines & ACP','history'),item('board','Work board','tasks'),item('efficiency','Agent OEE','gauge'),item('workspace','Workspace','folder'),item('tasks','Tasks','workflow'),item('goals','Goals','tasks'),item('subagents','Sub-agents','workflow'),item('cadence','Autonomy','gauge'),item('proposals','Proposals','sparkles')]},
  {id:'scheduled',title:'Scheduled',icon:'history',items:[item('scheduled','Scheduled tasks','history')]},
  {id:'customize',title:'Customize',icon:'plug',items:[item('integrations','Plugins & integrations','plug'),item('skills','Skills','sparkles'),item('tools','Tools','wrench')]},
  {id:'animatronics',title:'Animatronics',icon:'play',divider:true,items:[item('perform','Stage & cues','play'),item('scenes','Scenes & interactions','film'),item('sequences','Motion sequences','workflow'),item('bitmaps','Bitmap editor','edit'),{...item('editors','All editors','tools'),hidden:true}]},
  {id:'droid',title:'Droid',icon:'audio',divider:true,items:[item('droid','Droid & Live Voice','audio')]},
  {id:'robot',title:'Robot',icon:'hardware',items:[item('device','This robot','hardware'),item('outputs','Outputs','display'),item('system','System','gauge')]},
  {id:'avatar',title:'Avatar',icon:'character',items:[item('avatars','Avatar library','library'),item('character','Character','character'),item('demo','Pack demo','play'),item('assets','Assets','folder')]},
  {id:'settings',title:'Settings',icon:'settings',bottom:true,searchable:true,items:[item('settings-home','All settings','settings'),...SETTINGS_ITEMS.map(s=>({...s,searchText:s.hint})),...Object.keys(SETTINGS_ALIASES).filter(id=>!SETTINGS_ITEMS.some(s=>s.id===id)).map(id=>({...item(id,id,'settings'),hidden:true}))]},
];}
