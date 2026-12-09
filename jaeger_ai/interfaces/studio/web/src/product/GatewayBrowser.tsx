import {useEffect,useState} from 'react';
import {subscribeStudioEvents} from '../sharedEvents';
export function GatewayBrowser({session}:{session:string}){
 const [target,setTarget]=useState<{url:string;title?:string}|null>(null);
 useEffect(()=>{
  return subscribeStudioEvents(event=>{
   try{const row=JSON.parse(event.data);if(row.event!=='browser'||row.session!==session)return;
    const url=new URL(row.data.url);if(!['http:','https:'].includes(url.protocol)||url.origin===location.origin)return;
    setTarget({url:url.href,title:row.data.title});
   }catch{/* Ignore unrelated stream frames. */}
  });
 },[session]);
 return target ? <GatewayBrowserPane target={target} onClose={()=>setTarget(null)} /> : null;
}

export function GatewayBrowserPane({target,onClose}:{target:{url:string;title?:string};onClose:()=>void}){
 const url=new URL(target.url);
 const video=url.hostname==='youtu.be'?url.pathname.slice(1):['www.youtube.com','youtube.com'].includes(url.hostname)?url.searchParams.get('v'):null;
 const src=video&&/^[\w-]{11}$/.test(video)?'https://www.youtube-nocookie.com/embed/'+video+'?autoplay=1&rel=0':target.url;
 return <aside className="gateway-browser" aria-label="Agent browser">
  <header><strong>{target.title||url.hostname}</strong><a href={target.url} target="_blank" rel="noreferrer">Open in browser ↗</a><button aria-label="Close agent browser" onClick={onClose}>×</button></header>
  <iframe title={target.title||'Agent browser'} src={src} sandbox="allow-scripts allow-same-origin allow-forms allow-popups allow-presentation" allow="autoplay; encrypted-media; picture-in-picture; fullscreen"/>
  <small>If this site prevents embedding, use Open in browser.</small>
 </aside>;
}
