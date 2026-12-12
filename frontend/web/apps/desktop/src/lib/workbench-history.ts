import { type Fields, WorkbenchRequestError } from './workbench-backend'
import type { WorkbenchChat } from './workbench-chat'
import { messageRows, sessionRow } from './workbench-sessions'

type Row = ReturnType<typeof sessionRow>

function sessionTotals(rows: Row[]) {
  const counts = new Map<string, number>()
  for (const row of rows) counts.set(row.profile, (counts.get(row.profile) || 0) + 1)
  return Object.fromEntries(counts)
}

function positive(value: string | null, fallback: number) {
  const n = Number(value)
  return Number.isSafeInteger(n) && n > 0 ? n : fallback
}

async function list(chat: WorkbenchChat, query: URLSearchParams, sidebar: boolean) {
  const profile = query.get(sidebar ? 'recents_profile' : 'profile')
  const exclude = new Set(query.get(sidebar ? 'recents_exclude' : 'exclude_sources')?.split(','))
  const source = query.get('source')
  const minimum = positive(query.get('min_messages'), 0)
  const archived = query.get('archived') || (query.get('include_archived') === 'true' ? 'include' : 'exclude')
  const all = await chat.list(archived === 'include' || archived === 'only')
  const filtered = all.filter(row => (archived !== 'only' || row.archived) && row.message_count >= minimum &&
    !exclude.has(row.source) && (!source || row.source === source))
  const scoped = filtered.filter(row => !profile || profile === 'all' || row.profile === profile)
  if (query.get('order') === 'created') scoped.sort((a, b) => b.started_at - a.started_at)
  const limit = positive(query.get(sidebar ? 'recents_limit' : 'limit'), 100)
  const offset = positive(query.get('offset'), 0)
  const sessions = scoped.slice(offset, offset + limit)
  if (sidebar) sessions.push(...scoped.slice(offset + limit).filter(row => row.pinned))
  const page = { sessions, total: scoped.length, limit, offset, profile_totals: sessionTotals(filtered) }
  if (!sidebar) return page
  const remaining = scoped.slice(limit).filter(row => !row.pinned)
  return {
    recents: { ...page, profiles_truncated: Object.fromEntries(remaining.map(row => [row.profile, true])) },
    cron: { sessions: [], total: 0 }, messaging: { sessions: [], total: 0 }
  }
}

async function messages(chat: WorkbenchChat, sid: string, query: URLSearchParams, part: string) {
  const order = query.get('order') === 'oldest' ? 'oldest' : 'latest'
  const single = /^messages\/(\d+)$/.exec(part)
  const around = single ? Number(single[1]) : part === 'messages/around' ? Number(query.get('row_id')) : undefined
  const before = query.has('before_cursor') ? Number(query.get('before_cursor')) : undefined
  const limit = single ? 1 : Math.min(500, positive(query.get('limit'), 200))
  const offset = positive(query.get('offset'), 0)
  const page = await chat.gateway.request('session.history', {
    session_id: sid, order, offset, limit, before_id: before, around_id: around
  })
  const rows = messageRows(page.messages)
  if (single) return { session_id: sid, message: rows[0] }
  const more = order === 'latest' ? page.has_older : page.has_newer
  const cursor = order === 'latest' && more && rows.length ? String(rows[0].row_id) : null
  return {
    session_id: sid, messages: rows, total: page.total, has_more: more,
    pagination: {
      limit, offset: page.offset, order, returned: rows.length, has_more: more, next_cursor: cursor,
      has_older: page.has_older, has_newer: page.has_newer
    }
  }
}

async function timeline(chat: WorkbenchChat, sid: string, query: URLSearchParams) {
  const after = positive(query.get('after_row_id'), 0)
  const limit = Math.min(500, positive(query.get('limit'), 500))
  const entries: { row_id: number; preview: string; timestamp: number }[] = []
  let offset = 0
  while (entries.length <= limit) {
    const page = await chat.gateway.request('session.history', { session_id: sid, order: 'oldest', offset, limit: 500 })
    for (const row of page.messages) {
      if (row.role === 'user' && row.id > after) {
        entries.push({ row_id: row.id, preview: row.content.slice(0, 180), timestamp: row.created_at })
      }
    }
    if (!page.has_newer || !page.messages.length) break
    offset += page.messages.length
  }
  const result = entries.slice(0, limit)
  return { entries: result, pagination: { has_more: entries.length > limit, next_cursor: result.at(-1)?.row_id ?? null } }
}

export async function historyRequest(chat: WorkbenchChat, path: string, query: URLSearchParams, method: string, body: Fields) {
  if (method === 'GET') {
    if (path === '/api/profiles/sessions/sidebar') return list(chat, query, true)
    if (path === '/api/profiles/sessions' || path === '/api/sessions') return list(chat, query, false)
    if (path === '/api/sessions/search') {
      const term = query.get('q')?.trim()
      const profile = query.get('profile')
      const hits = term ? await chat.list(true, term) : []
      return { results: hits.filter(row => !profile || profile === 'all' || row.profile === profile).map(row => ({
        session_id: row.id, profile: row.profile, title: row.title, model: row.model, source: row.source,
        archived: row.archived, role: null, snippet: row.title, session_started: row.started_at, last_active: row.updated_at
      })) }
    }
  }
  const match = path.match(/^\/api\/sessions\/([^/]+)(?:\/(mutation-snapshot|timeline|messages(?:\/(?:around|\d+))?))?$/)
  if (!match) return undefined
  const sid = decodeURIComponent(match[1])
  const part = match[2]
  if (method === 'GET') {
    if (part === 'timeline') return timeline(chat, sid, query)
    if (part?.startsWith('messages')) return messages(chat, sid, query, part)
    const { handle } = await chat.gateway.request('session.resume', { session_id: sid, include_messages: false, subscribe: false })
    if (part === 'mutation-snapshot') {
      return { session_id: sid, exists: true, runtime_revision: handle.revision, runtime_generation: handle.execution_generation }
    }
    return sessionRow(handle)
  }
  if (part) return undefined
  if (method === 'PATCH') {
    if (!['title', 'pinned', 'unread', 'archived'].some(key => key in body)) {
      throw new WorkbenchRequestError('Unsupported conversation edit.', 400)
    }
    return chat.rpc('session.mutate', { ...body, session_id: sid })
  }
  if (method === 'DELETE') {
    return chat.rpc('session.delete', {
      session_id: sid, keep_pinned: query.get('keep_pinned') === 'true',
      expected_revision: query.has('expected_revision') ? Number(query.get('expected_revision')) : undefined,
      expected_generation: query.has('expected_generation') ? Number(query.get('expected_generation')) : undefined
    })
  }
}
