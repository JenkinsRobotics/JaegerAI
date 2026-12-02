import {useEffect, useState} from 'react';
import {useRef} from 'react';
import {api} from '../api';
import {productPage, productURL} from './registry';

/** Existing JaegerAI feature modules share the Gateway; no second agent starts here.
 * The document boundary also isolates the React 19 feature packages from Agent's React 18 UI.
 */
export function ProductPage({page,theme='system',onNavigate}:{page:string;theme?:string;onNavigate?:(page:string,draft?:string)=>void}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const feature = productPage(page);
  useEffect(() => {
    const receive = (event: MessageEvent) => {
      if (event.origin !== location.origin || event.source !== frame.current?.contentWindow) return;
      if (event.data?.type === 'jaeger-ai-navigate') {
        const target = event.data.page;
        if (['chat','ai-chat','ai-assignments','ai-office','ai-logs'].includes(target)) {
          onNavigate?.(target, typeof event.data.draft === 'string' ? event.data.draft.slice(0, 16000) : undefined);
        }
        return;
      }
      if (event.data?.type !== 'jaeger-ai-theme') return;
      const value = event.data.theme;
      if (!['system','dark','light'].includes(value)) return;
      void api('/api/settings/patch', {changes:{app:{theme:value}}}).catch(() => {});
    };
    window.addEventListener('message', receive);
    return () => window.removeEventListener('message', receive);
  }, [onNavigate]);
  const [ready,setReady] = useState(false);
  useEffect(()=>{setReady(false);},[page,theme]);
  if (!feature) return null;
  const src = productURL(page, theme);
  return <section className="ai-feature" aria-label={feature.title}>
    {!ready && <p role="status" className="ai-loading">Opening {feature.title}…</p>}
    <iframe ref={frame} key={src} title={feature.title} src={src} onLoad={()=>setReady(true)}
      allow="microphone; camera; clipboard-write; fullscreen" />
  </section>;
}
