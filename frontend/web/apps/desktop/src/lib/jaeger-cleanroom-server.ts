/**
 * In-browser REST, WebSocket, and terminal mocks for the Jaeger workbench.
 *
 * Runs 100% inside the browser with ZERO Electron and ZERO backend daemon required:
 *  - Intercepts same-origin `/api/*` `fetch()` calls with stateful in-memory handlers
 *  - Intercepts same-origin `/api/ws` and `/api/host-terminal` `WebSocket` connections
 *    using the workbench's JSON-RPC 2.0 and terminal contracts
 *  - Runs beneath `installBrowserDesktopBridge()`
 *
 * A live integration needs an adapter from these preview contracts to the
 * JaegerAI Gateway HTTP and `/v1/rpc/ws` contracts.
 */

import { JaegerGatewayChat, type ChatGatewayEvent } from './jaeger-gateway-chat'
import type { SessionHandle, SessionSnapshotResult } from './jaeger-gateway-contract.generated'

interface CleanroomProfile {
  name: string
  display_name: string
  bot_title?: string
  is_default: boolean
  has_env: boolean
  model: string
  provider: string
  path: string
  skill_count: number
  soul: string
  approval_mode: 'manual' | 'smart' | 'off'
  reasoning_effort: string
}

interface CleanroomMessage {
  role: 'user' | 'assistant' | 'system'
  text: string
  content: string
  timestamp: number
  row_id: number
  reasoning?: string
}

interface CleanroomSession {
  id: string
  profile: string
  title: string
  model: string
  provider: string
  reasoning_effort: string
  cwd: string
  git_branch: string | null
  git_repo_root: string | null
  archived: boolean
  created_at: number
  updated_at: number
  ended_at: number | null
  revision: number
  execution_generation: number
  last_sequence: number
  input_tokens: number
  output_tokens: number
  running: boolean
  messages: CleanroomMessage[]
}

const DEFAULT_CWD = '/workspace'
const REPLAY_EPOCH = 'jaeger-cleanroom-epoch-1'
const APP_VERSION = '0.0.8'
let gatewayChat: JaegerGatewayChat | undefined
const gatewayTurns = new Map<string, { requestId?: string; text: string }>()

// Curated Connectors catalog for Connections tab
const CLEANROOM_CONNECTOR_CATALOG = [
  { slug: 'github', name: 'GitHub', description: 'Pull requests, issues, code search, and repository automation.', category: 'Developer', logo_url: null },
  { slug: 'linear', name: 'Linear', description: 'Track issues, sprints, and project milestones directly from chat.', category: 'Developer', logo_url: null },
  { slug: 'slack', name: 'Slack', description: 'Read channels, triage threads, and post owner-approved updates.', category: 'Communication', logo_url: null },
  { slug: 'discord', name: 'Discord', description: 'Connect community channels and webhook bots to your agents.', category: 'Communication', logo_url: null },
  { slug: 'gmail', name: 'Gmail', description: 'Search threads, triage unread mail, and prepare draft replies.', category: 'Communication', logo_url: null },
  { slug: 'google_calendar', name: 'Google Calendar', description: 'Inspect schedules, create events, and coordinate daily routines.', category: 'Productivity', logo_url: null },
  { slug: 'google_drive', name: 'Google Drive', description: 'Search docs, sheets, and shared folders across your workspace.', category: 'Storage', logo_url: null },
  { slug: 'notion', name: 'Notion', description: 'Read and update project docs, databases, and design specs.', category: 'Productivity', logo_url: null },
  { slug: 'figma', name: 'Figma', description: 'Inspect design tokens, frames, and component specs.', category: 'Design', logo_url: null }
]

const CLEANROOM_MCP_SERVERS = [
  {
    name: 'jaeger-workspace',
    transport: 'stdio',
    url: null,
    command: 'jaeger-mcp',
    args: ['--workspace', DEFAULT_CWD],
    env: [],
    auth: null,
    oauth_tokens_present: null,
    enabled: true,
    tools: null,
    source: 'config',
    plugin: null,
    description: 'Local workspace file, git, and package inspection server.'
  }
]

// Curated Jaeger Market plugins catalog (100% JaegerAI-native)
const CLEANROOM_MARKET_PLUGINS = [
  {
    name: 'Jaeger Memory Wiki',
    identifier: 'jaeger-memory-wiki',
    tier: 'official',
    category: 'memory',
    categoryLabel: 'Memory',
    maintainer: 'JaegerAI',
    version: '0.8.0',
    featured: 1,
    stars: 420,
    description: 'Browsable subject pages and daily logs derived from local session history, plus a read-only persistent memory audit panel.',
    overview: 'Compiles your local conversations and SQLite memory snapshots into clean topic pages without leaving your machine.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['memory', 'wiki', 'local-first', 'sqlite'],
    platforms: ['macos', 'linux'],
    capabilities: { providesTools: ['memory_wiki_search', 'memory_wiki_rebuild'], providesHooks: ['session_end'], requiresEnv: [] },
    addedAt: '2026-10-01T00:00:00Z',
    updatedAt: '2026-12-10T00:00:00Z'
  },
  {
    name: 'Jaeger oMLX Local Runtime',
    identifier: 'jaeger-omlx-runtime',
    tier: 'official',
    category: 'models',
    categoryLabel: 'Models',
    maintainer: 'JaegerAI',
    version: '0.8.5',
    featured: 2,
    stars: 385,
    description: 'Run Qwen4 35B-A3B and Apple Silicon MLX models locally with SSD N-gram offload and 32 GB RAM governor protection.',
    overview: 'Manages local MLX model downloads, KV-cache sizing, and single-heavy-model residency on Apple Silicon Macs.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['omlx', 'apple-silicon', 'qwen4', 'local-models'],
    platforms: ['macos'],
    capabilities: { providesTools: ['omlx_status', 'omlx_load_model'], providesHooks: ['model_switch'], requiresEnv: [] },
    addedAt: '2026-10-15T00:00:00Z',
    updatedAt: '2026-12-11T00:00:00Z'
  },
  {
    name: 'Jaeger ACP Coding Bridge',
    identifier: 'jaeger-acp-bridge',
    tier: 'official',
    category: 'tools',
    categoryLabel: 'Tools',
    maintainer: 'JaegerAI',
    version: '0.8.2',
    featured: 3,
    stars: 312,
    description: 'Supervise external coding agents (Gemini CLI and Codex via ACP) in isolated git worktrees with approval forwarding.',
    overview: 'Streams live diffs, enforces fail-closed worktree isolation, and routes permission prompts through Jaeger approvals.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['acp', 'gemini', 'codex', 'worktrees'],
    platforms: ['macos', 'linux'],
    capabilities: { providesTools: ['acp_dispatch', 'acp_cancel'], providesHooks: [], requiresEnv: [] },
    addedAt: '2026-11-01T00:00:00Z',
    updatedAt: '2026-12-09T00:00:00Z'
  },
  {
    name: 'Jaeger Robotics & ROS2 Bridge',
    identifier: 'jaeger-robotics-ros2',
    tier: 'official',
    category: 'platform',
    categoryLabel: 'Platforms',
    maintainer: 'JaegerAI',
    version: '0.8.1',
    featured: 4,
    stars: 294,
    description: 'Telemetry, camera buffers, and fail-closed E-Stop supervision for desktop droids and ROS2/Zenoh hardware rigs.',
    overview: 'Connects Jaeger agents to live robot state while latching motor commands whenever E-Stop or safety gates trigger.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['robotics', 'ros2', 'zenoh', 'estop'],
    platforms: ['macos', 'linux'],
    capabilities: { providesTools: ['droid_telemetry', 'droid_estop_status'], providesHooks: ['safety_gate'], requiresEnv: [] },
    addedAt: '2026-10-20T00:00:00Z',
    updatedAt: '2026-12-08T00:00:00Z'
  },
  {
    name: 'Jaeger Voice & Avatar Studio',
    identifier: 'jaeger-voice-studio',
    tier: 'official',
    category: 'voice',
    categoryLabel: 'Voice',
    maintainer: 'JaegerAI',
    version: '0.8.0',
    stars: 268,
    description: 'Local Kokoro TTS, Whisper STT, wake-word detection, and real-time audio reactivity for voice conversations.',
    overview: 'Zero-cloud speech pipeline tuned for low latency on Apple Silicon unified memory.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['voice', 'kokoro', 'whisper', 'tts'],
    platforms: ['macos', 'linux'],
    capabilities: { providesTools: ['voice_speak', 'voice_transcribe'], providesHooks: [], requiresEnv: [] },
    addedAt: '2026-09-25T00:00:00Z',
    updatedAt: '2026-12-05T00:00:00Z'
  },
  {
    name: 'Jaeger Mind Loop & Routines',
    identifier: 'jaeger-mind-loop',
    tier: 'official',
    category: 'automation',
    categoryLabel: 'Automation',
    maintainer: 'JaegerAI',
    version: '0.8.0',
    stars: 245,
    description: 'Proactive scheduled routines, background goals, and owner-priority resource scheduling.',
    overview: 'Runs recurring check-ins, repository audits, and research digests while yielding instantly to owner work.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['routines', 'scheduler', 'autonomy'],
    platforms: ['macos', 'linux'],
    capabilities: { providesTools: ['routine_schedule', 'goal_status'], providesHooks: ['idle_tick'], requiresEnv: [] },
    addedAt: '2026-09-18T00:00:00Z',
    updatedAt: '2026-12-04T00:00:00Z'
  },
  {
    name: 'Browser DevTools Inspector',
    identifier: 'browser-devtools-inspector',
    tier: 'verified',
    category: 'web',
    categoryLabel: 'Web & Browser',
    maintainer: 'Jaeger Community',
    version: '1.2.0',
    stars: 198,
    description: 'Inspect live DOM state, console logs, network waterfall, and layout screenshots inside Chrome DevTools.',
    overview: 'Gives agents direct visual verification and accessibility auditing for local web apps.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['chrome', 'devtools', 'qa', 'visual-verification'],
    platforms: ['macos', 'linux', 'windows'],
    capabilities: { providesTools: ['browser_screenshot', 'browser_console'], providesHooks: [], requiresEnv: [] },
    addedAt: '2026-10-10T00:00:00Z',
    updatedAt: '2026-12-01T00:00:00Z'
  },
  {
    name: 'Workspace Task Board',
    identifier: 'workspace-task-board',
    tier: 'verified',
    category: 'desktop',
    categoryLabel: 'Desktop',
    maintainer: 'Jaeger Community',
    version: '1.1.0',
    stars: 174,
    description: 'Kanban boards and work-item queues shared across multiple local and cloud Jaeger agents.',
    overview: 'Coordinate specs, reviews, and background agent assignments on a single local SQLite board.',
    repo: 'https://github.com/JenkinsRobotics/JaegerAI',
    tags: ['kanban', 'tasks', 'multi-agent'],
    platforms: ['macos', 'linux', 'windows'],
    capabilities: { providesTools: ['board_create_card', 'board_move_card'], providesHooks: [], requiresEnv: [] },
    addedAt: '2026-11-05T00:00:00Z',
    updatedAt: '2026-12-06T00:00:00Z'
  }
]

