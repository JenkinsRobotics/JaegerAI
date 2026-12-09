import {useEffect, useState, type RefObject} from 'react';
import {useRef} from 'react';
import {api} from '../api';
import {productPage, productURL} from './registry';
import {GatewayBrowserPane} from './GatewayBrowser';

/** Existing JaegerAI feature modules share the Gateway; no second agent starts here.
 * The document boundary also isolates the React 19 feature packages from Agent's React 18 UI.
 */
export function ProductPage({page,theme,onNavigate}:{page:string;theme?:string;onNavigate?:(page:string,draft?:string)=>void}) {
  const frame = useRef<HTMLIFrameElement>(null);
  const feature = productPage(page);
  const [browser, setBrowser] = useState<{page:string;url:string}>();
  useEffect(() => {
    const receive = (event: MessageEvent) => {
      if (event.origin !== location.origin || event.source !== frame.current?.contentWindow) return;
      if (page === 'ai-feed' && event.data?.type === 'jaeger.open_browser' && typeof event.data.url === 'string') {
        try {
          const url = new URL(event.data.url);
          if (['http:', 'https:'].includes(url.protocol) && url.origin !== location.origin) setBrowser({page,url:url.href});
        } catch { /* Ignore invalid destinations. */ }
        return;
      }
      if (event.data?.type === 'jaeger-ai-navigate') {
        const target = event.data.page;
        if (['chat','tasks','ai-chat','ai-assignments','ai-office','ai-logs'].includes(target)) {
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
  }, [onNavigate, page]);
  if (!feature) return null;
  if (!theme) {
    return <section className="ai-feature" aria-label={feature.title}>
      <p role="status" className="ai-loading">Opening {feature.title}…</p>
    </section>;
  }
  const src = productURL(page, theme);
  if (feature.path === '/settings') {
    return <FeatureFrame key={page} frame={frame} title={feature.title} src={src} liveTheme={theme} />;
  }
  return <FeatureFrame key={src} frame={frame} title={feature.title} src={src}
    browser={browser?.page === page ? browser : undefined} onBrowserClose={() => setBrowser(undefined)} />;
}

function FeatureFrame({frame,title,src,liveTheme,browser,onBrowserClose}:{frame:RefObject<HTMLIFrameElement>;title:string;src:string;liveTheme?:string;browser?:{url:string};onBrowserClose?:()=>void}) {
  const [ready,setReady] = useState(false);
  const [initialSrc] = useState(src);
  useEffect(() => {
    if (ready && liveTheme) {
      frame.current?.contentWindow?.postMessage({ type: 'jaeger-studio-theme', theme: liveTheme }, location.origin);
    }
  }, [frame, liveTheme, ready]);
  useEffect(() => {
    const el = frame.current;
    const release = () => {
      if (el && el.isConnected) {
        try { el.src = 'about:blank'; } catch { /* ignore */ }
      }
    };
    window.addEventListener('beforeunload', release);
    window.addEventListener('pagehide', release);
    return () => {
      window.removeEventListener('beforeunload', release);
      window.removeEventListener('pagehide', release);
    };
  }, [frame]);
  return <section className="ai-feature" aria-label={title}>
    {!ready && <p role="status" className="ai-loading">Opening {title}…</p>}
    <iframe ref={frame} title={title} src={initialSrc} onLoad={()=>setReady(true)}
      allow="microphone; camera; clipboard-write; fullscreen" />
    {browser && onBrowserClose && <GatewayBrowserPane target={browser} onClose={onBrowserClose} />}
  </section>;
}
