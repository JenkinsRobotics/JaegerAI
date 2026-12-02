import {useEffect, useState} from 'react';
import {useRef} from 'react';
import {api} from '../api';
import {productPage} from './registry';

/** Existing JaegerAI feature modules share the Gateway; no second agent starts here.
 * The document boundary also isolates the React 19 feature packages from Agent's React 18 UI.
 */
export function ProductPage({page,theme='system'}:{page:string;theme?:string}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const feature = productPage(page);
  useEffect(() => {
    const receive = (event: MessageEvent) => {
      if (event.origin !== location.origin || event.source !== frame.current?.contentWindow || event.data?.type !== 'jaeger-ai-theme') return;
      const value = event.data.theme;
      if (!['system','dark','light'].includes(value)) return;
      void api('/api/settings/patch', {changes:{app:{theme:value}}}).catch(() => {});
    };
    window.addEventListener('message', receive);
    return () => window.removeEventListener('message', receive);
  }, []);
  const [ready,setReady] = useState(false);
  useEffect(()=>{setReady(false);},[page,theme]);
  if (!feature) return null;
  const src = (page === 'ai-live' ? feature.path : '/ai' + feature.path) + '?nexus=1&foundation=1&theme=' + encodeURIComponent(theme);
  return <section className="ai-feature" aria-label={feature.title}>
    {!ready && <p role="status" className="ai-loading">Opening {feature.title}…</p>}
    <iframe ref={frame} key={src} title={feature.title} src={src} onLoad={()=>setReady(true)}
      allow="microphone; camera; clipboard-write; fullscreen" />
  </section>;
}
