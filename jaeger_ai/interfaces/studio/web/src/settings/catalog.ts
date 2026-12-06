/** One index for Settings navigation, search and the settings landing page. */
export const SETTINGS_ITEMS = [
  {id:'preferences',label:'General',icon:'settings',group:'App',hint:'Theme, text size, motion, sending messages and task notifications'},
  {id:'appearance',label:'App icon',icon:'sparkles',group:'App',hint:'Dock and app branding'},
  {id:'menubar',label:'Menu bar',icon:'window',group:'App',hint:'Native menu icon and layout'},
  {id:'desktop-settings',label:'Mac app',icon:'window',group:'App',hint:'Dock, window pinning, global Quick Ask shortcut and launch at login'},
  {id:'shortcuts',label:'Keyboard & windows',icon:'window',group:'App',hint:'Shortcuts, Quick Ask and Rich TUI'},
  {id:'settings',label:'Identity',icon:'character',group:'Agent',hint:'Agent name, profile and avatar portrait'},
  {id:'models',label:'Models',icon:'cpu',group:'Agent',hint:'Local and cloud providers, model discovery and limits'},
  {id:'runtime-settings',label:'Agent runtime',icon:'brain',group:'Agent',hint:'Sampling, request timeout, GPU layers, context protection, pruning and budgets'},
  {id:'instructions',label:'Instructions',icon:'edit',group:'Agent',hint:'Standing instructions and persistence'},
  {id:'helpers',label:'Helpers',icon:'workflow',group:'Agent',hint:'Delegation, concurrency and timeout'},
  {id:'memory',label:'Memory',icon:'history',group:'Agent',hint:'Inspect, save and forget facts'},
  {id:'permissions',label:'Permissions & safety',icon:'shield',group:'Safety & autonomy',hint:'Host policy, one-action approvals, read-only access and tool grants'},
  {id:'config-cadence',label:'Autonomy & limits',icon:'gauge',group:'Safety & autonomy',hint:'Idle goal progression, cooldowns, hourly budgets and review holds'},
  {id:'config-scheduled',label:'Scheduled work',icon:'calendar',group:'Safety & autonomy',hint:'Enable, pause and configure scheduled primary-agent work'},
  {id:'config-integrations',label:'Plugins & integrations',icon:'plug',group:'Connections',hint:'Discord, Slack, Aether, Minecraft, HTTP and stdio MCP, tool grants'},
  {id:'config-tools',label:'Tool permissions',icon:'wrench',group:'Connections',hint:'Enable tools and inspect permissions'},
  {id:'config-skills',label:'Skills',icon:'sparkles',group:'Connections',hint:'Installed and personal skills'},
  {id:'credentials',label:'Credentials',icon:'shield',group:'Connections',hint:'Store, replace and remove API keys without revealing them'},
  {id:'embodiment',label:'Models & embodiment',icon:'robot',group:'Robot & Avatar',hint:'Model, voice, perception, avatar and connected robot controls'},
  {id:'voice',label:'Voice',icon:'mic',group:'Robot & Avatar',hint:'Speech, hearing, microphone and speaker devices'},
  {id:'audio-settings',label:'Audio & perception',icon:'waveform',group:'Robot & Avatar',hint:'Duplex, wake phrase, barge-in, vision and model paths'},
  {id:'avatar-settings',label:'Avatar runtime',icon:'face',group:'Robot & Avatar',hint:'Pack library, representation, accent, resolution and renderer'},
  {id:'config-avatars',label:'Avatar packs',icon:'character',group:'Robot & Avatar',hint:'Choose and configure an installed avatar pack'},
  {id:'config-device',label:'Connected hardware',icon:'hardware',group:'Robot & Avatar',hint:'Robot capabilities and connected modules'},
  {id:'stream-deck',label:'Stream Deck',icon:'hardware',group:'Robot & Avatar',hint:'15-key Droid cockpit, standby photo slideshow, brightness and key map'},
  {id:'config-outputs',label:'Display outputs',icon:'display',group:'Robot & Avatar',hint:'Live video and physical output channels'},
  {id:'display-settings',label:'Display',icon:'display',group:'Robot & Avatar',hint:'Video outputs, LED panel, gamma and rotation'},
  {id:'data-settings',label:'Data & storage',icon:'folder',group:'Data',hint:'History recording, retention, export and import settings'},
  {id:'updates',label:'Updates',icon:'info',group:'Maintenance',hint:'Installed version, development branch and upstream comparison'},
  {id:'about',label:'About',icon:'info',group:'Maintenance',hint:'Version and key features'},
  {id:'diagnostics',label:'Diagnostics',icon:'gauge',group:'Maintenance',hint:'Run the CLI selfcheck from the app'},
  {id:'capabilities',label:'Capability map',icon:'library',group:'Maintenance',hint:'Find backend controls, CLI utilities and incomplete integrations'},
];
/** Shared views have distinct addresses so Settings never selects another rail section. */
export const SETTINGS_SHARED_PAGES = ['integrations','tools','skills','cadence','scheduled','avatars','device','outputs','workspace','board','tasks','goals','subagents','proposals','perform','chat','demo','system'] as const;
export const SETTINGS_ALIASES: Record<string,string> = Object.fromEntries(SETTINGS_SHARED_PAGES.map(id=>['config-'+id,id]));
export function settingsTarget(page:string){return SETTINGS_SHARED_PAGES.includes(page as typeof SETTINGS_SHARED_PAGES[number])?'config-'+page:page;}
export const isSettingsRoute=(page:string)=>page==='settings-home'||page in SETTINGS_ALIASES||SETTINGS_ITEMS.some(s=>s.id===page);

