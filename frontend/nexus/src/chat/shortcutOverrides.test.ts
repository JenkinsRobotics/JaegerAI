import test from 'node:test'
import assert from 'node:assert/strict'
import {matchShortcut,shortcutLabel} from './shortcuts.ts'
import {setBinding} from './shortcutOverrides.ts'
test('local key bindings are used in chat and help, with escape reserved',t=>{
 const data=new Map<string,string>()
 const previous=Object.getOwnPropertyDescriptor(globalThis,'localStorage')
 Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{
  getItem:(k:string)=>data.get(k),setItem:(k:string,v:string)=>data.set(k,v),removeItem:(k:string)=>data.delete(k)
 }})
 t.after(()=>{if(previous)Object.defineProperty(globalThis,'localStorage',previous);else Reflect.deleteProperty(globalThis,'localStorage')})
 const key={key:'u',altKey:true,ctrlKey:true,metaKey:false,shiftKey:false}
 setBinding('toggle-help','Ctrl+Alt+U')
 assert.equal(matchShortcut(key),'toggle-help')
 assert.equal(shortcutLabel('toggle-help','mac'),'Ctrl+Alt+U')
 assert.equal(matchShortcut({...key,altKey:false,key:'/'}),null)
 assert.throws(()=>setBinding('stop','Ctrl+Alt+D'))
 assert.throws(()=>setBinding('toggle-review','Ctrl+Alt+U'))
 assert.throws(()=>setBinding('toggle-review','Ctrl+K'))
 setBinding('toggle-help','')
 assert.equal(matchShortcut(key),null)
 setBinding()
 assert.equal(matchShortcut({...key,altKey:false,key:'/'}),'toggle-help')
})
