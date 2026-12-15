import {useEffect,useRef,useState} from 'react';
import type {Gateway} from '../gateway/index.ts';
import type {ChatState} from './state.ts';
import {wakeCommand} from './bar.ts';

type Mode='dictate'|'talk'|'wake';
export function useBarVoice(state:ChatState,api:Gateway['composer'],notice:(s:string)=>void,insert:(s:string)=>void,send:(s:string)=>Promise<boolean>|void){
  const [mode,setMode]=useState<Mode|null>(null),[phase,setPhase]=useState(''),[read,setRead]=useState(false);
  const [voices,setVoices]=useState<SpeechSynthesisVoice[]>([]),[voice,select]=useState('');
  const session=useRef(state.sessionId),active=useRef<AbortController|null>(null),rec=useRef<MediaRecorder|null>(null);
  const latest=useRef({state,send,insert});latest.current={state,send,insert};
  const speaking=useRef(false), generation=useRef(0);
  function cancel(){generation.current++;active.current?.abort();active.current=null;if(speaking.current)window.speechSynthesis?.cancel();speaking.current=false;}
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
      const devices=await navigator.mediaDevices.enumerateDevices();
      const mic=devices.find(d=>d.kind==='audioinput'&&/Insta360 Link 2/i.test(d.label));
      if(signal.aborted)return;
      if(!mic&&devices.some(d=>d.kind==='audioinput'&&d.label))throw new Error('Select Insta360 Link 2 as the microphone.');
      const stream=await navigator.mediaDevices.getUserMedia({audio:{deviceId:mic?{exact:mic.deviceId}:undefined,echoCancellation:true,noiseSuppression:true}});
      const release=()=>stream.getTracks().forEach(t=>t.stop());
      if(signal.aborted){release();return;}
      signal.addEventListener('abort',release,{once:true});
      if(!/Insta360 Link 2/i.test(stream.getAudioTracks()[0]?.label??''))throw new Error('Select Insta360 Link 2 as the microphone.');
      const recorder=new MediaRecorder(stream,{audioBitsPerSecond:64000});rec.current=recorder;
      const parts:Blob[]=[];
      const clip=await new Promise<Blob>((resolve,reject)=>{
        recorder.ondataavailable=e=>parts.push(e.data);
        recorder.onstop=()=>resolve(new Blob(parts,{type:recorder.mimeType}));
        recorder.onerror=()=>reject(new Error('Recording failed.'));
        recorder.start();setPhase(kind==='wake'?'Listening for “Hey Jaeger”':kind==='talk'?'Listening · sends after 19 seconds':'Listening…');
        const timer=setTimeout(()=>{if(recorder.state==='recording')recorder.stop();},kind==='wake'?6000:19000);
        recorder.addEventListener('stop',()=>clearTimeout(timer));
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
    const devices=await navigator.mediaDevices?.enumerateDevices().catch(()=>[]);
    if(token!==generation.current||document.hidden)return;
    if(!devices?.some(d=>d.kind==='audiooutput'&&d.deviceId==='default'&&/Mac Studio Speakers/i.test(d.label))){
      stop();notice('Cannot confirm Mac Studio Speakers as the default output. No audio played.');return;
    }
    const speech=new SpeechSynthesisUtterance(answer);speech.voice=output;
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