// Curated Jaeger Market skills catalog
const CLEANROOM_MARKET_SKILLS = [
  {
    name: 'codebase-research',
    identifier: 'engineering/codebase-research',
    source: 'official',
    category: 'engineering',
    categoryLabel: 'Engineering',
    author: 'JaegerAI',
    featured: 1,
    stars: 340,
    description: 'Map modular Python and React packages, verify layering boundaries, and trace runtime data flows.',
    tags: ['architecture', 'research', 'verification'],
    addedAt: '2026-10-01T00:00:00Z',
    updatedAt: '2026-12-10T00:00:00Z'
  },
  {
    name: 'design-engineering-craft',
    identifier: 'design/design-engineering-craft',
    source: 'official',
    category: 'design',
    categoryLabel: 'Design',
    author: 'JaegerAI',
    featured: 2,
    stars: 318,
    description: 'High-craft web UI architecture, typographic hierarchy, fluid interaction polish, and anti-slop visual QA.',
    tags: ['ui', 'ux', 'css', 'a11y'],
    addedAt: '2026-10-12T00:00:00Z',
    updatedAt: '2026-12-11T00:00:00Z'
  },
  {
    name: 'local-mlx-models',
    identifier: 'models/local-mlx-models',
    source: 'official',
    category: 'models',
    categoryLabel: 'Models',
    author: 'JaegerAI',
    featured: 3,
    stars: 290,
    description: 'Configure oMLX, SSD N-gram offloading, and Qwen4 quantization budgets on 32 GB Apple Silicon.',
    tags: ['mlx', 'omlx', 'apple-silicon', 'qwen4'],
    addedAt: '2026-11-02T00:00:00Z',
    updatedAt: '2026-12-10T00:00:00Z'
  },
  {
    name: 'robotics-safety-estop',
    identifier: 'robotics/robotics-safety-estop',
    source: 'official',
    category: 'robotics',
    categoryLabel: 'Robotics',
    author: 'JaegerAI',
    stars: 255,
    description: 'Fail-closed motor guardrails, E-Stop verification, and bounded camera buffer policies for hardware agents.',
    tags: ['robotics', 'safety', 'estop'],
    addedAt: '2026-10-22T00:00:00Z',
    updatedAt: '2026-12-07T00:00:00Z'
  },
  {
    name: 'worktree-isolation',
    identifier: 'engineering/worktree-isolation',
    source: 'official',
    category: 'engineering',
    categoryLabel: 'Engineering',
    author: 'JaegerAI',
    stars: 229,
    description: 'Run parallel coding agents safely in isolated git worktrees without risking dirty checkout state.',
    tags: ['git', 'worktree', 'acp'],
    addedAt: '2026-11-10T00:00:00Z',
    updatedAt: '2026-12-09T00:00:00Z'
  },
  {
    name: 'autonomous-routines',
    identifier: 'automation/autonomous-routines',
    source: 'official',
    category: 'automation',
    categoryLabel: 'Automation',
    author: 'JaegerAI',
    stars: 214,
    description: 'Author reliable cron schedules, daily briefings, and watchdog checks with clear delivery policies.',
    tags: ['routines', 'cron', 'automation'],
    addedAt: '2026-10-08T00:00:00Z',
    updatedAt: '2026-12-03T00:00:00Z'
  }
]

// Virtual workspace files for the Right Side Panel "Files" explorer
const MOCK_FS_TREE: Record<
  string,
  Array<{ name: string; path: string; isDir: boolean; size: number; mtime: number }>
> = {
  [DEFAULT_CWD]: [
    { name: 'AGENTS.md', path: `${DEFAULT_CWD}/AGENTS.md`, isDir: false, size: 1824, mtime: Date.now() - 3600_000 },
    { name: 'README.md', path: `${DEFAULT_CWD}/README.md`, isDir: false, size: 3210, mtime: Date.now() - 7200_000 },
    { name: 'jaeger', path: `${DEFAULT_CWD}/jaeger`, isDir: false, size: 4280, mtime: Date.now() - 1800_000 },
    { name: 'packages', path: `${DEFAULT_CWD}/packages`, isDir: true, size: 0, mtime: Date.now() - 900_000 },
    { name: 'jaeger_ai', path: `${DEFAULT_CWD}/jaeger_ai`, isDir: true, size: 0, mtime: Date.now() - 900_000 },
    { name: 'docs', path: `${DEFAULT_CWD}/docs`, isDir: true, size: 0, mtime: Date.now() - 5400_000 }
  ],
  [`${DEFAULT_CWD}/packages`]: [
    { name: 'jaeger-gateway', path: `${DEFAULT_CWD}/packages/jaeger-gateway`, isDir: true, size: 0, mtime: Date.now() - 900_000 },
    { name: 'jaeger-acp', path: `${DEFAULT_CWD}/packages/jaeger-acp`, isDir: true, size: 0, mtime: Date.now() - 900_000 },
    { name: 'jaeger-ui-protocol', path: `${DEFAULT_CWD}/packages/jaeger-ui-protocol`, isDir: true, size: 0, mtime: Date.now() - 900_000 }
  ],
  [`${DEFAULT_CWD}/jaeger_ai`]: [
    { name: 'interfaces', path: `${DEFAULT_CWD}/jaeger_ai/interfaces`, isDir: true, size: 0, mtime: Date.now() - 900_000 }
  ],
  [`${DEFAULT_CWD}/docs`]: [
    { name: 'architecture', path: `${DEFAULT_CWD}/docs/architecture`, isDir: true, size: 0, mtime: Date.now() - 5400_000 }
  ]
}

const MOCK_FS_FILES: Record<string, string> = {
  [`${DEFAULT_CWD}/AGENTS.md`]: `# JaegerAI — Developer & Agent Operating Guide

This workspace is a local-first cognitive AI platform built on modular Python & React 19 packages.

- Gateway: http://127.0.0.1:33418
- Studio WebUI: http://127.0.0.1:8798
- Active Release Target: v0.0.8 (Beta)
`,
  [`${DEFAULT_CWD}/README.md`]: `# JaegerAI

Local-first multi-agent cognitive platform for Apple Silicon & robotics.

## Quick Commands
- \`./jaeger status\` — Live Gateway, RAM, Mind Loop & Fleet
- \`./jaeger open\` — Launch the unified WebUI
- \`./jaeger verify\` — Run full backend + frontend checks
`,
  [`${DEFAULT_CWD}/jaeger`]: `#!/usr/bin/env bash
# Jaeger CLI entrypoint (cleanroom preview)
exec "$HOME/.jaeger/venv/bin/python" -m jaeger_cli "$@"
`
}

const state = {
  rowCounter: 1,
  sessionCounter: 1,
  uiPrefsRevision: 1,
  uiPrefs: {} as Record<string, string | null>,
  profiles: [
    {
      name: 'default',
      display_name: 'Jaeger',
      bot_title: 'Jaeger',
      is_default: true,
      has_env: true,
      model: 'mistral-large-4',
      provider: 'ollama-cloud',
      path: '/workspace/.jaeger',
      skill_count: 6,
      soul: `# Jaeger

You are Jaeger, a capable local-first autonomous assistant running on this device.
Be concise, proactive, honest about what was verified, and respect the owner's approval mode.
`,
      approval_mode: 'smart',
      reasoning_effort: 'medium'
    }
  ] as CleanroomProfile[],
  // Fresh Day-0 start: 0 chats ("No chats yet")
  sessions: [] as CleanroomSession[],
  sockets: new Set<MockGatewayWebSocket>(),
  activeStreams: new Map<string, { cancel: () => void }>()
}

function getProfile(name?: string | null): CleanroomProfile {
  const key = (name || 'default').trim() || 'default'

  return state.profiles.find(p => p.name === key) ?? state.profiles[0]
}

