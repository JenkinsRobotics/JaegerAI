// Every section has one primary owner. Old /work/... bookmarks resolve through this table.
export const sections = {
  brief: { page: 'home', title: 'Daily brief', group: '', advanced: false },
  attention: { page: 'home', title: 'Needs you', group: '', advanced: false },
  voice: { page: 'home', title: 'Voice', group: 'Companion', advanced: false },
  faces: { page: 'home', title: 'Faces & personalities', group: 'Companion', advanced: false },
  devices: { page: 'home', title: 'Connected devices', group: 'Devices & status', advanced: true },
  droid: { page: 'home', title: 'Droid controls', group: 'Devices & status', advanced: true },
  monitor: { page: 'home', title: 'System status', group: 'Devices & status', advanced: true },
  teammates: { page: 'agents', title: 'Teammates', group: '', advanced: false },
  workers: { page: 'agents', title: 'Active workers', group: '', advanced: false },
  history: { page: 'agents', title: 'Worker history', group: 'Temporary workers', advanced: false },
  promotions: { page: 'agents', title: 'Save as teammate', group: 'Temporary workers', advanced: false },
  access: { page: 'agents', title: 'Tools & access', group: 'Agent controls', advanced: true },
  memory: { page: 'agents', title: 'Memory', group: 'Agent controls', advanced: true },
  delegation: { page: 'agents', title: 'Delegation rules', group: 'Agent controls', advanced: true },
  inbox: { page: 'work', title: 'Needs you', group: '', advanced: false },
  board: { page: 'work', title: 'Tasks', group: '', advanced: false },
  live: { page: 'work', title: 'Running now', group: '', advanced: false },
  studios: { page: 'work', title: 'Studios', group: '', advanced: false },
  projects: { page: 'work', title: 'Projects', group: 'Planning', advanced: false },
  plans: { page: 'work', title: 'Plans', group: 'Planning', advanced: false },
  dependencies: { page: 'work', title: 'Dependencies', group: 'Execution details', advanced: true },
  failures: { page: 'work', title: 'Failures & retries', group: 'Execution details', advanced: true },
  approvals: { page: 'work', title: 'Approval history', group: 'Execution details', advanced: true },
  jobs: { page: 'work', title: 'Jobs & review', group: 'Execution details', advanced: true },
  autonomy: { page: 'work', title: 'Autonomy & grants', group: 'Execution details', advanced: true },
  activity: { page: 'work', title: 'Activity', group: 'Execution details', advanced: true },
  library: { page: 'library', title: 'Recent', group: '', advanced: false },
  outputs: { page: 'library', title: 'Studio outputs', group: '', advanced: false },
  starred: { page: 'library', title: 'Starred', group: '', advanced: false },
  all: { page: 'library', title: 'All items', group: '', advanced: false },
  types: { page: 'library', title: 'Filter by type', group: '', advanced: false },
  versions: { page: 'library', title: 'Version history', group: 'File details', advanced: true },
  artifacts: { page: 'library', title: 'Sources', group: 'File details', advanced: true },
  saved: { page: 'library', title: 'Saved searches', group: 'File details', advanced: true },
  routines: { page: 'automations', title: 'Upcoming', group: '', advanced: false },
  schedules: { page: 'automations', title: 'Schedules', group: '', advanced: false },
  events: { page: 'automations', title: 'Event triggers', group: '', advanced: false },
  paused: { page: 'automations', title: 'Paused', group: '', advanced: false },
  runs: { page: 'automations', title: 'Run history', group: 'History', advanced: false },
  webhooks: { page: 'automations', title: 'Webhooks', group: 'Advanced controls', advanced: true },
  retry: { page: 'automations', title: 'Retry rules', group: 'Advanced controls', advanced: true },
  missed: { page: 'automations', title: 'Missed runs', group: 'Advanced controls', advanced: true },
  browse: { page: 'extensions', title: 'Browse', group: '', advanced: false },
  installed: { page: 'extensions', title: 'Installed', group: '', advanced: false },
  updates: { page: 'extensions', title: 'Updates', group: '', advanced: false },
  connections: { page: 'extensions', title: 'Connections', group: '', advanced: false },
  plugins: { page: 'extensions', title: 'Plugins', group: 'Browse by type', advanced: false },
  skills: { page: 'extensions', title: 'Skills', group: 'Browse by type', advanced: false },
  templates: { page: 'extensions', title: 'Templates', group: 'Browse by type', advanced: false },
  tools: { page: 'extensions', title: 'Tools', group: 'Developer tools', advanced: true },
  mcp: { page: 'extensions', title: 'MCP servers', group: 'Developer tools', advanced: true },
  local: { page: 'extensions', title: 'Local extensions', group: 'Developer tools', advanced: true },
} as const;

export type WorkSection = keyof typeof sections;
export type RailPage = (typeof sections)[WorkSection]['page'];
export const defaults = {
  home: 'brief', agents: 'teammates', work: 'board', library: 'library',
  automations: 'routines', extensions: 'browse',
} as const satisfies Record<RailPage, WorkSection>;

export function isRailPage(page: string): page is RailPage {
  return Object.hasOwn(defaults, page);
}

export const settingFor: Partial<Record<WorkSection, string>> = {
  devices: 'gateway', delegation: 'models', approvals: 'approvals',
  tools: 'tools', mcp: 'connectors', local: 'plugins',
};

export function workSectionFromHash(hash: string): WorkSection | undefined {
  const [, page, id] = hash.match(/^#\/([^/]+)(?:\/([^/]+))?$/) ?? [];
  if (!id) {
    if (page === 'artifacts' || page === 'research') return 'library';
    if (page === 'market') return 'browse';
    if (page === 'connections' || page === 'inbox' || page === 'routines') return page;
  }
  if (!page || !isRailPage(page)) return;
  if (!id) return defaults[page];
  if (!Object.hasOwn(sections, id)) return;
  const section = id as WorkSection;
  if (sections[section].page === page ||
      (page === 'work' && ['artifacts','library','routines'].includes(section))) return section;
}
