import type {ChatMedia} from '../types';
export function GatewayMedia({items}:{items:ChatMedia[]}) {
  return <div className="gateway-media">{items.map((item,index)=>{
    const path=item.gateway_url || item.url.replace(/^\/agent\/media\//,'/v1/media/');
    if(!path.startsWith('/v1/media/') || path.includes('..')) return null;
    const src='/workspace-api'+path;
    return <figure key={src+index}>
      {item.kind==='image'?<img src={src} alt={item.caption || item.title || 'Generated image'} loading="lazy"/>:
       item.kind==='video'?<video src={src} controls preload="metadata" playsInline/>:
       item.kind==='audio'?<audio src={src} controls preload="metadata"/>:null}
      <figcaption><a href={src} target="_blank" rel="noreferrer">{item.title || 'Open media'}</a>{item.caption&&<p>{item.caption}</p>}</figcaption>
    </figure>;
  })}</div>;
}
