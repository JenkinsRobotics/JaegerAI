import {useEffect,useRef,useState} from 'react';
import type {Gateway} from '../gateway/index.ts';
import type {ChatState} from './state.ts';
import {wakeCommand} from './bar.ts';
import {cleanSpeechText} from '../voiceConversation.ts';

type Mode='dictate'|'talk'|'wake';
export function useBarVoice(state:ChatState,api:Gateway['composer'],notice:(s:string)=>void,insert:(s:string)=>void,send:(s:string)=>Promise<boolean>|void){
  const [mode,setMode]=useState<Mode|null>(null),[phase,setPhase]=useState(''),[read,setRead]=useState(false);
  const [voices,setVoices]=useState<SpeechSynthesisVoice[]>([]),[voice,select]=useState('');
  const session=useRef(state.sessionId),active=useRef<AbortController|null>(null),rec=useRef<MediaRecorder|null>(null);
  const latest=useRef({state,send,insert});latest.current={state,send,insert};
  const speaking=useRef(false), generation=useRef(0);
  function cancel(){generation.current++;if(rec.current&&rec.current.state!=='inactive'){try{rec.current.stop();}catch{/* already stopped */}}rec.current=null;active.current?.abort();active.current=null;if(speaking.current)window.speechSynthesis?.cancel();speaking.current=false;}
  function stop(){cancel();setMode(null);setPhase('');}
  useEffect(()=>{
    const synth=window.speechSynthesis;
    const load=()=>setVoices((synth?.getVoices()??[]).filter(v=>v.localService));load();
    synth?.addEventListener('voiceschanged',load);
    const hide=()=>{if(document.hidden)stop();};
    document.addEventListener('visibilitychange',hide);window.addEventListener('pagehide',stop);
    return ()=>{cancel();document.removeEventListener('visibilitychange',hide);window.removeEventListener('pagehide',stop);synth?.removeEventListener('voiceschanged',load);};
  },[]);
  useEffect(()=>{if(session.current!==state.sessionId){if(session.current!==null||mode!=='talk'||phase!=='Waiting for Jaeger…')stop();session.current=state.sessionId;}},[state.sessionId]);
  async function start(kind:Mode){
    cancel();const ctl=new AbortController();active.current=ctl;
    const {signal}=ctl;setMode(kind);setPhase('Connecting…');
    try{
      if(!api||!navigator.mediaDevices||!window.MediaRecorder)throw new Error('Voice recording is unavailable here.');
      if(!await api.microphoneEnabled?.())throw new Error('Enable the microphone in JaegerAI setup before recording.');
      if(signal.aborted)return;
      const stream=await navigator.mediaDevices.getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}});
      const release=()=>stream.getTracks().forEach(t=>t.stop());
      if(signal.aborted){release();return;}
      signal.addEventListener('abort',release,{once:true});
      const recorder=new MediaRecorder(stream,{audioBitsPerSecond:64000});rec.current=recorder;
      const parts:Blob[]=[];
      const clip=await new Promise<Blob>((resolve,reject)=>{
        let settled=false;
        const finish=(fn:()=>void)=>{if(settled)return;settled=true;clearTimeout(timer);fn();};
        const onAbort=()=>{if(recorder.state!=='inactive'){try{recorder.stop();}catch{/* ignore */}}finish(()=>resolve(new Blob([],{type:recorder.mimeType})));};
        const timer=setTimeout(()=>{if(recorder.state==='recording')recorder.stop();},kind==='wake'?6000:19000);
        signal.addEventListener('abort',onAbort,{once:true});
        recorder.ondataavailable=e=>parts.push(e.data);
        recorder.onstop=()=>{signal.removeEventListener('abort',onAbort);finish(()=>resolve(new Blob(parts,{type:recorder.mimeType})));};
        recorder.onerror=()=>{signal.removeEventListener('abort',onAbort);finish(()=>reject(new Error('Recording failed.')));};
        recorder.start();setPhase(kind==='wake'?'Listening for “Hey Jaeger”':kind==='talk'?'Listening · sends after 19 seconds':'Listening…');
      });
      release();if(signal.aborted)return;
      setPhase('Transcribing…');
      const text=await api.transcribe(clip,signal).catch(e=>{if(kind==='wake'&&/silence|non-speech|background audio/i.test(e.message))return '';throw e;});
      if(signal.aborted)return;
      if(kind==='wake'){
        const command=wakeCommand(text);
        if(!command){void start('wake');return;}
        latest.current.insert(command);stop();return;
      }
      if(kind==='dictate'||latest.current.state.pending){latest.current.insert(text);stop();return;}
      setPhase('Waiting for Jaeger…');
      if(await latest.current.send(text)===false&&!signal.aborted){latest.current.insert(text);stop();}
    }catch(e){if(!signal.aborted){stop();notice(e instanceof Error?e.message:'Microphone unavailable');}}
  }
  const last=state.rows.at(-1);
  const previous=useRef(last?.id);
  useEffect(()=>{
    const old=previous.current;previous.current=last?.id;
    if(!last||last.id===old||last.kind!=='reply'||(!read&&mode!=='talk'))return;
    if(last.status!=='complete'||!last.answer){stop();return;}
    const output=voices.find(v=>v.voiceURI===voice)??voices.find(v=>v.lang.startsWith('en'))??voices[0];
    if(!output){notice('No local speech voice available.');stop();return;}
    const token=++generation.current;
    async function play(answer:string){
    if(token!==generation.current||document.hidden)return;
    const spoken=cleanSpeechText(answer);if(!spoken){if(mode==='talk'&&active.current&&!active.current.signal.aborted)void start('talk');return;}
    const speech=new SpeechSynthesisUtterance(spoken);speech.voice=output;
    const controller=active.current;const resume=mode==='talk';
    speaking.current=true;if(resume)setPhase('Speaking…');
    speech.onend=()=>{if(token!==generation.current)return;speaking.current=false;if(resume&&controller&&!controller.signal.aborted)void start('talk');};
    speech.onerror=()=>{if(token===generation.current&&speaking.current){stop();notice('Speech playback unavailable.');}};
    window.speechSynthesis.speak(speech);
    }
    void play(last.answer);
  },[last,read,mode,voices,voice]);
  return {mode,phase,start,stop,read,setRead,voice,select,voices,finish:()=>{if(rec.current?.state==='recording')rec.current.stop();}};
}