function buildModelOptions(profileName?: string | null, sessionId?: string | null) {
  const profile = getProfile(profileName)
  const session = sessionId ? state.sessions.find(s => s.id === sessionId) : undefined
  const activeModel = session?.model || profile.model
  const activeProvider = session?.provider || profile.provider

  return {
    model: activeModel,
    provider: activeProvider,
    providers: [
      {
        slug: 'ollama-cloud',
        name: 'Ollama Cloud',
        is_current: activeProvider === 'ollama-cloud',
        authenticated: true,
        auth_type: 'api_key',
        source: 'configured',
        models: [
          'beam',
          'mimo-v2.6-pro',
          'kimi-k2.7-code',
          'ergo',
          'minimax-m3.1-flash',
          'mistral-large-4'
        ],
        featured_models: ['mistral-large-4', 'kimi-k2.7-code'],
        capabilities: {
          beam: { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 131072 },
          'mimo-v2.6-pro': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 131072 },
          'kimi-k2.7-code': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 262144 },
          ergo: { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 131072 },
          'minimax-m3.1-flash': { fast: true, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 200000 },
          'mistral-large-4': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 262144 }
        },
        pricing: {
          beam: { input: '$0.40', output: '$1.20', free: false },
          'mimo-v2.6-pro': { input: '$0.80', output: '$2.40', free: false },
          'kimi-k2.7-code': { input: '$0.60', output: '$2.50', free: false },
          ergo: { input: '$0.50', output: '$1.50', free: false },
          'minimax-m3.1-flash': { input: '$0.15', output: '$0.60', free: false },
          'mistral-large-4': { input: '$2.00', output: '$6.00', free: false }
        }
      },
      {
        slug: 'omlx',
        name: 'Local · oMLX (Apple Silicon)',
        is_current: activeProvider === 'omlx',
        authenticated: true,
        auth_type: 'local',
        source: 'local',
        models: [
          'mlx-community/Qwen4-35B-A3B-oQ3e-mtp',
          'davidondrej/Qwen4-35B-A3B-Cloudroom-GGUF',
          'mlx-community/Qwen3.5-9B-4bit'
        ],
        featured_models: ['mlx-community/Qwen4-35B-A3B-oQ3e-mtp'],
        capabilities: {
          'mlx-community/Qwen4-35B-A3B-oQ3e-mtp': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 32768 },
          'davidondrej/Qwen4-35B-A3B-Cloudroom-GGUF': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 32768 },
          'mlx-community/Qwen3.5-9B-4bit': { fast: true, reasoning: true, reasoning_efforts: ['low', 'medium'], context_window: 65536 }
        },
        pricing: {
          'mlx-community/Qwen4-35B-A3B-oQ3e-mtp': { input: 'free', output: 'free', free: true },
          'davidondrej/Qwen4-35B-A3B-Cloudroom-GGUF': { input: 'free', output: 'free', free: true },
          'mlx-community/Qwen3.5-9B-4bit': { input: 'free', output: 'free', free: true }
        }
      },
      {
        slug: 'anthropic',
        name: 'Anthropic',
        is_current: activeProvider === 'anthropic',
        authenticated: true,
        auth_type: 'api_key',
        source: 'configured',
        models: ['claude-sonnet-4-6', 'claude-opus-4-6'],
        featured_models: ['claude-sonnet-4-6'],
        capabilities: {
          'claude-sonnet-4-6': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 200000 },
          'claude-opus-4-6': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 200000 }
        },
        pricing: {
          'claude-sonnet-4-6': { input: '$3.00', output: '$15.00', free: false },
          'claude-opus-4-6': { input: '$15.00', output: '$75.00', free: false }
        }
      },
      {
        slug: 'openai',
        name: 'OpenAI',
        is_current: activeProvider === 'openai',
        authenticated: true,
        auth_type: 'api_key',
        source: 'configured',
        models: ['gpt-5.4-codex', 'gpt-5.4'],
        featured_models: ['gpt-5.4-codex'],
        capabilities: {
          'gpt-5.4-codex': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 256000 },
          'gpt-5.4': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 256000 }
        },
        pricing: {
          'gpt-5.4-codex': { input: '$2.50', output: '$10.00', free: false },
          'gpt-5.4': { input: '$2.50', output: '$10.00', free: false }
        }
      },
      {
        slug: 'google',
        name: 'Google Gemini',
        is_current: activeProvider === 'google',
        authenticated: true,
        auth_type: 'api_key',
        source: 'configured',
        models: ['gemini-3.1-pro', 'gemini-3.0-flash'],
        featured_models: ['gemini-3.1-pro'],
        capabilities: {
          'gemini-3.1-pro': { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 1000000 },
          'gemini-3.0-flash': { fast: true, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 1000000 }
        },
        pricing: {
          'gemini-3.1-pro': { input: '$1.25', output: '$5.00', free: false },
          'gemini-3.0-flash': { input: '$0.15', output: '$0.60', free: false }
        }
      }
    ]
  }
}

function projectSessionInfoRow(s: CleanroomSession) {
  const lastMsg = s.messages[s.messages.length - 1]

  return {
    id: s.id,
    title: s.title,
    profile: s.profile,
    connection_id: 'local',
    model: s.model,
    provider: s.provider,
    cwd: s.cwd,
    git_branch: s.git_branch,
    git_repo_root: s.git_repo_root,
    archived: s.archived,
    started_at: s.created_at / 1000,
    updated_at: s.updated_at / 1000,
    ended_at: s.ended_at ? s.ended_at / 1000 : null,
    message_count: s.messages.length,
    preview: lastMsg ? lastMsg.text.slice(0, 120) : '',
    source: 'gui',
    input_tokens: s.input_tokens,
    output_tokens: s.output_tokens,
    total_tokens: s.input_tokens + s.output_tokens,
    running: s.running
  }
}

function projectSessionLiveInfo(s: CleanroomSession) {
  const profile = getProfile(s.profile)

  return {
    session_id: s.id,
    stored_session_id: s.id,
    profile_name: s.profile,
    title: s.title,
    model: s.model,
    provider: s.provider,
    reasoning_effort: s.reasoning_effort,
    cwd: s.cwd,
    git_branch: s.git_branch,
    git_repo_root: s.git_repo_root,
    archived: s.archived,
    revision: s.revision,
    execution_generation: s.execution_generation,
    replay_epoch: REPLAY_EPOCH,
    last_sequence: s.last_sequence,
    running: s.running,
    approval_mode: profile.approval_mode,
    desktop_contract: 8,
    desktop_protocol: 'jaeger-preview-v1',
    context_length: 262144,
    usage: {
      calls: Math.ceil(s.messages.length / 2),
      input: s.input_tokens,
      output: s.output_tokens,
      total: s.input_tokens + s.output_tokens,
      input_tokens: s.input_tokens,
      output_tokens: s.output_tokens,
      total_tokens: s.input_tokens + s.output_tokens,
      context_tokens: s.input_tokens + s.output_tokens,
      context_limit: 262144,
      cache_read_tokens: Math.floor(s.input_tokens * 0.65)
    }
  }
}

function projectSessionSnapshot(s: CleanroomSession) {
  return {
    session_id: s.id,
    stored_session_id: s.id,
    profile: s.profile,
    revision: s.revision,
    execution_generation: s.execution_generation,
    replay_epoch: REPLAY_EPOCH,
    last_sequence: s.last_sequence,
    running: s.running,
    message_count: s.messages.length,
    messages: s.messages.map(m => ({ ...m })),
    info: projectSessionLiveInfo(s),
    prompts: [],
    open_requests: [],
    pending_submissions: []
  }
}

function broadcastEvent(type: string, payload: unknown, opts?: { sessionId?: string; profile?: string }) {
  let seq: number | undefined
  let generation: number | undefined

  if (opts?.sessionId) {
    const s = state.sessions.find(item => item.id === opts.sessionId)
    if (s) {
      s.last_sequence += 1
      seq = s.last_sequence
      generation = s.execution_generation
    }
  }

  const frame = JSON.stringify({
    jsonrpc: '2.0',
    method: 'event',
    params: {
      type,
      payload,
      ...(opts?.sessionId ? { session_id: opts.sessionId } : {}),
      ...(opts?.profile ? { profile: opts.profile } : {}),
      ...(seq !== undefined ? { seq } : {}),
      ...(generation !== undefined ? { execution_generation: generation } : {}),
      replay_epoch: REPLAY_EPOCH
    }
  })

  for (const ws of state.sockets) {
    ws.deliverRaw(frame)
  }
}

function buildSmartReply(prompt: string, model: string, profile: CleanroomProfile): string {
  const clean = prompt.trim()

  return [
    `**${profile.display_name}** (\`${model}\`) received your task:`,
    '',
    `> ${clean}`,
    '',
    'This is a preview response. Connect JaegerAI to run the task with your selected model.'
  ].join('\n')
}

function createCleanroomSession(params: Record<string, unknown>): CleanroomSession {
  const profile = getProfile(typeof params.profile === 'string' ? params.profile : 'default')
  const id = `jaeger-sess-${Date.now()}-${state.sessionCounter++}`
  const now = Date.now()
  const session: CleanroomSession = {
    id,
    profile: profile.name,
    title: typeof params.title === 'string' && params.title.trim() ? params.title.trim() : 'Untitled chat',
    model: typeof params.model === 'string' && params.model.trim() ? params.model.trim() : profile.model,
    provider: typeof params.provider === 'string' && params.provider.trim() ? params.provider.trim() : profile.provider,
    reasoning_effort:
      typeof params.reasoning === 'string' && params.reasoning.trim()
        ? params.reasoning.trim()
        : typeof params.reasoning_effort === 'string' && params.reasoning_effort.trim()
          ? params.reasoning_effort.trim()
          : profile.reasoning_effort,
    cwd: typeof params.cwd === 'string' && params.cwd.trim() ? params.cwd.trim() : DEFAULT_CWD,
    git_branch: 'dev-0.0.8',
    git_repo_root: DEFAULT_CWD,
    archived: false,
    created_at: now,
    updated_at: now,
    ended_at: null,
    revision: 1,
    execution_generation: 1,
    last_sequence: 0,
    input_tokens: 0,
    output_tokens: 0,
    running: false,
    messages: []
  }

  state.sessions.unshift(session)

  return session
}

function projectGatewaySession(handle: SessionHandle, snapshot?: SessionSnapshotResult): CleanroomSession {
  const session = state.sessions.find(item => item.id === handle.session_id) ?? createCleanroomSession({})
  session.id = handle.session_id
  session.title = handle.title || 'Untitled chat'
  session.model = handle.model ?? ''
  session.provider = ''
  session.cwd = handle.workspace ?? ''
  session.git_branch = null
  session.git_repo_root = null
  session.revision = handle.revision
  session.execution_generation = handle.execution_generation
  session.running = ['running', 'recovering', 'waiting_approval'].includes(handle.execution_state)
  session.archived = handle.archived ?? false
  session.updated_at = (handle.updated_at ?? 0) * 1000
  if (snapshot) {
    session.messages = snapshot.messages?.flatMap(message => message.role === 'tool' ? [] : [{
      role: message.role,
      content: message.content,
      text: message.content,
      row_id: message.id,
      timestamp: message.created_at
    }]) ?? []
  }
  return session
}

