import {useEffect} from 'react'
import type {Gateway} from '../gateway/types.ts'

function notify(title:string, sound:boolean, tag:string) {
  if(typeof Notification==='undefined'||Notification.permission!=='granted')return false
  try {
    new Notification(title,{silent:!sound,tag})
    return true
  } catch {return false}
}

export function testDesktopAlert(sound:boolean) {
  return notify('Jaeger test alert',sound,'jaeger-test')?'Test alert requested.':'This browser cannot display an alert. Check site permissions.'
}

export function useDesktopAlerts(gateway:Gateway) {
  useEffect(()=>{
    let generation=0
    let enabled=false,sound=false
    const seen=new Set<string>()
    const read=()=>{
      const id=++generation
      enabled=false
      gateway.settings?.read('notifications').then(data=>{
        if(id!==generation)return
        enabled=data.desktop===true
        sound=data.sound===true
      }).catch(()=>{/* Keep delivery off when preferences cannot be confirmed. */})
    }
    read()
    window.addEventListener('nexus-settings-updated',read)
    const off=gateway.onEvent(event=>{
      if(event.type==='settings.updated'){read();return}
      if(!enabled||!document.hidden||!(event.type==='message.complete'||event.type==='request.open'))return
      const tag=event.type+'-'+event.requestId
      if(!event.requestId||seen.has(tag))return
      seen.add(tag)
      if(seen.size>128)seen.delete(seen.values().next().value!)
      notify(event.type==='message.complete'?'Jaeger finished a reply':'Jaeger needs your input',sound,tag)
    })
    return ()=>{generation++;off();window.removeEventListener('nexus-settings-updated',read)}
  },[gateway])
}
