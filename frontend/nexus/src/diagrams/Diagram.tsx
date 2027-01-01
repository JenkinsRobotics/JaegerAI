import { memo, useEffect, useRef, useState, type ReactNode } from 'react';
import { createPortal } from 'react-dom';
import { Code2, Download, Expand, Network, PanelRight, X, ZoomIn, ZoomOut } from 'lucide-react';
import { download, requestPreview, savePng, type Preview } from './preview.ts';
import './diagrams.css';

export function DiagramDialog({children, close}: {children:ReactNode; close:()=>void}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return createPortal(
    <dialog ref={ref} className="jg-diagram-dialog" aria-label="Diagram viewer"
      onCancel={event => {event.preventDefault(); close();}}>
      {children}
      <button type="button" className="jg-diagram-close" onClick={close} aria-label="Close diagram"><X size={18}/></button>
    </dialog>, document.body);
}

type Props = {
  source:string;
  name?:string;
  expanded?:boolean;
  onPopOut?:(lang:string, code:string)=>void;
};

export const Diagram = memo(function Diagram({source, name = 'diagram', expanded = false, onPopOut}:Props) {
  const ref = useRef<HTMLElement>(null);
  const [visible, setVisible] = useState(expanded);
  const [result, setResult] = useState<Preview>();
  const [large, setLarge] = useState(false);
  const [code, setCode] = useState(false);
  const [notice, setNotice] = useState('');
  const [zoom, setZoom] = useState(1);
  useEffect(() => {
    if (visible) return;
    if (!('IntersectionObserver' in window)) { setVisible(true); return; }
    const observer = new IntersectionObserver(entries => {
      if (entries.some(row => row.isIntersecting)) setVisible(true);
    }, {rootMargin:'300px'});
    observer.observe(ref.current!);
    return () => observer.disconnect();
  }, [visible]);
  useEffect(() => {
    if (!visible) return;
    const root = document.documentElement;
    let cancel: (()=>void) | undefined;
    const render = () => {
      cancel?.();
      const dark = root.dataset.theme !== 'light';
      cancel = requestPreview(source, dark, setResult);
    };
    const observer = new MutationObserver(render);
    observer.observe(root, {attributes:true, attributeFilter:['data-theme']});
    render();
    return () => {cancel?.(); observer.disconnect();};
  }, [source, visible]);

  const preview = result && 'src' in result ? result : null;
  const failure = result && 'error' in result ? result.error : '';
  const showSource = code || !!failure;
  const title = /^\s*sequenceDiagram/i.test(source) ? 'Sequence diagram'
    : /^\s*(graph|flowchart)/i.test(source) ? 'Flow diagram' : 'Diagram';
  async function copy() {
    try { await navigator.clipboard.writeText(source); setNotice('Source copied'); }
    catch { setNotice('Select the source to copy it manually.'); setCode(true); }
  }

  function body(full:boolean) {
    return <div className="jg-diagram" data-expanded={full}>
      <div className="jg-diagram-bar">
        <strong><Network size={16}/>{title}</strong>
        {full && preview && !code && <>
          <button type="button" aria-label="Zoom out" disabled={zoom <= 0.5} onClick={()=>setZoom(zoom - 0.25)}><ZoomOut size={16}/></button>
          <button type="button" aria-label="Reset zoom" title="Fit to view" onClick={()=>setZoom(1)}>{Math.round(zoom * 100)}%</button>
          <button type="button" aria-label="Zoom in" disabled={zoom >= 4} onClick={()=>setZoom(zoom + 0.25)}><ZoomIn size={16}/></button>
        </>}
        <button type="button" title="Show Mermaid source" aria-label="Show Mermaid source" aria-pressed={showSource}
          disabled={!!failure} onClick={()=>{setCode(!code);setNotice('');}}><Code2 size={17}/></button>
        {!full && <button type="button" title="Expand diagram" aria-label="Expand diagram" onClick={()=>setLarge(true)}><Expand size={16}/></button>}
      </div>
      {failure && <span className="jg-diagram-note" role="status">{failure}</span>}
      {showSource ? <pre tabIndex={0}><code>{source}</code></pre>
        : preview ? <div className="jg-diagram-stage" tabIndex={0} aria-label="Scrollable diagram">
          <img alt={title + '. Choose Show Mermaid source for the text version.'} src={preview.src}
            style={full ? {width:'min(' + preview.width * zoom + 'px, ' + zoom * 100 + '%)',
              maxHeight: zoom * 100 + '%', objectFit:'contain'} : {width:Math.max(preview.width,320)}}
            onError={()=>setResult({error:'Image could not load. Showing source.'})}/>
        </div> : <div className="jg-diagram-wait" role="status">Preparing diagram…</div>}
      <div className="jg-diagram-actions">
        {notice && <span role="status">{notice}</span>}
        <button type="button" onClick={copy}>Copy source</button>
        <button type="button" aria-label="Download Mermaid source" onClick={()=>download(new Blob([source], {type:'text/plain;charset=utf-8'}), name+'.mmd')}><Download size={14}/>MMD</button>
        {preview && <button type="button" aria-label="Download PNG" onClick={()=>savePng(preview.src,name).catch(()=>setNotice('PNG export failed.'))}><Download size={14}/>PNG</button>}
        {onPopOut && <button type="button" aria-label="Open source in right panel" title="Open source in right panel" onClick={()=>onPopOut('mermaid',source)}><PanelRight size={15}/></button>}
      </div>
    </div>;
  }

  return <figure className="jg-diagram-host" ref={ref}>
    {body(expanded)}
    {large && <DiagramDialog close={()=>{setLarge(false);setZoom(1);}}>{body(true)}</DiagramDialog>}
  </figure>;
});