function handleChatGatewayEvent(event: ChatGatewayEvent): void {
  const session = state.sessions.find(item => item.id === event.session_id)
  if (!session || (event.execution_generation ?? 0) < session.execution_generation) return
  if (event.execution_generation !== undefined) session.execution_generation = event.execution_generation
  const target = { sessionId: session.id, profile: session.profile }

  if (event.event === 'session.updated') {
    session.title = event.payload.title ?? session.title
    session.revision = event.payload.revision
    broadcastEvent('session.title_updated', { session_id: session.id, title: session.title }, target)
  } else if (event.event === 'turn.state') {
    session.running = ['running', 'recovering', 'waiting_approval'].includes(event.payload.state)
  } else if (event.event === 'message.delta' && event.payload.channel !== 'reasoning') {
    const turn = gatewayTurns.get(session.id) ?? { text: '' }
    const turnId = event.payload.request_id
    if (turn.requestId !== turnId) {
      turn.requestId = turnId
      turn.text = ''
      broadcastEvent('message.start', { turn_id: turnId }, target)
    }
    const offset = turn.text.length
    turn.text += event.payload.delta
    gatewayTurns.set(session.id, turn)
    broadcastEvent('message.delta', { text: event.payload.delta, turn_id: turnId, segment: 0, offset }, target)
  } else if (event.event === 'message.complete') {
    gatewayTurns.delete(session.id)
    session.running = false
    const text = event.payload.content || event.payload.error || ''
    broadcastEvent('message.complete', {
      text,
      status: event.payload.verdict === 'complete' ? 'complete' : 'interrupted',
      persisted_turn: {
        row_ids: event.payload.message_id == null ? [] : [event.payload.message_id],
        final_assistant_row_id: event.payload.message_id,
        complete: event.payload.verdict === 'complete',
        submission_id: event.payload.request_id
      }
    }, target)
    broadcastEvent('session.info', projectSessionLiveInfo(session), target)
    broadcastEvent('session.updated', projectSessionInfoRow(session), target)
  }
}

async function handleChatGatewayRpc(
  chat: JaegerGatewayChat,
  method: string,
  params: Record<string, unknown>
): Promise<unknown> {
  const sid = String(params.session_id ?? '')
  switch (method) {
    case 'session.list': {
      const result = await chat.request('session.list', {})
      return { sessions: (result.sessions ?? []).map(handle => projectSessionInfoRow(projectGatewaySession(handle))) }
    }
    case 'session.create': {
      const snapshot = await chat.request('session.create', {
        source: 'web',
        request_id: typeof params.request_id === 'string' ? params.request_id : undefined,
        title: typeof params.title === 'string' ? params.title : undefined
      })
      const session = projectGatewaySession(snapshot.handle, snapshot)
      broadcastEvent('session.created', projectSessionInfoRow(session), { sessionId: session.id, profile: session.profile })
      return projectSessionSnapshot(session)
    }
    case 'session.resume':
    case 'session.activate': {
      const snapshot = await chat.request('session.resume', { session_id: sid })
      return projectSessionSnapshot(projectGatewaySession(snapshot.handle, snapshot))
    }
    case 'prompt.submit': {
      if (Array.isArray(params.attachments) && params.attachments.length) {
        throw new Error('Attachments are unavailable in this chat integration.')
      }
      const text = String(params.text ?? params.message ?? params.prompt ?? '')
      const inputId = String(params.submission_id ?? params.input_id ?? crypto.randomUUID())
      const result = await chat.request('prompt.submit', { session_id: sid, input_id: inputId, prompt: text })
      if (!result.admitted) throw new Error(result.refusal_reason || 'The Gateway declined the message.')
      return {
        ok: true,
        admitted: true,
        admission_id: result.request_id,
        status: result.queued ? 'queued' : 'running',
        execution_generation: result.execution_generation,
        ref: { session_id: sid }
      }
    }
    case 'session.interrupt':
    case 'prompt.cancel': {
      const session = state.sessions.find(item => item.id === sid)
      if (!session?.execution_generation) throw new Error('This chat has no active turn.')
      const result = await chat.request('prompt.stop', {
        session_id: sid,
        execution_generation: session.execution_generation
      })
      if (!result.ok) throw new Error('The Gateway did not stop the current turn.')
      return { ok: true, session_id: sid, interrupted: true }
    }
    default:
      throw new Error('This operation is unavailable in the Gateway chat integration.')
  }
}

const liveChatMethods = new Set([
  'session.list', 'session.create', 'session.resume', 'session.activate',
  'prompt.submit', 'session.interrupt', 'prompt.cancel', 'session.mutate', 'session.delete'
])

// ---------------------------------------------------------------------------
// Mock Canonical Gateway WebSocket (`/api/ws`)
// ---------------------------------------------------------------------------

class MockGatewayWebSocket extends EventTarget {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  readonly CONNECTING = 0
  readonly OPEN = 1
  readonly CLOSING = 2
  readonly CLOSED = 3

  readonly url: string
  readonly protocol: string
  readonly extensions = ''
  readonly bufferedAmount = 0
  binaryType: BinaryType = 'blob'
  readyState = 0

  onopen: ((ev: Event) => void) | null = null
  onmessage: ((ev: MessageEvent) => void) | null = null
  onerror: ((ev: Event) => void) | null = null
  onclose: ((ev: CloseEvent) => void) | null = null

  private readonly profile: string

  constructor(url: string, protocols?: string | string[]) {
    super()
    this.url = url
    this.protocol = Array.isArray(protocols) ? protocols[0] || '' : protocols || ''
    const parsed = new URL(url, window.location.href)
    this.profile = parsed.searchParams.get('profile') || 'default'

    window.setTimeout(() => {
      if (this.readyState !== 0) {
        return
      }
      this.readyState = 1
      state.sockets.add(this)
      const openEvent = new Event('open')
      this.onopen?.(openEvent)
      this.dispatchEvent(openEvent)

      // Emit gateway.ready immediately so DialReadiness settles at once.
      this.deliverRaw(
        JSON.stringify({
          jsonrpc: '2.0',
          method: 'event',
          params: {
            type: 'gateway.ready',
            payload: {
              skin: {
                name: 'default',
                branding: {
                  agent_name: 'Jaeger',
                  title: 'Jaeger'
                }
              },
              change_events: true,
              replay_epoch: REPLAY_EPOCH,
              heartbeat: true,
              session_authority: true,
              resumed_handshake: true
            }
          }
        })
      )
    }, 8)
  }

  deliverRaw(data: string) {
    if (this.readyState !== 1) {
      return
    }
    const ev = new MessageEvent('message', { data })
    this.onmessage?.(ev)
    this.dispatchEvent(ev)
  }

  send(raw: string) {
    if (this.readyState !== 1) {
      return
    }
    let frame: { id?: string | number; method?: string; params?: Record<string, unknown> }
    try {
      frame = JSON.parse(raw)
    } catch {
      return
    }

    const id = frame.id
    const method = String(frame.method || '')
    const params = (frame.params || {}) as Record<string, unknown>

    const reply = (result: unknown) => {
      if (id === undefined) {
        return
      }
      window.setTimeout(() => {
        this.deliverRaw(JSON.stringify({ jsonrpc: '2.0', id, result }))
      }, 4)
    }

    const fail = (code: number, message: string) => {
      if (id === undefined) {
        return
      }
      window.setTimeout(() => {
        this.deliverRaw(JSON.stringify({ jsonrpc: '2.0', id, error: { code, message } }))
      }, 4)
    }

    if (gatewayChat && liveChatMethods.has(method)) {
      void handleChatGatewayRpc(gatewayChat, method, params).then(reply, error => fail(-32000, String(error)))
      return
    }
    this.handleRpc(method, params, reply, fail)
  }