export const SCHEMA_PAGES: Record<string,{title:string;hint:string;section:string;fields:string[]}> = {
  preferences:{title:'General',hint:'Preferences shared by this robot’s desktop and chat windows.',section:'app',fields:['theme','text_size','reduce_motion','send_with_enter','show_chat_activity','notify_tasks']},
  'desktop-settings':{title:'Mac app',hint:'Applied by the native Jaeger AI app. Global shortcuts require Accessibility or Input Monitoring permission in macOS System Settings.',section:'app',fields:['show_dock_icon','window_on_top','quick_ask_hotkey','floating_input_hotkey','launch_at_login']},
  'runtime-settings':{title:'Agent runtime',hint:'The primary agent’s execution limits and model behavior. Changes apply when idle.',section:'agent',fields:['temperature','timeout_s','gpu_layers','ctx','max_tokens','max_iterations','max_tool_calls','turn_timeout_s','turn_token_budget','context_protection','prune_stale_results','tools_enabled','read_only_tools','persist_sessions','record_history']},
  'audio-settings':{title:'Audio & perception',hint:'Advanced controls from the multimodal runtime. Enable voice on the Voice page to use them.',section:'voice',fields:['audio_mode','output_mode','wake_required','barge_mode','structured_context','vision_enabled','kokoro_language','silero_model_path','vision_mmproj_path']},
  'avatar-settings':{title:'Avatar runtime',hint:'The selected pack and its outputs. Avatar library offers visual pack selection.',section:'avatar',fields:['enabled','library_dir','pack','representation','accent','width','height','fps','gpu']},
};
export const FIELD_COPY:Record<string,[string,string?]> = {
  show_chat_activity:['Show tool activity in chat','Show expandable tools, commands and file changes inside each reply. The Activity side panel remains available.'],
  theme:['Theme'],text_size:['Text size'],reduce_motion:['Reduce interface motion'],send_with_enter:['Enter sends a message','When off, use ⌘/Ctrl+Enter. Shift+Enter always adds a line.'],notify_tasks:['Notify when a task finishes','Uses system notifications when this window is in the background. Your browser or macOS may request permission.'],
  show_dock_icon:['Show Dock icon'],window_on_top:['Keep main window on top'],quick_ask_hotkey:['Quick Ask global shortcut'],floating_input_hotkey:['Floating Input global shortcut','Choose a different shortcut from Quick Ask. Off leaves it available in the menu bar.'],launch_at_login:['Launch at login','Opens the installed app on your next macOS login.'],
  temperature:['Sampling temperature'],timeout_s:['Provider request timeout (seconds)'],gpu_layers:['GPU layers','−1 offloads all layers; 0 uses the CPU. Applies to llama.cpp.'],ctx:['Context tokens'],max_tokens:['Reply tokens'],max_iterations:['Model rounds'],max_tool_calls:['Tool calls'],turn_timeout_s:['Turn timeout (seconds)'],turn_token_budget:['Turn token budget','0 disables the total token cap.'],context_protection:['Protect context window'],prune_stale_results:['Prune stale tool results'],tools_enabled:['Enable agentic tools'],persist_sessions:['Restore conversation context'],record_history:['Record turn history','Turns are also recorded while Restore conversation context is enabled. Existing history and files remain until explicitly deleted.'],
  read_only_tools:['Read-only tool admission','Only tools explicitly marked as read-only can run, including newly loaded tools.'],
  audio_mode:['Audio processing','plain, structured, quasi or full use the existing speech pipeline.'],output_mode:['Spoken reply policy','speech always speaks; mirror speaks audio-input replies; dynamic lets the agent choose. Speak replies must also be enabled.'],wake_required:['Require wake phrase'],barge_mode:['On interruption','Stop the current reply, or continue it after interruption.'],structured_context:['Structured audio context'],vision_enabled:['Enable vision pipeline','Loads the configured vision projector on the next voice start.'],kokoro_language:['Kokoro language code'],silero_model_path:['Voice activity model','Empty uses the bundled Silero model.'],vision_mmproj_path:['Vision projector path','Empty uses the runtime default.'],
  enabled:['Enabled'],library_dir:['Avatar pack library'],pack:['Avatar pack'],representation:['Representation'],accent:['Highlight color'],width:['Output width'],height:['Output height'],fps:['Frames per second'],gpu:['Renderer'],
};
