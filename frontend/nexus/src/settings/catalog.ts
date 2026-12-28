// Canonical Jaeger Settings Catalog — surfaces all real settings pages by category.
export const groups = [
  {
    title: 'Agents & Autonomy',
    description: 'Configure agent personas, models, skills, tools, permissions, approvals, and subagent runs.',
    rows: [
      { id: 'agents', label: 'Agent Profiles & Persona', icon: 'robot', description: 'Edit agent identity, instructions, model, and role settings' },
      { id: 'approvals', label: 'Approvals & Auto-Review', icon: 'zap', description: 'Auto-review policy, approval history, and unattended rules' },
      { id: 'permissions', label: 'Permission Rules', icon: 'settings-cog', description: 'Fine-grained allow, ask, and deny rules for agent tools' },
      { id: 'tools', label: 'Tools & Execution Mode', icon: 'settings-cog', description: 'Inspect registered tools and govern tool permissions' },
      { id: 'skills', label: 'Skills & Importers', icon: 'book-open', description: 'Browse installed agent skills and import external skill packs' },
      { id: 'subagent-resume', label: 'Resumable Subagents', icon: 'robot', description: 'Checkpoint, continue, and inspect background subagent runs' },
      { id: 'worktrees', label: 'Worktree Pool', icon: 'archive', description: 'Manage isolated git worktrees for parallel agent coding' },
    ],
  },
  {
    title: 'Models & Routing',
    description: 'Choose the main model, backup fallbacks, subagents, provider keys, and routing budgets.',
    rows: [
      { id: 'models', label: 'Models & Fallbacks', icon: 'cpu', description: 'Main model, fallback chain, subagent delegation, and auxiliary models' },
      { id: 'providers', label: 'Providers & Keys', icon: 'zap', description: 'Manage the accounts and API keys your agents use for AI models' },
      { id: 'control-plane', label: 'Control Plane', icon: 'chart-line', description: 'Capability tiers, routing, provider health, cooldowns, and budgets' },
    ],
  },
  {
    title: 'Integrations & Channels',
    description: 'Connections, MCP servers, messaging channels, browser supervision, email, and credentials.',
    rows: [
      { id: 'integrations', label: 'Integrations & Connections', icon: 'plug', description: 'Connected providers, channels, and external services' },
      { id: 'connectors', label: 'MCP Connectors', icon: 'plug', description: 'Configure MCP servers, OAuth tokens, and per-tool policies' },
      { id: 'pairing', label: 'Channel Pairing', icon: 'users', description: 'Pair external channels and approve inbound senders' },
      { id: 'browser', label: 'Supervised Browser', icon: 'search', description: 'Manage supervised browser worker sessions and site grants' },
      { id: 'mail-steward', label: 'Automated Email Management', icon: 'archive', description: 'Apple Mail accounts, organization rules, cadence, and caps' },
      { id: 'vault', label: 'Credential Vault', icon: 'settings-cog', description: 'Encrypted secrets, audit trail, and scoped credential requests' },
    ],
  },
  {
    title: 'Memory & Knowledge',
    description: 'Inspect, edit, or forget what Jaeger remembers across global and project scopes.',
    rows: [
      { id: 'memory', label: 'Memory & Transparency', icon: 'book-open', description: 'Inspect, explain, edit, or forget memories and set project memory scope' },
    ],
  },
  {
    title: 'Your Account & Data',
    description: 'Workspace defaults, account plan, AI usage, chat history, and backups.',
    rows: [
      { id: 'general', label: 'General & Workspace', icon: 'settings-cog', description: 'Default working directory, execution mode, authorized runs, and phone tabs' },
      { id: 'billing', label: 'Account & Plan', icon: 'users', description: 'Your Jaeger account, plan and billing' },
      { id: 'usage', label: 'Usage', icon: 'coins', description: 'How much AI you have used, by model and by agent' },
      { id: 'sessions', label: 'Chats & History', icon: 'archive', description: 'Archiving old chats, and where new chats start' },
      { id: 'backup', label: 'Backup & Transfer', icon: 'upload', description: 'Back up your settings, or move them to another computer' },
      { id: 'sqlite-backups', label: 'SQLite Backups', icon: 'archive', description: 'Create, verify, prune, and restore Gateway SQLite snapshots' },
    ],
  },
  {
    title: 'Look and Feel',
    description: 'How Jaeger looks, and how it gets your attention.',
    rows: [
      { id: 'appearance', label: 'Appearance', icon: 'colors-swatch', description: 'Light or dark, text size, language and background' },
      { id: 'notifications', label: 'Notifications', icon: 'bell', description: 'Alerts when Jaeger needs you, and its sounds' },
      { id: 'keybinds', label: 'Keyboard Shortcuts', icon: 'keyboard', description: 'Keys for common actions, and how to change them' },
    ],
  },
  {
    title: 'Your Computers',
    description: 'Where your agents run, live status, and whether Jaeger is running well there.',
    rows: [
      { id: 'gateway', label: 'Machines & Hosts', icon: 'server', description: 'Computers your agents run on, and connecting more of them' },
      { id: 'system', label: 'System & Diagnostics', icon: 'chart-line', description: 'Check that Jaeger is running well on this computer, and fix problems' },
      { id: 'reliability', label: 'Gateway Reliability', icon: 'chart-line', description: 'Delivery ledger, idle restart drain, and runtime lock status' },
    ],
  },
  {
    title: 'Help and Advanced',
    description: 'Updates, guides, plugins, and options for power users.',
    rows: [
      { id: 'about', label: 'About & Updates', icon: 'circle-info', description: 'Your version, and getting the latest one' },
      { id: 'documentation', label: 'Documentation', icon: 'book-open', description: 'Guides and answers on the Jaeger website' },
      { id: 'plugins', label: 'Plugins', icon: 'plug', description: 'Settings pages added by your installed plugins' },
      { id: 'advanced', label: 'Advanced', icon: 'settings-cog', description: 'Startup, limits, import and export, and other technical options' },
    ],
  },
];