  private handleRpc(
    method: string,
    params: Record<string, unknown>,
    reply: (res: unknown) => void,
    fail: (code: number, message: string) => void
  ) {
    const profileName = (typeof params.profile === 'string' && params.profile.trim()) || this.profile
    const profile = getProfile(profileName)

    switch (method) {
      case 'gateway.ping':
        return reply({ ok: true, pong: true, ts: Date.now() })

      case 'client.capabilities':
        return reply({ ok: true, declines_not_shown: true, clarify_batch: true })

      case 'client.hello':
        return reply({
          ok: true,
          replay_epoch: REPLAY_EPOCH,
          per_session_replay: [],
          session_authority: true
        })

      case 'client.declare_device':
        return reply({ ok: true })

      case 'model.options':
        return reply(buildModelOptions(profileName, typeof params.session_id === 'string' ? params.session_id : null))

      case 'config.get': {
        const key = String(params.key || '')
        if (key === 'approvals.mode') {
          return reply({ key, value: profile.approval_mode })
        }
        if (key === 'model') {
          return reply({ key, value: profile.model })
        }
        if (key === 'reasoning') {
          return reply({ key, value: profile.reasoning_effort })
        }
        if (key === 'yolo') {
          return reply({ key, value: profile.approval_mode === 'off' })
        }
        return reply({ key, value: null })
      }

      case 'config.set': {
        const key = String(params.key || '')
        const value = params.value
        const sid = typeof params.session_id === 'string' ? params.session_id : null
        const session = sid ? state.sessions.find(s => s.id === sid) : undefined

        if (key === 'model') {
          const raw = String(value || '').trim()
          const isSessionOnly = /\s--session\b/.test(raw)
          const cleaned = raw.replace(/\s--session\b/g, '').trim()
          const providerMatch = cleaned.match(/\s--provider\s+(\S+)/)
          const nextProvider =
            (providerMatch ? providerMatch[1] : typeof params.provider === 'string' ? params.provider : profile.provider) ||
            profile.provider
          const nextModel = cleaned.replace(/\s--provider\s+\S+/, '').trim() || profile.model

          if (!isSessionOnly) {
            profile.model = nextModel
            profile.provider = nextProvider
          }
          if (session) {
            session.model = nextModel
            session.provider = nextProvider
            session.revision += 1
            session.execution_generation += 1
            session.updated_at = Date.now()
            broadcastEvent('session.info', projectSessionLiveInfo(session), {
              sessionId: session.id,
              profile: session.profile
            })
            broadcastEvent('session.updated', projectSessionInfoRow(session), {
              sessionId: session.id,
              profile: session.profile
            })
          }
          return reply({
            ok: true,
            key,
            value: nextModel,
            model: nextModel,
            provider: nextProvider,
            revision: session?.revision ?? 1,
            scope: isSessionOnly ? 'session' : 'profile'
          })
        }
        if (key === 'approvals.mode') {
          const mode = String(value || 'smart').toLowerCase()
          if (mode === 'manual' || mode === 'smart' || mode === 'off') {
            profile.approval_mode = mode
          }
          return reply({ ok: true, key, value: profile.approval_mode })
        }
        if (key === 'reasoning') {
          const effort = String(value || 'medium')
          profile.reasoning_effort = effort
          if (session) {
            session.reasoning_effort = effort
            session.revision += 1
            broadcastEvent('session.info', projectSessionLiveInfo(session), {
              sessionId: session.id,
              profile: session.profile
            })
          }
          return reply({ ok: true, key, value: effort })
        }
        if (key === 'yolo') {
          profile.approval_mode = value ? 'off' : 'smart'
          return reply({ ok: true, key, value: Boolean(value) })
        }
        return reply({ ok: true, key, value })
      }

      case 'free_tier.status':
        return reply({
          available: false,
          enabled: false,
          has_guest: false,
          label: '',
          model: '',
          notice_pending: false
        })

      case 'billing.state':
        return reply({ ok: true, logged_in: false, free_tier_account: false })

      case 'subscription.state':
        return reply({ ok: true, logged_in: false, paid_plan: false })

      case 'onboarding.state':
        return reply({ needed: false, completed: true, skipped: true, status: 'done' })

      case 'setup.status':
        return reply({
          provider_configured: true,
          ready: true,
          inference_provider: profile.provider,
          free_tier_account: false,
          free_tier_route: false,
          other_providers: true
        })

      case 'setup.runtime_check':
        return reply({
          ok: true,
          provider: profile.provider,
          model: profile.model,
          provider_configured: true,
          inference_provider: profile.provider,
          free_tier_account: false,
          free_tier_route: false,
          has_identity: true,
          other_providers: true,
          finished_at: Date.now() / 1000
        })

      case 'system.resources':
        return reply({
          cpu_percent: 11,
          memory_percent: 34,
          memory_used_bytes: 11.4 * 1024 ** 3,
          memory_total_bytes: 32 * 1024 ** 3,
          disk_percent: 42
        })

      case 'session.list':
        return reply({
          sessions: state.sessions
            .filter(s => !params.profile || s.profile === params.profile)
            .map(projectSessionInfoRow)
        })

      case 'session.create': {
        const session = createCleanroomSession({ ...params, profile: profileName })
        broadcastEvent('session.created', projectSessionInfoRow(session), {
          sessionId: session.id,
          profile: session.profile
        })
        return reply(projectSessionSnapshot(session))
      }

      case 'session.resume':
      case 'session.activate': {
        const sid = String(params.session_id || '')
        let session = state.sessions.find(s => s.id === sid)
        if (!session) {
          session = createCleanroomSession({ profile: profileName })
          if (sid) {
            session.id = sid
          }
        }
        return reply(projectSessionSnapshot(session))
      }

      case 'session.events.since':
        return reply({
          events: [],
          latest_seq: 0,
          replay_epoch: REPLAY_EPOCH,
          truncated: false,
          snapshot_required: false
        })

      case 'session.mutate': {
        const sid = String(params.session_id || '')
        const session = state.sessions.find(s => s.id === sid)
        if (!session) {
          return reply({ ok: true, session_id: sid, revision: 1, execution_generation: 1 })
        }
        const op = String(params.operation || '')
        const payload = (params.payload || {}) as Record<string, unknown>
        session.revision += 1
        session.updated_at = Date.now()

        if (op === 'rename' && typeof payload.title === 'string') {
          session.title = payload.title
        } else if (op === 'archive') {
          session.archived = Boolean(payload.archived)
        } else if (op === 'model') {
          if (typeof payload.model === 'string') {
            session.model = payload.model
            profile.model = payload.model
          }
          if (typeof payload.provider === 'string') {
            session.provider = payload.provider
            profile.provider = payload.provider
          }
          session.execution_generation += 1
        } else if (op === 'reasoning') {
          const effort = String(payload.effort || 'medium')
          session.reasoning_effort = effort
          profile.reasoning_effort = effort
          session.execution_generation += 1
        } else if (op === 'workspace' && typeof payload.cwd === 'string') {
          session.cwd = payload.cwd
          session.execution_generation += 1
        }

        const receipt = {
          ok: true,
          status: 'applied',
          operation: op,
          session_id: session.id,
          revision: session.revision,
          execution_generation: session.execution_generation,
          model: session.model,
          provider: session.provider,
          effort: session.reasoning_effort,
          title: session.title,
          archived: session.archived,
          cwd: session.cwd
        }

        broadcastEvent('session.updated', receipt, { sessionId: session.id, profile: session.profile })
        broadcastEvent('session.info', projectSessionLiveInfo(session), {
          sessionId: session.id,
          profile: session.profile
        })

        return reply(receipt)
      }

      case 'session.delete': {
        const sid = String(params.session_id || '')
        state.sessions = state.sessions.filter(s => s.id !== sid)
        broadcastEvent('session.deleted', { session_id: sid }, { sessionId: sid, profile: profileName })
        return reply({ ok: true, session_id: sid })
      }

      case 'prompt.submit': {
        const sid = String(params.session_id || '')
        let session = state.sessions.find(s => s.id === sid)
        if (!session) {
          session = createCleanroomSession({ profile: profileName })
          if (sid) {
            session.id = sid
          }
        }
        const text = String(params.text ?? params.message ?? params.prompt ?? '')
        const admissionId = `adm-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`
        const turnId = `turn-${Date.now()}`
        const now = Date.now()

        const userRowId = state.rowCounter++
        session.messages.push({
          role: 'user',
          text,
          content: text,
          timestamp: now / 1000,
          row_id: userRowId
        })

        if (session.title === 'Untitled chat' || !session.title.trim()) {
          session.title = text.trim().slice(0, 48) || 'New chat'
        }

        session.revision += 1
        session.execution_generation += 1
        session.running = true
        session.updated_at = now

        reply({
          ok: true,
          admitted: true,
          admission_id: admissionId,
          status: 'running',
          execution_generation: session.execution_generation,
          ref: { session_id: session.id }
        })

        // Start realistic streaming response
        this.streamCleanroomTurn(session, text, turnId, userRowId, admissionId)
        return
      }

      case 'session.interrupt':
      case 'prompt.cancel': {
        const sid = String(params.session_id || '')
        const active = state.activeStreams.get(sid)
        if (active) {
          active.cancel()
        }
        return reply({ ok: true, session_id: sid, interrupted: true })
      }

      case 'context.breakdown': {
        const sid = String(params.session_id || '')
        const session = state.sessions.find(s => s.id === sid)
        const used = session ? session.input_tokens + session.output_tokens : 1420
        return reply({
          total_tokens: used,
          context_limit: 262144,
          categories: [
            { id: 'system', label: 'System prompt', tokens: 920 },
            { id: 'tools', label: 'Tool schemas', tokens: 500 },
            { id: 'messages', label: 'Messages', tokens: Math.max(0, used - 1420) }
          ]
        })
      }

      case 'todo.get':
      case 'session.todos':
        return reply({ todos: [] })

      case 'goals.list':
      case 'session.goals':
        return reply({ goals: [] })

      case 'processes.list':
      case 'session.processes':
        return reply({ processes: [] })

      case 'subagents.list':
      case 'session.subagents':
        return reply({ subagents: [] })

      case 'session.control.read':
        return reply({
          control: {
            goal: null,
            loop: null,
            heartbeat: null,
            revision: '1',
            updated_at: Date.now() / 1000
          }
        })

      // Connections (App connectors & local MCP servers)
      case 'connectors.catalog':
        return reply({ connectors: CLEANROOM_CONNECTOR_CATALOG })

      case 'connectors.list':
        return reply({
          available: true,
          connectors: CLEANROOM_CONNECTOR_CATALOG.map(c => ({
            connector: c.slug,
            enabled: false,
            connected: false,
            connection_status: null,
            status_reason: null,
            gateway_disabled_tools: []
          }))
        })

      case 'connectors.accounts':
        return reply({ accounts: [] })

      case 'connectors.policy.get':
        return reply({ layers: [], effective: { mode: 'unrestricted' } })

      case 'connectors.tools':
        return reply({ tools: [] })

      case 'mcp.servers.list':
        return reply({ servers: CLEANROOM_MCP_SERVERS })

      case 'mcp.servers.status':
        return reply({
          servers: CLEANROOM_MCP_SERVERS.map(s => ({
            name: s.name,
            transport: s.transport,
            tools: 6,
            connected: s.enabled,
            disabled: !s.enabled,
            status: s.enabled ? 'connected' : 'disabled',
            source: s.source,
            plugin: s.plugin,
            needs_auth: false
          })),
          checked_at: Date.now() / 1000
        })

      case 'mcp.servers.test':
        return reply({ ok: true, tools: [] })

      // Pets / Appearance settings
      case 'pet.gallery':
        return reply({ enabled: false, active: '', pets: [] })

      case 'pet.info':
        return reply({ enabled: false, active: '', pets: [] })

      case 'pet.thumb':
        return reply({ ok: false })

      // Jaeger Market catalog lookup
      case 'plugins.catalog.lookup': {
        const name = String(params.name || '').trim()
        const found = CLEANROOM_MARKET_PLUGINS.find(p => p.identifier === name || p.name === name)
        return reply(found ? { status: 'ok', entry: found } : { status: 'unknown' })
      }

      // Routines / Cron
      case 'cron.manage':
        return reply({ ok: true, jobs: [] })

      case 'plugins.manage':
        return fail(-32601, 'Preview mode: connect a live Jaeger Gateway to install or manage plugins.')

      case 'slash.complete':
        return reply({ commands: [] })

      case 'delegation.status':
        return reply({ paused: false, active: [], children: [], max_depth: 2 })

      case 'display.status':
        return reply({ running: false, available: false })

      case 'usage.summary':
      case 'session.usage':
        return reply({ lines: [], nous_lines: [], nous_route: false })

      case 'account.status':
      case 'auth.status':
        return reply({ authenticated: true, logged_in: false })

      default:
        return fail(-32601, `Cleanroom RPC method not implemented: ${method}`)
    }
  }

