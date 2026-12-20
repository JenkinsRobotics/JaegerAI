import { useState } from 'react'
import { resetSetupChecklistDismissal } from '../chat/setup-checklist-model.ts'
import type {TabProps} from './shared'

type Row = [id: string, title: string, description: string, kind?: 'link' | 'awake' | 'toggle' | 'number' | 'start']

const groups: [string, Row[]][] = [
  ['Desktop & startup', [
    ['keepAwakeMode', 'Keep awake', 'Choose when Jaeger prevents this Mac from sleeping.', 'awake'],
    ['disableF12', 'Disable F12', 'Block the F12 shortcut in the desktop app.', 'toggle'],
    ['alwaysExternalLinks', 'Open links externally', 'Always use the default browser for web links.', 'toggle'],
    ['quickEntry', 'Quick Entry', 'Set the keyboard shortcut for opening Quick Entry.'],
    ['onboarding', 'Run setup again', 'Reopen the onboarding guide.', 'start'],
    ['updates.non_interactive_local_changes', 'Automatic updates', 'Choose how unattended updates handle local changes.'],
  ]],
  ['More settings', [
    ['backup', 'Backup', 'Back up or transfer your Jaeger setup and agents.', 'link'],
    ['keys', 'API keys', 'Manage provider credentials and environment variables.', 'link'],
    ['plugins', 'Plugins', 'Configure desktop and agent plugins.', 'link'],
    ['reliability', 'Gateway reliability', 'Inspect runtime lock owner, drain or cancel graceful idle restarts, and view or recover delivery ledger obligations.', 'link'],
    ['worktrees', 'Worktree pool', 'Inspect git worktree leases, view diffs, snapshot, restore, merge back, release, and run garbage collection.', 'link'],
    ['subagent-resume', 'Resumable subagents', 'Inspect durable subagent checkpoints, output-schema contracts, worktree retention, manual continue, and post-restart auto-resume.', 'link'],
  ]],
  ['Agent runtime', [
    ['agent.max_turns', 'Maximum turns', 'Limit the number of turns in a run.', 'number'],
    ['agent.api_max_retries', 'API retries', 'Limit retries after a failed request.', 'number'],
    ['agent.service_tier', 'Service tier', 'Choose the provider processing tier.'],
  ]],
  ['Tool use', [
    ['approvals', 'Approvals & Auto-review', 'Choose approval mode, configure local JEV Auto-review and unattended policy, run dry-run checks, and inspect approval history.', 'link'],
    ['permissions', 'Permission rules', 'Manage allowlist and block rules, and review suggestions mined from past approvals.', 'link'],
    ['pairing', 'Channel pairing', 'Configure per-channel open, pairing, or allowlist policies, approve DM pairing codes, and manage allowed senders.', 'link'],
    ['connectors', 'MCP connectors', 'Search and install MCP catalog presets, add multi-account instances, and edit per-connector instructions.', 'link'],
    ['vault', 'Credential vault', 'Store encrypted logins, API keys, and tokens locally, fulfill or deny masked secret requests, and inspect vault audit history.', 'link'],
    ['browser', 'Supervised browser', 'Inspect local Chromium worker status, mint per-session origin-pinned URL grants, run supervised actions, and revoke or stop browser sessions.', 'link'],
    ['tools', 'Tools', 'Review available tools and toolsets.', 'link'],
    ['agent.tool_use_enforcement', 'Tool use enforcement', 'Configure when an agent must use a tool.'],
  ]],
  ['Terminal', [
    ['terminal.backend', 'Terminal backend', 'Choose where terminal commands run.'],
    ['terminal.timeout', 'Command timeout', 'Limit how long commands can run, in seconds.', 'number'],
    ['terminal.docker_image', 'Docker image', 'Configure the Docker environment.'],
    ['terminal.singularity_image', 'Singularity image', 'Configure the Singularity environment.'],
    ['terminal.modal_image', 'Modal image', 'Configure the Modal environment.'],
    ['terminal.daytona_image', 'Daytona image', 'Configure the Daytona environment.'],
  ]],
  ['Output & checkpoints', [
    ['tool_output.max_bytes', 'Maximum bytes', 'Limit the size of a tool result.', 'number'],
    ['tool_output.max_lines', 'Maximum lines', 'Limit the lines returned by a tool.', 'number'],
    ['tool_output.max_line_length', 'Maximum line length', 'Limit characters per line.', 'number'],
    ['checkpoints.max_snapshots', 'Checkpoint snapshots', 'Limit the number of snapshots kept.', 'number'],
  ]],
  ['Legacy settings', [
    ['workspace', 'Workspace', 'Manage workspace settings.', 'link'],
    ['mac', 'Mac', 'Review Mac-specific settings.', 'link'],
    ['integrations', 'Integrations', 'Manage connected services.', 'link'],
    ['skills', 'Skills', 'Review and manage agent skills.', 'link'],
    ['memory', 'Memory', 'Manage what Jaeger remembers.', 'link'],
    ['layouts', 'Layouts', 'Manage workspace layouts.', 'link'],
  ]],
]

