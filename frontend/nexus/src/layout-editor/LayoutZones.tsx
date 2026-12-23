import {Shell, WorkspaceTool} from './Tools.tsx';
import {useRef} from 'react';
import { PanelActions, View } from './PanelActions.tsx';
// Applies the layout on the chat page: the chat in the main zone, other panes in their zones.
import { useEffect, useState, type ReactNode } from 'react';
import type { Gateway } from '../gateway/index.ts';
import { PANE_NAMES, visibleZones, type Layout, type ZoneId } from './layout.ts';

export type LayoutZonesProps = {
  chatToggle:number;
  reveal?:{path:string};
  layout: Layout;
  chat: ReactNode;
  overview?: ReactNode;

  logs: ReactNode;
  routines: ReactNode;
  worldview?: ReactNode;
  /** Address shown in the Browser pane, if any. */
  browserUrl: string | null;
  onLayouts: () => void;
  gateway: Gateway; sid:string|null; settings:()=>void; change:(l:Layout)=>void;
  onRemove: (zone: ZoneId) => void;
};

const OVERVIEW_KEY = 'nexus.overview.open.v1';

export function LayoutZones({chatToggle,reveal,layout,chat,overview,logs,routines,worldview,browserUrl,onLayouts,onRemove,gateway,sid,settings,change}:LayoutZonesProps){
  const [sessions,setHost]=useState<HTMLDivElement|null>(null);
  const [tab,select]=useState<'chat'|'files'|'review'>('chat');
  const [overviewOpen,setOverviewOpen]=useState<boolean>(()=>{
    try { return window.localStorage.getItem(OVERVIEW_KEY)==='true'; } catch { return false; }
  });
  const toggleOverview=()=>{
    setOverviewOpen(prev=>{
      const next=!prev;
      try { window.localStorage.setItem(OVERVIEW_KEY, String(next)); } catch { /* ignore */ }
      return next;
    });
  };
  const grid=useRef<HTMLDivElement>(null);
  const [width,size]=useState(0);
  useEffect(()=>{const ro=new ResizeObserver(([e])=>size(e.contentRect.width));ro.observe(grid.current!);return ()=>ro.disconnect();},[]);
  useEffect(()=>select('chat'),[layout.template,layout.mode]);
  const shape=layout.mode==='simple'?'simple':layout.shape??layout.template;
  const zones=visibleZones(layout);
  const focus=shape==='focus', quad=shape==='quad', deck=shape==='terminal-deck';
  const pair=shape==='default'||shape==='basic';
  const tools=!!zones.right || (pair && !!zones.bottom2);
  const dockedOverview=Boolean(overview && overviewOpen && !tools && width>=760);
  const wide=width>=(tools?1000:dockedOverview?900:860);
  const [folded,fold]=useState(false);
  const rail=wide&&!folded;
  const toggleRail=()=>{if(quad&&tab==='files')select('chat');else fold(old=>!old);};
  const narrow=width<540;
  const api=gateway.workspace;
  function update(next:Layout['zones']){
    change({...layout,mode:'advanced',shape:shape==='simple'?'terminal-deck':shape,zones:next});
  }
  function terminal(){
    const location=Object.keys(zones).find(k=>zones[k as ZoneId]==='terminal') as ZoneId|undefined;
    if(location)onRemove(location);
    else if(!zones.bottom||!zones.bottom2||!zones.right)update({...zones,[!zones.bottom?'bottom':!zones.bottom2?'bottom2':'right']:'terminal'});
    else update({...zones,bottom:'terminal'});
  }
  function toggleWorldview(){
    const location=Object.keys(zones).find(k=>zones[k as ZoneId]==='worldview') as ZoneId|undefined;
    if(location){onRemove(location);return;}
    const next:Layout['zones']={...zones,right:'worldview'};
    if(pair && next.bottom2 && next.bottom2!=='worldview') {
      if(!next.bottom) next.bottom=next.bottom2;
      delete next.bottom2;
    }
    change({...layout,mode:'advanced',shape:'terminal-deck',zones:next});
  }
  function sidebar(){
    if(focus||quad){select(tab==='chat'?'files':'chat');return;}
    const next={...zones};
    if(tools){delete next.right;if(pair)delete next.bottom2;}
    else if(pair){next.right='review';next.bottom2='files';}
    else {if(next.bottom==='files')delete next.bottom;if(next.bottom2==='files')delete next.bottom2;next.right='files';}
    update(next);
  }
  // Split tracks mirror layout-presets.ts. A resting tool takes no space until opened.
  const hasBottom=!!zones.bottom || (!pair && !!zones.bottom2);
  const side=tools && !narrow;
  const rows=hasBottom?(shape==='default' && side?'1.6fr 1fr':'3fr 1fr'):'1fr';
  const railW=rail?(dockedOverview?'clamp(248px, 21%, 300px)':quad?'clamp(260px, 25%, 340px)':'clamp(280px, 24%, 340px)'):'0px';
  const hasWorldviewRight=zones.right==='worldview';
  const end=side?(pair?'minmax(108px,1fr) minmax(112px,1.2fr)':hasWorldviewRight?'0px clamp(360px, 38%, 540px)':'0px 26%'):dockedOverview?'0px clamp(316px, 31%, 430px)':'0px 0px';
  const columns=railW+' minmax(0,'+(side&&pair?'6fr':'1fr')+') '+end;
  const stacked=tools&&narrow;
  const area=(column:string,row:string)=>({gridColumn:column,gridRow:row,minHeight:0,minWidth:0,marginLeft:"0px",marginRight:"0px",height:'auto',alignSelf:'stretch'});
  function position(zone:ZoneId){
    if(zone==='right'||(pair&&zone==='bottom2')){
      const both=pair&&zones.right&&zones.bottom2;
      const col=both?(zone==='right'?'3/4':'4/5'):'3/5';
      if(stacked)return area(both?(zone==='right'?'1/3':'3/5'):'1/5','2');
      return area(col,shape==='basic'?'1/-1':'1');
    }
    if(shape==='default'&&side)return area('3/5','2');
    return area(shape==='basic'||focus?(side?'2/3':'2/5'):'1/5','-2/-1');
  }
  useEffect(()=>{if(reveal&&(focus||quad))select('files');},[reveal]);
  const tool=(review:boolean)=>api?<WorkspaceTool reveal={review?undefined:reveal} api={api} sid={sid} review={review}/>:null;
  const tabs=(review:boolean)=><div className="nx-tabs">{(['chat','files','review'] as const).map(t=>t==='review'&&!review?null:<button key={t} aria-pressed={tab===t} onClick={()=>select(t)}>{PANE_NAMES[t]}</button>)}</div>;
  const inMain=focus||(quad&&!rail);
  return (<View.Provider value={{rail:rail&&!(quad&&tab==='files'),wide,toggleRail,toggleOverview,toggleWorldview,worldviewOpen:Object.values(zones).includes('worldview'),overviewOpen:dockedOverview,chatToggle,sideOpen:focus||quad?tab!=='chat':(tools||dockedOverview),terminalOpen:Object.values(zones).includes('terminal'),sidebar,terminal,settings,layouts:onLayouts,sessions}}>
    <div ref={grid} className="nx-layout" data-mode={layout.mode} data-template={shape} data-rail={rail} data-overview={dockedOverview||undefined}
      style={{gap:0,gridTemplateColumns:stacked?'repeat(4,minmax(0,1fr))':columns,gridTemplateRows:stacked?'3fr 1fr'+(hasBottom?' 1fr':''):rows}}>
      <div className="nx-session-column" style={{...area('1/2',pair||focus?'1/-1':'1'),display:rail?'flex':'none'}}>
        {quad&&tabs(false)}
        <div ref={setHost} className="nx-chat nx-session-host" style={{display:quad&&tab==='files'?'none':'flex'}}/>
        {quad&&tab==='files'&&tool(false)}
      </div>
      <div className="nx-zone nx-zone-main" data-zone="main" style={area(stacked?'1/5':(side||dockedOverview)?'2/3':'2/5',(shape==='default'&&side)||dockedOverview?'1/-1':'1')}>
        {inMain&&<div className="nx-tool-tabs">{tabs(focus)}{tab!=='chat'&&<PanelActions/>}</div>}
        <div className="nx-live-chat" hidden={inMain&&tab!=='chat'}>{chat}</div>
        {inMain&&tab!=='chat'&&tool(tab==='review')}
      </div>
      {dockedOverview && (
        <div className="nx-zone nx-dock nx-dock-overview" data-zone="right" data-pane="overview" style={area('3/5', '1/-1')}>
          {overview}
        </div>
      )}
      {(['right','bottom','bottom2'] as const).map(zone=>{
        const pane=zones[zone];if(!pane)return null;
        const split=!pair&&zones.bottom&&zones.bottom2;
        const style=position(zone);
        if(split&&zone!=='right')Object.assign(style,zone==='bottom'?{marginRight:'41.667%'}:{marginLeft:'58.333%'});
        return <div className="nx-zone nx-dock" style={style} key={pane} data-zone={zone} data-pane={pane}>
          <div className="nx-zone-head">
            {deck&&zone==='right'&&(pane==='files'||pane==='review')?(['files','review'] as const).map(t=><button aria-pressed={pane===t} key={t} onClick={()=>update({...zones,right:t})}>{PANE_NAMES[t]}</button>):<span>{PANE_NAMES[pane]}</span>}
            <PanelActions label="More panel actions"/>
            <button type="button" aria-label={`Close ${PANE_NAMES[pane]} pane`} onClick={()=>onRemove(zone)}>×</button>
          </div>
          <div className="nx-zone-body">
            {pane==='terminal'&&api?<Shell api={api} key={sid} sid={sid}/>:pane==='files'||pane==='review'?tool(pane==='review'):
pane === 'worldview' ? (worldview ?? <p className="nx-zone-empty">Worldview extension unavailable.</p>) :
pane === 'logs' ? logs : pane === 'routines' ? routines : pane === 'browser' && browserUrl ? <iframe src={browserUrl} title="Browser" sandbox="allow-scripts allow-same-origin allow-forms" /> : <p className="nx-zone-empty">{pane === 'browser' ? 'No page opened. Open a link from a chat to show it here.' : ''}</p>}
          </div>
        </div>;
      })}
    </div></View.Provider>
  );
}
/** Render real session events, never message content, tool arguments, or a pretend terminal. */
export function EventLog({gateway}: {gateway: Gateway}) {
  const [entries, setEntries] = useState<string[]>([]);
  useEffect(()=>gateway.onEvent(event=>{
    if (event.type==='message.delta' || event.type==='history') return;
    const detail = 'state' in event ? event.state : 'tool' in event ? event.tool : '';
    const entry = `${new Date().toLocaleTimeString()}  ${event.type} ${detail}`;
    setEntries(old=>[entry,...old].slice(0,100));
  }),[gateway]);
  return <div className="nx-events">{entries.length ? entries.map((line,i)=><div key={i}>{line}</div>) : 'Waiting for chat activity…'}</div>;
}