  private streamCleanroomTurn(
    session: CleanroomSession,
    promptText: string,
    turnId: string,
    userRowId: number,
    admissionId: string
  ) {
    const profile = getProfile(session.profile)
    const fullReply = buildSmartReply(promptText, session.model, profile)
    const tokens = fullReply.match(/\S+\s*/g) || [fullReply]
    let index = 0
    let accumulated = ''
    let cancelled = false

    const finalize = (status: 'complete' | 'interrupted') => {
      state.activeStreams.delete(session.id)
      session.running = false
      session.updated_at = Date.now()
      const finalText = accumulated || (status === 'interrupted' ? '(Stopped)' : fullReply)
      const assistantRowId = state.rowCounter++
      session.messages.push({
        role: 'assistant',
        text: finalText,
        content: finalText,
        timestamp: Date.now() / 1000,
        row_id: assistantRowId
      })
      const inTok = Math.max(180, Math.round(promptText.length * 1.4) + 920)
      const outTok = Math.max(32, Math.round(finalText.length / 3.8))
      session.input_tokens += inTok
      session.output_tokens += outTok
      session.revision += 1

      broadcastEvent(
        'message.complete',
        {
          text: finalText,
          status,
          usage: {
            calls: Math.ceil(session.messages.length / 2),
            input: session.input_tokens,
            output: session.output_tokens,
            total: session.input_tokens + session.output_tokens,
            input_tokens: session.input_tokens,
            output_tokens: session.output_tokens,
            total_tokens: session.input_tokens + session.output_tokens,
            context_tokens: session.input_tokens + session.output_tokens,
            context_limit: 262144
          },
          persisted_turn: {
            row_ids: [userRowId, assistantRowId],
            complete: status === 'complete',
            user_row_id: userRowId,
            final_assistant_row_id: assistantRowId,
            submission_id: admissionId
          }
        },
        { sessionId: session.id, profile: session.profile }
      )
      broadcastEvent('session.info', projectSessionLiveInfo(session), {
        sessionId: session.id,
        profile: session.profile
      })
      broadcastEvent('session.updated', projectSessionInfoRow(session), {
        sessionId: session.id,
        profile: session.profile
      })
    }

    let timer: number | null = null
    state.activeStreams.set(session.id, {
      cancel: () => {
        if (cancelled) {
          return
        }
        cancelled = true
        if (timer !== null) {
          window.clearTimeout(timer)
        }
        finalize('interrupted')
      }
    })

    window.setTimeout(() => {
      if (cancelled) {
        return
      }
      broadcastEvent(
        'session.title_updated',
        { session_id: session.id, title: session.title },
        { sessionId: session.id, profile: session.profile }
      )
      broadcastEvent('message.start', { turn_id: turnId }, { sessionId: session.id, profile: session.profile })

      const pump = () => {
        if (cancelled) {
          return
        }
        if (index >= tokens.length) {
          finalize('complete')
          return
        }
        const chunk = tokens.slice(index, index + 3).join('')
        const offset = accumulated.length
        accumulated += chunk
        index += 3
        broadcastEvent(
          'message.delta',
          { text: chunk, turn_id: turnId, segment: 0, offset },
          { sessionId: session.id, profile: session.profile }
        )
        timer = window.setTimeout(pump, 28)
      }

      pump()
    }, 30)
  }

  close(code = 1000, reason = '') {
    if (this.readyState === 3) {
      return
    }
    this.readyState = 3
    state.sockets.delete(this)
    const ev = new CloseEvent('close', { code, reason, wasClean: code === 1000 })
    this.onclose?.(ev)
    this.dispatchEvent(ev)
  }
}

// ---------------------------------------------------------------------------
// Mock Host Terminal WebSocket (`/api/host-terminal`)
// ---------------------------------------------------------------------------

const TERMINAL_META_PREFIX = '\u0000HERMES_TERMINAL_META:'

class MockTerminalWebSocket extends EventTarget {
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  readonly CONNECTING = 0
  readonly OPEN = 1
  readonly CLOSING = 2
  readonly CLOSED = 3

  readonly url: string
  readonly protocol = ''
  readonly extensions = ''
  readonly bufferedAmount = 0
  binaryType: BinaryType = 'blob'
  readyState = 0

  onopen: ((ev: Event) => void) | null = null
  onmessage: ((ev: MessageEvent) => void) | null = null
  onerror: ((ev: Event) => void) | null = null
  onclose: ((ev: CloseEvent) => void) | null = null

  private lineBuffer = ''
  private readonly terminalId: string

  constructor(url: string) {
    super()
    this.url = url
    const parsed = new URL(url, window.location.href)
    const action = parsed.searchParams.get('action')
    this.terminalId = parsed.searchParams.get('attach') || `term-${Date.now()}`

    window.setTimeout(() => {
      if (this.readyState !== 0) {
        return
      }
      this.readyState = 1
      const openEvent = new Event('open')
      this.onopen?.(openEvent)
      this.dispatchEvent(openEvent)

      if (action === 'close') {
        this.emit(`${TERMINAL_META_PREFIX}${JSON.stringify({ closed: true, terminalId: this.terminalId })}`)
        this.close(1000, 'closed')
        return
      }

      this.emit(
        `${TERMINAL_META_PREFIX}${JSON.stringify({
          terminalId: this.terminalId,
          cwd: DEFAULT_CWD,
          shell: '/bin/zsh'
        })}`
      )
      this.emit(
        '\x1b[1;34mJaeger Cleanroom Terminal\x1b[0m · type \x1b[32mhelp\x1b[0m, \x1b[32mls\x1b[0m, or \x1b[32mjaeger status\x1b[0m\r\n'
      )
      this.prompt()
    }, 10)
  }

  private emit(data: string) {
    if (this.readyState !== 1) {
      return
    }
    const ev = new MessageEvent('message', { data })
    this.onmessage?.(ev)
    this.dispatchEvent(ev)
  }

  private prompt() {
    this.emit('\x1b[36mjaeger@mac\x1b[0m \x1b[33mJaegerAI\x1b[0m % ')
  }

  send(data: string) {
    if (this.readyState !== 1 || typeof data !== 'string') {
      return
    }
    // Ignore terminal resize escape frames
    if (data.startsWith('\u001b[RESIZE:')) {
      return
    }

    for (const ch of data) {
      if (ch === '\r' || ch === '\n') {
        const cmd = this.lineBuffer.trim()
        this.lineBuffer = ''
        this.emit('\r\n')
        this.exec(cmd)
        this.prompt()
      } else if (ch === '\u007f' || ch === '\b') {
        if (this.lineBuffer.length > 0) {
          this.lineBuffer = this.lineBuffer.slice(0, -1)
          this.emit('\b \b')
        }
      } else if (ch >= ' ') {
        this.lineBuffer += ch
        this.emit(ch)
      }
    }
  }

  private exec(cmd: string) {
    if (!cmd) {
      return
    }
    if (cmd === 'clear') {
      this.emit('\x1b[2J\x1b[H')
      return
    }
    if (cmd === 'pwd') {
      this.emit(`${DEFAULT_CWD}\r\n`)
      return
    }
    if (cmd === 'ls') {
      this.emit('AGENTS.md  README.md  docs/  jaeger  jaeger_ai/  packages/\r\n')
      return
    }
    if (cmd === 'jaeger status') {
      this.emit('Jaeger Gateway: cleanroom-in-browser (v0.0.8)\r\nDefault Agent:  Jaeger (mistral-large-4:cloud)\r\nApproval Mode:  Smart\r\n')
      return
    }
    if (cmd === 'help') {
      this.emit('Commands: help, ls, pwd, jaeger status, clear\r\n')
      return
    }
    this.emit(`${cmd}\r\n`)
  }

  close(code = 1000, reason = '') {
    if (this.readyState === 3) {
      return
    }
    this.readyState = 3
    const ev = new CloseEvent('close', { code, reason, wasClean: code === 1000 })
    this.onclose?.(ev)
    this.dispatchEvent(ev)
  }
}

// ---------------------------------------------------------------------------
// Cleanroom REST API Router (`/api/*`)
// ---------------------------------------------------------------------------

function jsonResponse(data: unknown, status = 200): Response {
  return new Response(JSON.stringify(data), {
    status,
    headers: { 'Content-Type': 'application/json' }
  })
}

async function readJsonBody(init?: RequestInit): Promise<Record<string, unknown>> {
  if (!init?.body || typeof init.body !== 'string') {
    return {}
  }
  try {
    return JSON.parse(init.body) as Record<string, unknown>
  } catch {
    return {}
  }
}