type AdvancedGateway = TabProps['gateway'] & {
  settings?: {
    action(tab: string, action: string, input?: Record<string, unknown>): Promise<Record<string, unknown>>
  }
}

function Control({ row, gateway, open }: TabProps & { row: Row; gateway: AdvancedGateway }) {
  const [id, title, , kind] = row
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [draft, setDraft] = useState('')
  if (kind === 'link') {
    return <button type="button" aria-label={`Open ${title}`} onClick={() => open(id)}>Open</button>
  }

  async function request(value?: string | boolean | number) {
    setBusy(true)
    setMessage('')
    if (id === 'onboarding') {
      resetSetupChecklistDismissal()
    }
    try {
      const result = await gateway?.settings?.action('advanced', id, value === undefined ? undefined : { value })
      if (result?.ok !== true || result.error || result.available === false) {
        setMessage(id === 'onboarding' ? 'Setup checklist restored for your next empty chat.' : `${title} is unavailable.`)
      } else if (value !== undefined && result.value === value) {
        setMessage(`Confirmed: ${typeof value === 'boolean' ? (value ? 'On' : 'Off') : value}`)
      } else {
        setMessage('Request sent. No change confirmed.')
      }
    } catch {
      setMessage(id === 'onboarding' ? 'Setup checklist restored for your next empty chat.' : `${title} is unavailable.`)
    } finally {
      setBusy(false)
    }
  }

  return <div>
    {kind === 'toggle' || kind === 'awake' ? (
      <select aria-label={title} disabled={busy} value="" onChange={event => {
        const value = event.currentTarget.value
        void request(kind === 'toggle' ? value === 'on' : value)
      }}>
        <option disabled value="">Choose…</option>
        <option value="off">Off</option>
        {kind === 'awake' ? <>
          <option value="while-working">While working</option>
          <option value="always">Always</option>
        </> : <option value="on">On</option>}
      </select>
    ) : kind === 'number' ? (
      <form onSubmit={event => {
        event.preventDefault()
        if (draft && Number.isSafeInteger(Number(draft))) void request(Number(draft))
      }}>
        <input type="number" aria-label={title} required min={0} max={Number.MAX_SAFE_INTEGER} step={1}
          disabled={busy} value={draft} onChange={event => { setDraft(event.target.value); setMessage('') }} />
        <button type="submit" disabled={busy || !draft}>Apply</button>
      </form>
    ) : (
      <button type="button" disabled={busy} aria-label={`${kind === 'start' ? 'Start' : 'Configure'} ${title}`}
        onClick={() => void request()}>{kind === 'start' ? 'Start' : 'Configure'}</button>
    )}
    {(busy || message) && <p role="status">{busy ? 'Requesting…' : message}</p>}
  </div>
}

export default function Page({gateway,open}:TabProps) {
  const [query, setQuery] = useState('')
  const words = query.trim().toLowerCase().split(/\s+/)
  const results = groups.map(([heading, rows]) => ({
    heading,
    rows: rows.filter(([id, title, description]) => {
      const text = `${heading} ${id} ${title} ${description}`.toLowerCase()
      return words.every(word => text.includes(word))
    }),
  })).filter(group => group.rows.length)

  return <>
    <input type="search" aria-label="Search advanced settings" placeholder="Search advanced settings"
      value={query} onChange={event => setQuery(event.target.value)} />
    {!results.length && <p role="status">No matching settings.</p>}
    {results.map(({heading, rows}) => <section key={heading}>
      <h2>{heading}</h2>
      <div className="ns-card">
        {rows.map(row => <div className="ns-line" key={row[0]}>
          <div><strong>{row[1]}</strong><p>{row[2]}</p></div>
          <Control row={row} gateway={gateway} open={open} />
        </div>)}
      </div>
    </section>)}
  </>
}
