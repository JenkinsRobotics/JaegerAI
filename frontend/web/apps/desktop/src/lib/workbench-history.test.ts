// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from 'vitest'

import * as client from '@/api/client'
import {
  deleteSession, getAllSessionMessages, getSessionMessages, listAllProfileSessions, renameSession, searchSessions,
  setSessionArchived, setSessionPinnedRemote
} from '@/api/sessions'

import type { GatewayApi } from './workbench-backend'
import { WorkbenchChat } from './workbench-chat'
import { WorkbenchHttp } from './workbench-http'

afterEach(() => {
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
})

function history() {
  const api = vi.fn() as GatewayApi
  const chat = new WorkbenchChat(WebSocket, api, vi.fn(), vi.fn())
  const http = new WorkbenchHttp(api, chat)
  const rows = Array.from({ length: 307 }, (_, i) => ({
    session_id: String(i), title: 'Topic ' + i, revision: 1, execution_generation: 0, archived: false,
    pinned: false, message_count: 503, updated_at: 1000 - i
  }))
  const messages = Array.from({ length: 503 }, (_, i) => ({ id: i + 1, role: 'user', content: 'line ' + i, created_at: i }))
  const rpc = vi.spyOn(chat.gateway, 'request').mockImplementation(async (method, params: any) => {
    const { session_id, offset = 0, limit, search } = params
    const handle = rows.find(row => row.session_id === session_id)!
    if (method === 'session.list') {
      const all = rows.filter(row => (params.include_archived || !row.archived) && (!search || row.title.includes(search)))
      return { sessions: all.slice(offset, offset + limit), next_offset: offset + limit < all.length ? offset + limit : null }
    }
    if (method === 'session.history') {
      const end = params.order === 'oldest' ? Math.min(offset + limit, 503) : (params.before_id ?? 504) - 1
      const start = params.order === 'oldest' ? offset : Math.max(0, end - limit)
      return { session_id, messages: messages.slice(start, end), offset: start, total: 503,
        has_older: start > 0, has_newer: end < 503 }
    }
    if (method === 'session.resume') return { handle, latest_seq: 0 }
    expect(params.expected_revision).toBe(handle.revision)
    expect(params.expected_generation).toBe(0)
    if (method === 'session.delete') {
      rows.splice(rows.indexOf(handle), 1)
      return { ok: true, deleted: session_id }
    }
    if (method === 'session.mutate') {
      Object.assign(handle, Object.fromEntries(Object.entries(params).filter(([, value]) => value !== undefined)))
      handle.revision++
      return { ...handle }
    }
    throw new Error(method)
  })
  vi.spyOn(client, 'hermesApi').mockImplementation(async ({ path, method, body }) => {
    const url = new URL(path, location.origin)
    const request = new Request(url, { method, ...(body ? { body: JSON.stringify(body) } : {}) })
    return (await http.handle(request, url)).json()
  })
  return { chat, rpc, rows, http }
}

describe('workbench conversation history', () => {
  it('reads every page and routes sidebar mutations and search to the original session', async () => {
    const { rpc, chat, rows } = history()
    const tail = await listAllProfileSessions(300, 0, 'exclude', 'recent', 'all', {}, 300)
    expect(tail.sessions.map(s => s.id)).toEqual(rows.slice(300).map(row => row.session_id))
    expect((await searchSessions('Topic 306')).results.map(row => row.session_id)).toEqual(['306'])
    await renameSession('306', 'Archive me')
    await setSessionPinnedRemote('306', true)
    expect(rows.at(-1)).toMatchObject({ title: 'Archive me', pinned: true })
    await setSessionArchived('306', true)
    expect((await listAllProfileSessions(500, 0, 'only')).sessions).toMatchObject([{ id: '306', pinned: false }])
    await setSessionArchived('306', false)
    expect((await listAllProfileSessions(500, 0, 'only')).sessions).toEqual([])
    await deleteSession('306')
    expect(chat.sessions.has('306')).toBe(false)
    expect((await searchSessions('Archive me')).results).toEqual([])
    expect(rpc.mock.calls.filter(([name]) => name === 'session.mutate')).toHaveLength(4)
    expect(rpc.mock.calls.filter(([name]) => name === 'session.delete')).toHaveLength(1)
  })

  it('exports every message once and uses a stable cursor to reach older rows', async () => {
    history()
    const all = await getAllSessionMessages('306')
    expect(all.messages.map(row => row.row_id)).toEqual(Array.from({ length: 503 }, (_, i) => i + 1))
    const tail = await getSessionMessages('306', null, { limit: 500, order: 'latest' })
    expect(tail.messages[0].row_id).toBe(4)
    const first = await getSessionMessages('306', null, { limit: 500, order: 'latest', beforeCursor: tail.pagination!.next_cursor! })
    expect(first.messages.map(row => row.row_id)).toEqual([1, 2, 3])
    expect(first.pagination?.has_more).toBe(false)
  })

  it('downloads the complete JSON from the sidebar export action', async () => {
    history()
    const { exportSession } = await import('./session-export')
    const created = vi.fn().mockReturnValue('blob:chat')
    const revoked = vi.fn()
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    class DownloadURL extends URL {
      static createObjectURL = created
      static revokeObjectURL = revoked
    }
    vi.stubGlobal('URL', DownloadURL)
    await exportSession('306', { title: 'Deep history' })
    expect(click).toHaveBeenCalledOnce()
    expect(click.mock.instances[0].download).toBe('deep-history-306.json')
    const reader = new FileReader()
    const raw = new Promise<string>(resolve => { reader.onload = () => resolve(String(reader.result)) })
    reader.readAsText(created.mock.calls[0][0])
    const data = JSON.parse(await raw)
    expect(data.message_count).toBe(503)
    expect(data.messages.map((row: { row_id: number }) => row.row_id)).toEqual(Array.from({ length: 503 }, (_, i) => i + 1))
    expect(revoked).toHaveBeenCalledWith('blob:chat')
  })
})