async function handleApiRequest(url: URL, init?: RequestInit): Promise<Response> {
  const method = (init?.method || 'GET').toUpperCase()
  const path = url.pathname
  const profileParam = url.searchParams.get('profile') || 'default'
  const profile = getProfile(profileParam)

  if (gatewayChat && path === '/api/sessions/owner-backfill' && method === 'POST') {
    return jsonResponse({ ok: true, profile: 'default', stamped: 0 })
  }

  // Socket & file tickets
  if (path === '/api/webapp/socket-ticket') {
    return jsonResponse({ ticket: `jaeger-ticket-${Date.now()}` })
  }
  if (path === '/api/webapp/window-ticket' || path === '/api/files/ticket') {
    return jsonResponse({ ticket: `jaeger-file-ticket-${Date.now()}` })
  }

  // UI Preferences (machine-shared)
  if (path === '/api/ui-preferences') {
    if (method === 'PUT' || method === 'POST' || method === 'PATCH') {
      const body = await readJsonBody(init)
      const patch = (body.values || body.patch || body) as Record<string, string | null>
      for (const [k, v] of Object.entries(patch)) {
        if (typeof v === 'string' || v === null) {
          state.uiPrefs[k] = v
        }
      }
      state.uiPrefsRevision += 1
    }
    return jsonResponse({
      exists: true,
      revision: state.uiPrefsRevision,
      generation: 'jaeger-cleanroom',
      values: state.uiPrefs
    })
  }

  // Auth / status / health
  if (path === '/api/auth/me') {
    return jsonResponse({ authenticated: true, user: 'preview-user' })
  }
  if (path === '/api/health') {
    return jsonResponse({ ok: true, status: 'ok', version: APP_VERSION })
  }
  if (path === '/api/status') {
    return jsonResponse({
      active_sessions: state.sessions.length,
      config_file_tooling: true,
      config_path: '/workspace/.jaeger/config.yaml',
      config_version: 1,
      env_path: '/workspace/.jaeger/.env',
      fs_rename: true,
      gateway_exit_reason: null,
      gateway_health_url: `${window.location.origin}/api/health`,
      gateway_heartbeat_stale_s: null,
      gateway_pid: 4195,
      gateway_platforms: {},
      gateway_running: true,
      gateway_shared_with: state.profiles.map(p => p.name),
      gateway_state: 'running',
      gateway_updated_at: new Date().toISOString(),
      hermes_home: '/workspace/.jaeger',
      latest_config_version: 1,
      real_browser_profile: true,
      release_date: '2026-12-11',
      version: APP_VERSION
    })
  }

  // Saved gateway connections — local "This device"
  if (path === '/api/gateway-connections') {
    return jsonResponse({
      primary: 'local',
      lastUsed: 'local',
      launchMode: 'local',
      connections: [
        {
          id: 'local',
          kind: 'local',
          label: 'This device',
          url: window.location.origin,
          authMode: 'none'
        }
      ]
    })
  }

  // Profiles / Agents
  if (path === '/api/profiles') {
    if (method === 'POST') {
      const body = await readJsonBody(init)
      const rawName = String(body.name || `agent-${state.profiles.length + 1}`).trim()
      const slug = rawName.toLowerCase().replace(/[^a-z0-9_-]+/g, '-') || `agent-${state.profiles.length + 1}`
      const created: CleanroomProfile = {
        name: slug,
        display_name: String(body.display_name || rawName),
        bot_title: String(body.display_name || rawName),
        is_default: false,
        has_env: true,
        model: String(body.model || profile.model),
        provider: String(body.provider || profile.provider),
        path: `/workspace/.jaeger/profiles/${slug}`,
        skill_count: 3,
        soul: typeof body.soul === 'string' ? body.soul : `# ${rawName}\n\nSpecialized Jaeger agent.`,
        approval_mode: 'smart',
        reasoning_effort: 'medium'
      }
      state.profiles.push(created)
      return jsonResponse({ ok: true, name: created.name, path: created.path, soul_set: Boolean(body.soul) })
    }
    return jsonResponse({
      profiles: state.profiles.map(p => ({
        name: p.name,
        display_name: p.display_name,
        bot_title: p.bot_title,
        is_default: p.is_default,
        has_env: p.has_env,
        model: p.model,
        provider: p.provider,
        path: p.path,
        skill_count: p.skill_count
      }))
    })
  }

  if (path === '/api/profiles/active') {
    return jsonResponse({ profile: 'default' })
  }

  // Profile soul / rename / delete
  const soulMatch = path.match(/^\/api\/profiles\/([^/]+)\/soul$/)
  if (soulMatch) {
    const target = getProfile(decodeURIComponent(soulMatch[1]))
    if (method === 'PUT') {
      const body = await readJsonBody(init)
      target.soul = String(body.content ?? '')
      return jsonResponse({ ok: true })
    }
    return jsonResponse({ content: target.soul, exists: true })
  }

  const profileDetailMatch = path.match(/^\/api\/profiles\/([^/]+)$/)
  if (profileDetailMatch && !['sessions', 'active', 'import'].includes(profileDetailMatch[1])) {
    const targetName = decodeURIComponent(profileDetailMatch[1])
    if (method === 'PATCH') {
      const body = await readJsonBody(init)
      const target = getProfile(targetName)
      const next = String(body.new_name || target.display_name).trim()
      target.display_name = next
      return jsonResponse({ ok: true, name: target.name, path: target.path })
    }
    if (method === 'DELETE') {
      state.profiles = state.profiles.filter(p => p.name !== targetName || p.is_default)
      return jsonResponse({ ok: true, path: `/workspace/.jaeger/profiles/${targetName}` })
    }
  }

  // Sessions
  if (path === '/api/profiles/sessions' || path === '/api/profiles/sessions/sidebar' || path === '/api/sessions') {
    if (gatewayChat) {
      const result = await gatewayChat.request('session.list', {})
      const sessions = (result.sessions ?? []).map(handle => projectSessionInfoRow(projectGatewaySession(handle)))
      return jsonResponse({ sessions, total: sessions.length, limit: 100, offset: 0, profile_totals: { default: sessions.length } })
    }
    const filterProfile = url.searchParams.get('profile')
    const rows = state.sessions
      .filter(s => !filterProfile || filterProfile === 'all' || s.profile === filterProfile)
      .map(projectSessionInfoRow)
    const profileTotals: Record<string, number> = {}
    for (const p of state.profiles) {
      profileTotals[p.name] = state.sessions.filter(s => s.profile === p.name).length
    }
    return jsonResponse({
      sessions: rows,
      total: rows.length,
      limit: 50,
      offset: 0,
      profile_totals: profileTotals
    })
  }

  if (path === '/api/profiles/sessions/pull-requests') {
    return jsonResponse({ pull_requests: {} })
  }

  const sessionMsgsMatch = path.match(/^\/api\/sessions\/([^/]+)\/messages/)
  if (sessionMsgsMatch) {
    const sid = decodeURIComponent(sessionMsgsMatch[1])
    if (gatewayChat) {
      const snapshot = await gatewayChat.request('session.resume', { session_id: sid })
      const session = projectGatewaySession(snapshot.handle, snapshot)
      return jsonResponse({ session_id: sid, messages: session.messages, total: session.messages.length, has_more: false })
    }
    const s = state.sessions.find(item => item.id === sid)
    return jsonResponse({
      session_id: sid,
      messages: s ? s.messages : [],
      total: s ? s.messages.length : 0,
      has_more: false
    })
  }

  const sessionOneMatch = path.match(/^\/api\/sessions\/([^/]+)$/)
  if (sessionOneMatch) {
    const sid = decodeURIComponent(sessionOneMatch[1])
    if (gatewayChat) {
      if (method === 'DELETE') return jsonResponse({ error: 'Deleting Gateway chats is unavailable in this integration.' }, 501)
      const snapshot = await gatewayChat.request('session.resume', { session_id: sid })
      return jsonResponse(projectSessionInfoRow(projectGatewaySession(snapshot.handle, snapshot)))
    }
    if (method === 'DELETE') {
      state.sessions = state.sessions.filter(s => s.id !== sid)
      return jsonResponse({ ok: true })
    }
    const s = state.sessions.find(item => item.id === sid)
    return jsonResponse(s ? projectSessionInfoRow(s) : { id: sid, messages: [] })
  }

  // Models & Providers
  if (path === '/api/model/options') {
    return jsonResponse(buildModelOptions(profileParam))
  }
  if (path === '/api/model/info') {
    return jsonResponse({
      model: profile.model,
      provider: profile.provider,
      auto_context_length: 262144,
      config_context_length: 262144,
      effective_context_length: 262144,
      capabilities: { fast: false, reasoning: true, reasoning_efforts: ['low', 'medium', 'high'], context_window: 262144 }
    })
  }
  if (path === '/api/model/set' && method === 'POST') {
    const body = await readJsonBody(init)
    if (typeof body.model === 'string') {
      profile.model = body.model
    }
    if (typeof body.provider === 'string') {
      profile.provider = body.provider
    }
    return jsonResponse({ ok: true, model: profile.model, provider: profile.provider })
  }
  if (path === '/api/model/recommended-default') {
    return jsonResponse({ model: 'mistral-large-4', provider: 'ollama-cloud' })
  }
  if (path === '/api/model/auxiliary') {
    return jsonResponse({ tasks: [] })
  }
  if (path === '/api/model/moa') {
    return jsonResponse({ enabled: false, presets: [] })
  }
  if (path === '/api/providers/custom-endpoints') {
    return jsonResponse({ endpoints: [] })
  }
  if (path === '/api/providers/oauth') {
    return jsonResponse({ providers: [] })
  }

  // Local models ("Run locally · free, private / Qwen4 35B-A3B fits this machine · 30.7 GB download / Set up")
  if (path === '/api/local-models/status') {
    return jsonResponse({
      enabled: true,
      tag: 'v0.8.5',
      configured_tag: 'v0.8.5',
      update_available: false,
      runtime_installed: false,
      runtime_backend: 'mlx',
      server_running: false,
      server_base_url: null,
      active_model_id: null,
      loaded_models: {},
      loading: {},
      placement: {},
      models: [],
      models_dir: '/workspace/.jaeger/models'
    })
  }
  if (path === '/api/local-models/hardware') {
    return jsonResponse({
      uma: true,
      vram_total_bytes: 32 * 1024 ** 3,
      vram_usable_bytes: 24 * 1024 ** 3,
      ram_total_bytes: 32 * 1024 ** 3,
      ram_available_bytes: 21 * 1024 ** 3,
      vram_label: '32 GB Unified Memory',
      gpu_name: 'Apple Silicon',
      gpu_util_percent: 4,
      vram_used_bytes: 2.1 * 1024 ** 3
    })
  }
  if (path === '/api/local-models/catalog') {
    return jsonResponse({
      models: [
        {
          id: 'qwen4-35b-a3b',
          display_name: 'Qwen4 35B-A3B',
          description: 'MoE reasoning & coding model with 3.8B active parameters per token.',
          size_bytes: Math.round(30.7 * 1024 ** 3),
          size_label: '30.7 GB',
          native_context: 131072,
          native_context_label: '128K',
          recommended: true,
          recommended_reason: 'product-default',
          downloaded: false,
          mtp: true,
          vision: false,
          fits: true,
          fit_summary: 'Fits in 32 GB Apple Silicon unified memory with SSD N-gram offload'
        }
      ]
    })
  }
  if (path === '/api/local-models/jobs') {
    return jsonResponse({ jobs: [] })
  }

  // Config & Env
  if (path === '/api/config') {
    if (method === 'PUT' || method === 'PATCH') {
      const body = await readJsonBody(init)
      const vals = (body.values || body) as Record<string, unknown>
      if (typeof vals['approvals.mode'] === 'string') {
        const m = vals['approvals.mode'] as 'manual' | 'smart' | 'off'
        profile.approval_mode = m
      }
      return jsonResponse({ ok: true })
    }
    return jsonResponse({
      model: { default: profile.model, provider: profile.provider },
      approvals: { mode: profile.approval_mode },
      reasoning: { effort: profile.reasoning_effort },
      display: { language: 'en', in_app_tips: false, in_app_tours: false }
    })
  }
  if (path === '/api/config/defaults') {
    return jsonResponse({})
  }
  if (path === '/api/config/issues') {
    return jsonResponse({ issues: [] })
  }
  if (path === '/api/config/schema') {
    return jsonResponse({ category_order: [], fields: {} })
  }
  if (path === '/api/env') {
    return jsonResponse({})
  }

  // Filesystem (`/api/fs/*`)
  if (path === '/api/fs/default-cwd') {
    return jsonResponse({ cwd: DEFAULT_CWD })
  }
  if (path === '/api/fs/list') {
    const dir = (url.searchParams.get('path') || DEFAULT_CWD).replace(/\/+$/, '')
    const entries = MOCK_FS_TREE[dir] || []
    return jsonResponse({
      path: dir,
      entries: entries.map(e => ({
        name: e.name,
        path: e.path,
        is_dir: e.isDir,
        isDirectory: e.isDir,
        type: e.isDir ? 'directory' : 'file',
        size: e.size,
        mtime: e.mtime
      }))
    })
  }
  if (path === '/api/fs/read-text') {
    const filePath = url.searchParams.get('path') || ''
    const content = MOCK_FS_FILES[filePath] ?? `// Cleanroom preview of ${filePath}\n`
    return jsonResponse({ path: filePath, content, text: content, encoding: 'utf-8', truncated: false })
  }
  if (path === '/api/fs/stat') {
    const target = url.searchParams.get('path') || DEFAULT_CWD
    const isDir = target in MOCK_FS_TREE
    return jsonResponse({ exists: true, is_dir: isDir, isDirectory: isDir, path: target, size: 1024 })
  }

  // Git review (`/api/git/*`)
  if (path === '/api/git/status') {
    return jsonResponse({
      is_repo: true,
      branch: 'dev-0.0.8',
      repo_root: DEFAULT_CWD,
      dirty: false,
      staged: [],
      unstaged: [],
      untracked: [],
      files: []
    })
  }
  if (path === '/api/git/branches' || path === '/api/git/base-branches') {
    return jsonResponse({ current: 'dev-0.0.8', branches: ['dev-0.0.8', 'main'] })
  }
  if (path === '/api/git/worktrees') {
    return jsonResponse({ worktrees: [{ path: DEFAULT_CWD, branch: 'dev-0.0.8', is_main: true }] })
  }
  if (path === '/api/git/review/diff') {
    return jsonResponse({ diff: '', files: [] })
  }
  if (path === '/api/git/review/rev-parse') {
    return jsonResponse({
      ok: true,
      ref: url.searchParams.get('ref') || 'HEAD',
      sha: '0000000000000000000000000000000000000000',
      branch: 'dev-0.0.8'
    })
  }
  if (path === '/api/git/github-pr') {
    return jsonResponse({ pr: null })
  }

  // Jaeger Market curated plugins & skills catalogs
  if (path === '/api/catalog/plugins.json') {
    return jsonResponse(CLEANROOM_MARKET_PLUGINS)
  }
  if (path === '/api/catalog/skills.json') {
    return jsonResponse(CLEANROOM_MARKET_SKILLS)
  }

  // Projects, Skills, Toolsets, Cron, MCP, Memory, Plugins
  if (path.startsWith('/api/projects')) {
    return jsonResponse({ projects: [], active_id: null })
  }
  if (path === '/api/skills') {
    return jsonResponse([
      { name: 'codebase-research', category: 'Engineering', description: 'Explore and map modular packages.', enabled: true, provenance: 'bundled' },
      { name: 'ui-design-craft', category: 'Design', description: 'Design engineering and visual verification.', enabled: true, provenance: 'bundled' },
      { name: 'local-mlx-models', category: 'Models', description: 'Manage local Apple Silicon models via oMLX.', enabled: true, provenance: 'bundled' }
    ])
  }
  if (path === '/api/tools/toolsets') {
    return jsonResponse([])
  }
  if (path === '/api/tools/terminal/backends') {
    return jsonResponse({
      backends: [{ name: 'local', label: 'Local shell', active: true, status: 'ready' }]
    })
  }
  if (path === '/api/tools/terminal/backend') {
    return jsonResponse({ backend: 'local', status: 'ready' })
  }
  if (path === '/api/cron/jobs') {
    return jsonResponse([])
  }
  if (path === '/api/mcp/servers') {
    return jsonResponse({ servers: [] })
  }
  if (path === '/api/messaging/platforms') {
    return jsonResponse({ platforms: [] })
  }
  if (path === '/api/skills/hub/official') {
    return jsonResponse({ skills: [] })
  }
  if (path === '/api/skills/hub/sources') {
    return jsonResponse({ sources: [], installed: {} })
  }
  if (path === '/api/skills/hub/updates') {
    return jsonResponse({ updates: [] })
  }
  if (
    path === '/api/skills/hub/install' ||
    path === '/api/skills/hub/uninstall' ||
    path === '/api/skills/hub/update'
  ) {
    return jsonResponse(
      { ok: false, error: 'Preview mode: connect a live Jaeger Gateway to install or manage skills.' },
      501
    )
  }
  if (path === '/api/actions/active') {
    return jsonResponse({ actions: [] })
  }
  if (path === '/api/usage' || path === '/api/usage/summary' || path === '/api/analytics/usage') {
    return jsonResponse({
      days: 30,
      total_tokens: 0,
      input_tokens: 0,
      output_tokens: 0,
      total_cost_usd: 0,
      sessions: 0,
      by_model: [],
      by_agent: [],
      by_skill: [],
      daily: []
    })
  }
  if (path === '/api/memory') {
    return jsonResponse({
      active: '',
      providers: [],
      builtin_files: { memory: 2048, user: 1024 }
    })
  }
  if (path === '/api/curator') {
    return jsonResponse({
      enabled: false,
      paused: false,
      interval_hours: 24,
      last_run_at: null,
      min_idle_hours: 4,
      stale_after_days: 30,
      archive_after_days: 90
    })
  }
  if (path === '/api/webhooks') {
    return jsonResponse({ webhooks: [] })
  }
  if (path === '/api/cloud/machines') {
    return jsonResponse({ machines: [] })
  }
  if (path === '/api/desktop-plugins/root' || path === '/api/desktop-plugins/reconcile') {
    return jsonResponse({ plugins: [], root: '' })
  }
  if (path === '/api/hermes/update' || path === '/api/hermes/update/active-work') {
    return jsonResponse({ update_available: false, current_version: APP_VERSION, latest_version: APP_VERSION, units: [] })
  }
  if (path === '/api/audio/voice-config') {
    return jsonResponse({ enabled: false, stt_provider: 'browser', tts_provider: 'browser' })
  }
  if (path === '/api/audio/voice-live/status') {
    return jsonResponse({ available: false, active: false })
  }
  if (path === '/api/logs' || path === '/api/gateway/logs') {
    return jsonResponse({ lines: [] })
  }
  if (path === '/api/tools/browser/profiles') {
    return jsonResponse({ profiles: [] })
  }

  // Fail explicitly for unimplemented cleanroom routes instead of silently returning { ok: true }.
  return jsonResponse({ error: `Cleanroom API route not implemented: ${method} ${path}`, path }, 404)
}

