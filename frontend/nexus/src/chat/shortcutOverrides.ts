import type {KeyLike,Shortcut} from './shortcuts.ts'

const key='nexus.chat.shortcuts.v1'
const editable=['new-chat','focus-composer','toggle-help','toggle-review','toggle-tasks'] as const
type Bindings=Partial<Record<Shortcut,string>>
const valid=(v:unknown):v is string=>typeof v==='string' && (v===''||/^(?:Ctrl|Meta)\+(?:Alt\+)?(?:Shift\+)?[A-Z0-9]$/.test(v))

export function bindings():Bindings {
  try {
    const data=JSON.parse(localStorage.getItem(key)||'{}')
    return Object.fromEntries(editable.filter(id=>valid(data?.[id])).map(id=>[id,data[id]]))
  } catch {return {}}
}

export function setBinding(id?:string,combo='') {
  if(!id){localStorage.removeItem(key);return}
  if(!editable.some(k=>k===id)||!valid(combo))throw Error('Use Ctrl or Command with a letter or number. Alt and Shift are optional.')
  const saved=bindings()
  const match=combo.replace(/^(Meta|Ctrl)\+/,'')
  if(combo&&(['B','J','K','L','Shift+R','Shift+T','W','Q','R','T','N','C','V','X','A','Z','F','S','P'].includes(match)||
    Object.entries(saved).some(([k,v])=>k!==id&&v===combo)))throw Error('This shortcut is reserved or already in use.')
  localStorage.setItem(key,JSON.stringify({...saved,[id]:combo}))
  if(bindings()[id as Shortcut]!==combo)throw Error('Shortcut was not saved.')
}

export function override(e:KeyLike, fallback:Shortcut|null):Shortcut|null {
  if(e.isComposing||fallback==='stop'||!(e.ctrlKey||e.metaKey))return fallback
  const saved=bindings()
  const combo=[e.ctrlKey&&'Ctrl',e.metaKey&&'Meta',e.altKey&&'Alt',e.shiftKey&&'Shift',e.key.toUpperCase()].filter(Boolean).join('+')
  return editable.find(k=>saved[k]===combo)??(fallback&&Object.hasOwn(saved,fallback)?null:fallback)
}
