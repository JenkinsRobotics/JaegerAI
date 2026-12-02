import {useEffect, useState} from 'react';
import {api} from '../api';
import type {UpdateState} from './Updates';
/** Quiet, cached discovery. Installation always requires an explicit Updates action. */
export function UpdateNotice() {
  const [available,setAvailable] = useState(false);
  useEffect(()=>{
    let live=true;
    const check=()=>void api<UpdateState>('/api/updates').then(state=>{if(live)setAvailable(!!state.update_available || !!state.pending_version);},()=>{});
    check();const timer=setInterval(check,30000);
    window.addEventListener('jaeger-update-status',check);
    return ()=>{live=false;clearInterval(timer);window.removeEventListener('jaeger-update-status',check);};
  },[]);
  return available ? <a className="settings-update-notice" href="#updates">Update available</a> : null;
}