// ---------------------------------------------------------------------------
// Installer (runs before bootRenderer in src/entry.ts)
// ---------------------------------------------------------------------------

let installed = false

export function installJaegerCleanroomServer(connectGatewayChat = false): void {
  if (installed || typeof window === 'undefined') {
    return
  }
  installed = true
  if (connectGatewayChat) {
    gatewayChat = new JaegerGatewayChat(window.WebSocket, handleChatGatewayEvent)
  }

  // 1. Seed browser-hosted globals so Hermes's official browser bridge installs cleanly
  const win = window as Window & {
    __JAEGER_AUTH_REQUIRED__?: boolean
    __JAEGER_UI_SURFACE__?: string
    __JAEGER_DASHBOARD_PROFILE__?: string
    __JAEGER_BASE_PATH__?: string
  }
  win.__JAEGER_AUTH_REQUIRED__ = true
  win.__JAEGER_UI_SURFACE__ = 'webapp'
  win.__JAEGER_DASHBOARD_PROFILE__ = 'default'
  win.__JAEGER_BASE_PATH__ = ''
  ;(win as Window & { __JAEGER_CLEANROOM__?: boolean }).__JAEGER_CLEANROOM__ = true

  // 2. Seed fresh-setup defaults once (skipping first-run modal splash & Nous telemetry nag,
  //    keeping "Welcome to Jaeger" landing moment & open Portal status bar).
  try {
    if (!window.localStorage.getItem('hermes.desktop.guidance.v1')) {
      window.localStorage.setItem(
        'hermes.desktop.guidance.v1',
        JSON.stringify({
          renameSplash: 'not_applicable',
          firstTimeSplash: 'seen',
          usageStatsOffer: 'cleared',
          developerViewOffer: 'accepted'
        })
      )
    }
    if (!window.localStorage.getItem('hermes-desktop-onboarded-v1')) {
      window.localStorage.setItem('hermes-desktop-onboarded-v1', '1')
    }
    if (!window.localStorage.getItem('hermes.desktop.agentShell.v1')) {
      window.localStorage.setItem('hermes.desktop.agentShell.v1', 'true')
    }
    if (!window.localStorage.getItem('hermes.desktop.portalStatusBar.v1')) {
      window.localStorage.setItem('hermes.desktop.portalStatusBar.v1', 'true')
    }
  } catch {
    // ignore storage errors
  }

  // 3. Intercept same-origin `/api/*` fetch calls (pass through all static assets)
  const nativeFetch = window.fetch.bind(window)
  window.fetch = async (input: RequestInfo | URL, init?: RequestInit): Promise<Response> => {
    const rawUrl = typeof input === 'string' ? input : input instanceof URL ? input.href : input.url
    try {
      const parsed = new URL(rawUrl, window.location.href)
      if (parsed.origin === window.location.origin && parsed.pathname.startsWith('/api/')) {
        return handleApiRequest(parsed, init).catch(error =>
          jsonResponse({ error: error instanceof Error ? error.message : String(error) }, 502)
        )
      }
    } catch {
      // fall through to native fetch
    }
    return nativeFetch(input, init)
  }

  // 4. Intercept same-origin `/api/ws` and `/api/host-terminal` WebSockets
  const NativeWebSocket = window.WebSocket
  const CleanroomWebSocket = function (this: unknown, url: string | URL, protocols?: string | string[]) {
    const raw = typeof url === 'string' ? url : url.href
    try {
      const parsed = new URL(raw, window.location.href)
      if (parsed.pathname.endsWith('/api/ws')) {
        return new MockGatewayWebSocket(raw, protocols) as unknown as WebSocket
      }
      if (parsed.pathname.endsWith('/api/host-terminal')) {
        return new MockTerminalWebSocket(raw) as unknown as WebSocket
      }
    } catch {
      // fall through
    }
    return protocols !== undefined ? new NativeWebSocket(url, protocols) : new NativeWebSocket(url)
  } as unknown as typeof WebSocket

  Object.defineProperties(CleanroomWebSocket, {
    CONNECTING: { value: 0 },
    OPEN: { value: 1 },
    CLOSING: { value: 2 },
    CLOSED: { value: 3 }
  })
  CleanroomWebSocket.prototype = NativeWebSocket.prototype
  window.WebSocket = CleanroomWebSocket
}
