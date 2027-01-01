export const widgets = {ares:'Ares', alpha:'Alpha', access:'Gateway access', model:'Primary model', machine:'Machine', runs:'Live work', modules:'Modules'};
export type Widget = keyof typeof widgets;
export const keys = Object.keys(widgets) as Widget[];
export type Layout = {order:Widget[]; hidden:Widget[]; wide:Widget[]; compact:Widget[]; pinned:Widget[]; height:number};
export const initial:Layout = {order:keys, hidden:['modules'], wide:[], compact:[], pinned:[], height:212};
export function restore(raw:string|null): Layout {
  try {
    const data = JSON.parse(raw || 'null');
    const valid = (list:unknown):Widget[] => Array.isArray(list) ? [...new Set<Widget>(list.filter(id=>keys.includes(id)))] : [];
    if (Array.isArray(data?.order)) return {
      order:valid([...data.order,...keys]),hidden:valid(data.hidden),wide:valid(data.wide),compact:valid(data.compact).filter(id=>!valid(data.wide).includes(id)),pinned:valid(data.pinned),
      height:data.compact===undefined && data.height===302 ? initial.height : Number.isFinite(data.height) ? Math.max(160, Math.min(720,data.height)) : initial.height,
    };
  } catch { /* use defaults */ }
  return initial;
}
export function toggle(list:Widget[], id:Widget) { return list.includes(id) ? list.filter(item=>item!==id) : [...list,id]; }
export function agentKey(agent:string) {
  const key = agent.trim().toLowerCase().replace(/^@/,'');
  return key==='jaeger' ? 'ares' : key;
}
export function reorder(list:Widget[],from:Widget,to:Widget,pinned:Widget[]=[]) {
  if (pinned.includes(from)!==pinned.includes(to)) return list;
  if (!list.includes(from)||!list.includes(to)) return list;
  const next=list.filter(item=>item!==from);
  next.splice(list.indexOf(to),0,from);
  return next;
}
