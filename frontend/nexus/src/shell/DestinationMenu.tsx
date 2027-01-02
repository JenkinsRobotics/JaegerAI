import { useContext, useEffect, useState } from 'react';
import {
  Activity, AudioLines, BellDot, Bot, Brain, BookOpen, Cable, CalendarDays, ClipboardCheck,
  Clock, ClockAlert, CodeXml, Compass, Download, Folder, Folders, History, Inbox, Layers,
  LayoutTemplate, Link2, ListChecks, ListFilter, ListTree, MessageSquare, Monitor, Network,
  Package, PauseCircle, Plus, Puzzle, Radio, Repeat2, RotateCcw, ScanFace, Search, Server,
  ShieldCheck, Star, Sun, Timer, UserPlus, Users, Webhook, Workflow, Wrench, Zap,
} from 'lucide-react';
import { RailSearch, RailSearchButton } from '../chat/RailSearch.tsx';
import { RailAction, RailFrame } from '../chat/ChatSurface.tsx';
import type { Gateway } from '../gateway/index.ts';
import { listTeammates } from '../gateway/agentsManageClient.ts';
import { listProjects } from '../gateway/projectsPlans.ts';
import { sections, type WorkSection } from '../registry/sections.ts';
import { findDestination } from '../registry/destinations.ts';
import type { WorkItem } from '../work/workNavigation.ts';
import { stars, type LibraryFolders } from '../work/libraryFolders.ts';
import { RailGroup, type RailEntry } from './RailGroup.tsx';
import { InterfaceMode } from './InterfaceMode.tsx';

const icons = {
  brief: Sun, attention: BellDot, voice: AudioLines, faces: ScanFace, devices: Monitor, droid: Bot, monitor: Activity,
  teammates: Users, workers: Activity, history: History, promotions: UserPlus, access: ShieldCheck, memory: Brain, delegation: Network,
  studios: LayoutTemplate, outputs: Download, inbox: Inbox, board: ListChecks, live: Radio, projects: Folders, plans: ListTree, dependencies: Workflow,
  failures: RotateCcw, approvals: ClipboardCheck, jobs: ListChecks, autonomy: ShieldCheck, activity: Activity,
  library: Clock, starred: Star, all: Layers, types: ListFilter, versions: History, artifacts: Link2, saved: Search,
  routines: CalendarDays, schedules: Repeat2, events: Zap, paused: PauseCircle, runs: History,
  webhooks: Webhook, retry: Timer, missed: ClockAlert, browse: Compass, installed: Package, updates: Download,
  connections: Cable, plugins: Puzzle, skills: BookOpen, templates: LayoutTemplate, tools: Wrench, mcp: Server, local: CodeXml,
};

export type MenuProps = {
  gateway: Gateway;
  folders: LibraryFolders;
  go: (dest: string, sid?: string) => void;
  open: (item: WorkItem) => void;
  selectedId?: string;
  onBrowse: (section: WorkSection, id?: string) => void;
};
type Shortcut = { id: string; label: string; kind: 'chat' | 'team' | 'project' };

