import {settingsTarget} from './catalog';
import {useState} from 'react';
import {SettingsPage} from '../SettingsPage';
type Capability = {title:string;status:'Available'|'Partial'|'Developer utility';detail:string;page?:string;command?:string};
const capabilities:Capability[]=[
  {title:'Workspace files and deliverables',status:'Available',page:'workspace',detail:'Browse, edit, download and ask the agent about files in its working folder.'},
  {title:'Kanban and project work',status:'Available',page:'board',detail:'The shared board: Inbox, Next, In progress, Waiting and Done. List and Today views, priorities, due dates, sources and reviewed results.'},
  {title:'Primary tasks and history',status:'Available',page:'tasks',detail:'Assign work, inspect execution results, stop tasks and reopen their conversation.'},
  {title:'Sub-agents',status:'Available',page:'subagents',detail:'Actual active, running and queued helpers, assignments, parent tasks, results and cancellation. Helpers are bounded; optional private file work is reviewed before publication.'},
  {title:'Goals and automatic steps',status:'Available',page:'cadence',detail:'Persistent goals and opt-in idle progression with cooldowns, hourly budgets, per-goal step limits and review after failure.'},
  {title:'Scheduled work',status:'Available',page:'scheduled',detail:'One-time and cron schedules, pause/resume and cancellation. Dispatch uses the primary queue while this app is open and idle.'},
  {title:'Deep Think and skill improvement',status:'Available',page:'proposals',detail:'Staged plans, execution, receipt checks and one informed retry on the primary queue. Optional idle processing and temporary model selection. Skill review requires a new revision; model-weight training is not provided.'},
  {title:'Registered agent tools',status:'Available',page:'tools',detail:'The backend tool catalog exposes availability, permissions and individual enablement. Use enabled tools through the primary agent in Chat or Tasks.'},
  {title:'Skills and skill tools',status:'Available',page:'skills',detail:'Browse installed skills and author personal skills. Skill packaging, review and benchmark tools are accessible through the tool catalog when registered; enabling a tool does not run it.'},
  {title:'Plugins, MCP and credentials',status:'Available',page:'integrations',detail:'Configure supported connections and explicit tool grants. Store credentials in Settings; secret values are not displayed.'},
  {title:'Memory',status:'Available',page:'memory',detail:'Inspect, save and forget facts. The agent’s enabled memory tools expose additional retrieval operations.'},
  {title:'Models and runtime controls',status:'Available',page:'runtime-settings',detail:'Local/cloud models, sampling, context, GPU, iteration/time/tool/token budgets, context pruning and history settings.'},
  {title:'Voice and perception',status:'Available',page:'audio-settings',detail:'Speech/hearing, microphones/speakers, wake and barge behavior, audio modes and vision settings. Installed modules determine availability.'},
  {title:'Avatar packs and channels',status:'Available',page:'avatar-settings',detail:'Select a whole character, traits, preferred voice and appearance; bind a startup default. Pack, accent, renderer, size and frame rate. Outputs has the available video/display channels.'},
  {title:'Scripted performances',status:'Available',page:'perform',detail:'Exact dialogue, expressions, actions, waits and human cues. Scene, motion and bitmap editors live in Animatronics.'},
  {title:'Robot and hardware controls',status:'Partial',page:'device',detail:'Inspect connected capabilities and configured outputs. Physical actuation depends on the host, permissions and connected modules; it is not qualified by desktop tests.'},
  {title:'Native app and menu bar',status:'Available',page:'desktop-settings',detail:'Window/Dock preferences, Quick Ask, launch at login, menu layout and modular icons. macOS permission requirements still apply.'},
  {title:'Data, updates and diagnostics',status:'Available',page:'data-settings',detail:'Inspect storage, export settings/history, and back up or restore the instance on its next launch. Updates compares the development branch; Diagnostics runs the existing selfcheck. Installation remains a source/deployment action.'},
  {title:'Speech benchmarks',status:'Developer utility',detail:'The command-line benchmark is not an in-app job yet. Run from the Agent environment to inspect its options.',command:'python -m jaeger_agent speechbench --help'},
  {title:'WAV replay and headless runtime',status:'Developer utility',detail:'Offline replay and runtime/deployment flags remain command-line utilities. Existing controls are exposed here for discovery; they do not start another runtime in this app.',command:'python -m jaeger_agent multimodal --help'},
  {title:'Deep sleep',status:'Partial',page:'cadence',detail:'Cadence can pause and wait while the user is interacting. A complete deep-sleep lifecycle with model suspension, wake and autonomous maintenance is not implemented.'},
];
export function Capabilities(){const[query,setQuery]=useState('');const rows=capabilities.filter(c=>`${c.title} ${c.detail} ${c.status}`.toLowerCase().includes(query.toLowerCase()));return <SettingsPage title="Capability map" hint="Find backend controls and see which integrations are still incomplete.">
  <input className="settings-search" type="search" aria-label="Search capabilities" placeholder="Search work, tools, voice, diagnostics…" value={query} onChange={e=>setQuery(e.target.value)}/>
  {rows.map(c=><section className="settings-section" key={c.title}><h2>{c.title} <small>· {c.status}</small></h2><p>{c.detail}</p>{c.page&&<a href={'#'+settingsTarget(c.page)} aria-label={`Open controls for ${c.title}`}>Open controls →</a>}{c.command&&<pre className="capability-command">{c.command}</pre>}</section>)}
  {!rows.length&&<p>No matching capabilities.</p>}
</SettingsPage>;}
