import {ArrowUpRight} from 'lucide-react';
import {findDestination} from '../registry/destinations.ts';
import '../overview/home.css';
const tools={
  creative:[['Gather references','Browse sources alongside the conversation.','panel:browser'],['Draft a storyboard','Plan shots, narration and edits in Chats.','chat'],['Review assets','Find saved outputs and project material.','library'],['Inspect files','Open the project files panel.','panel:files']],
  developer:[['Source files','Inspect the working tree alongside Chats.','panel:files'],['Terminal','Open a shell for builds and tests.','panel:terminal'],['Review changes','Inspect the current changes before shipping.','panel:review'],['Runtime logs','Investigate Gateway events and failures.','logs']],
  robotics:[['Droid console','Inspect the camera and device controls.','droid'],['Worldview','Open the spatial workbench.','panel:worldview'],['System monitor','Check host resources and hardware load.','monitor'],['Engineering queue','Review build tasks and dependencies.','work']]
} as const;
export default function Workspace({id,navigate}:{id:keyof typeof tools;navigate:(id:string)=>void}){
  return <article className="nx-brief"><h1>{findDestination(id)?.label}</h1>
    <div className="nx-brief-grid">{tools[id].map(([action,hint,target])=><section key={target}>
      <h2><button onClick={()=>navigate(target)}>{action} <ArrowUpRight size={16}/></button></h2><p>{hint}</p>
    </section>)}</div></article>;
}