export function DestinationMenu({ section, selectedId, gateway, folders, go, open, onBrowse, dismiss }: MenuProps & {
  section: WorkSection; dismiss: () => void;
}) {
  const { page } = sections[section];
  const advanced = useContext(InterfaceMode)?.mode === 'advanced';
  const title = findDestination(page)!.label;
  const [searching, setSearching] = useState(false);
  const [query, setQuery] = useState('');
  function closeSearch() { setSearching(false); setQuery(''); }
  const [links, setLinks] = useState<Shortcut[]>([]);
  useEffect(() => {
    let active = true;
    async function load(): Promise<Shortcut[]> {
      if (page === 'agents') return (await listTeammates({ includeRunners: false }))
        .filter(t => t.kind !== 'runner').map(t => ({ id: t.teammate_id, label: t.callsign || t.name, kind: 'team' }));
      if (page === 'home' || page === 'work') {
        const [sessions, projects] = await Promise.all([
          page === 'home' ? gateway.listSessions().catch(() => []) : [],
          listProjects().catch(() => []),
        ]);
        return [
          ...sessions.filter(s => !s.archived && !s.isDispatch && !s.isHome).slice(0, 2)
            .map(s => ({ id: s.sessionId, label: s.title || 'Untitled chat', kind: 'chat' as const })),
          ...projects.sort((a, b) => (b.updated_at ?? 0) - (a.updated_at ?? 0)).slice(0, page === 'home' ? 1 : 5).map(p => ({ id: p.id, label: p.name, kind: 'project' as const })),
        ];
      }
      return [];
    }
    void load().then(rows => { if (active) setLinks(rows); }).catch(() => { if (active) setLinks([]); });
    return () => { active = false; };
  }, [gateway, page, section]);

  const actions: Partial<Record<typeof page, [string, () => void]>> = {
    home: ['Ask Jaeger', () => go('chat')],
    agents: ['Add teammate', () => onBrowse('teammates', 'new')],
    work: ['New task', () => onBrowse('board', 'new')],
    automations: ['New automation', () => onBrowse('routines', 'new')],
    library: ['New collection', () => {
      const name = window.prompt('Collection name')?.trim();
      if (name) { folders.add(name); onBrowse(name === stars ? 'starred' : 'all', name); }
    }],
  };
  const action = actions[page];
  const groups = new Map<string, RailEntry[]>();
  function add(group: string, entry: RailEntry) {
    if (!(group + ' ' + entry.label).toLowerCase().includes(query.trim().toLowerCase())) return;
    const rows = groups.get(group) ?? [];
    rows.push({ ...entry, select: () => { closeSearch(); dismiss(); entry.select(); } });
    groups.set(group, rows);
  }
  for (const id of Object.keys(sections) as WorkSection[]) {
    const row = sections[id];
    if (row.page !== page || (row.advanced && !advanced)) continue;
    add(row.group, { id, label: row.title, icon: icons[id], current: section === id && !(id === 'all' && selectedId), select: () => onBrowse(id) });
  }
  const extra = page === 'agents' ? 'Your team' : page === 'home' ? 'Continue' : 'Recent projects';
  for (const { id, label, kind } of links) {
    add(extra, { id: kind + id, label, icon: kind === 'team' ? Bot : kind === 'chat' ? MessageSquare : Folder,
      select: () => kind === 'team' ? onBrowse('teammates', id) :
        kind === 'chat' ? go('chat', id) : open({ kind: 'project', id, label }) });
  }
  if (page === 'library') for (const { name } of folders.folders) {
    if (name !== stars) add('Collections', { id: name, label: name, icon: Folder, current: section === 'all' && name === selectedId, select: () => onBrowse('all', name) });
  }
  const priority = ['', 'Continue', 'Your team', 'Planning', 'Recent projects', 'Collections'];
  const order = (name: string) => priority.includes(name) ? priority.indexOf(name) : priority.length;
  const search = 'Search ' + title.toLowerCase() + ' shortcuts';
  return <RailFrame title={title} actions={<RailSearchButton label={search} expanded={searching}
    toggle={() => searching ? closeSearch() : setSearching(true)} />}>
    {searching && <RailSearch label={search} value={query} change={setQuery} close={closeSearch} />}
    {action && <RailAction label={action[0]} icon={<Plus size={16} />} onNew={() => { dismiss(); action[1](); }} />}
    <nav className="jg-work-sections" aria-label={title + ' navigation'}>
      {[...groups].sort(([a], [b]) => order(a) - order(b)).map(([name, entries]) =>
        <RailGroup key={name} title={name} entries={entries} />)}
      {!groups.size && <p role="status">No matching shortcuts.</p>}
    </nav>
  </RailFrame>;
}
