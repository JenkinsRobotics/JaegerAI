import { QueryClientProvider, useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'
import jaegerMark from '../assets/jaeger-mark.svg'
import type { ExtensionState } from '../lib/jaeger-gateway-contract.generated'
import { errorMessage, useGateway } from './api'
import { Chat } from './chat'
import { enabledExtensions, ExtensionSlot } from './extension-slot'
import { gateway, query } from './gateway'
import { Agents, Connections, Extensions, Library, Notifications, Routines, Settings } from './pages'
import './style.css'

const corePages = ['Chats', 'Agents', 'Connections', 'Jaeger Market', 'Library', 'Routines', 'Notifications', 'Settings'] as const
type Page = (typeof corePages)[number] | `extension:${string}`

function App() {
  const [page, setPage] = useState<Page>('Chats')
  const [active, setActive] = useState(() => new URLSearchParams(location.hash.slice(1)).get('chat') || '')
  const [tabs, setTabs] = useState<string[]>(() => active ? [active] : [])
  const pendingSession = useRef<string | null>(null)
  const [theme, setTheme] = useState(() => localStorage.getItem('jaeger.web.appearance') || 'system')
  const sessions = useQuery({ queryKey: ['sessions'], queryFn: () => gateway.request('session.list', {}) })
  const extensions = useGateway<{ extensions: ExtensionState[] }>('/v1/extensions', 5000)
  const enabled = enabledExtensions(extensions.data?.extensions ?? [])
  const contribution = enabled.find(extension => page === `extension:${extension.id}`)

  function openChat(id: string) {
    setTabs(ids => ids.includes(id) ? ids : [...ids, id])
    setActive(id)
    setPage('Chats')
  }

  const create = useMutation({
    mutationFn: () => {
      const requestId = pendingSession.current ??= crypto.randomUUID()
      return gateway.request('session.create', { request_id: requestId, source: 'web', session_id: `sess_${requestId}` })
    },
    onSuccess: snapshot => {
      pendingSession.current = null
      query.setQueryData(['session', snapshot.handle.session_id], snapshot)
      openChat(snapshot.handle.session_id)
      void query.invalidateQueries({ queryKey: ['sessions'] })
    }
  })

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('jaeger.web.appearance', theme)
  }, [theme])

  useEffect(() => {
    const next = active ? `#chat=${encodeURIComponent(active)}` : location.pathname + location.search
    history.replaceState(null, '', next)
  }, [active])

  useEffect(() => {
    if (page.startsWith('extension:') && !contribution) setPage('Jaeger Market')
  }, [contribution, page])

  function title(id: string) {
    return sessions.data?.sessions?.find(session => session.session_id === id)?.title || 'Chat'
  }

  function closeTab(id: string) {
    const rest = tabs.filter(tab => tab !== id)
    setTabs(rest)
    if (id === active) setActive(rest.at(-1) ?? '')
  }

  return <div className="live-layout">
    <aside className="live-sidebar">
      <a className="live-brand" href="/" aria-label="Jaeger home"><img src={jaegerMark} alt="" />Jaeger</a>
      <nav aria-label="Workspace">
        {corePages.map(item =>
          <button key={item} aria-current={page === item ? 'page' : undefined} onClick={() => setPage(item)}>{item}</button>)}
        {enabled.map(extension => <button key={extension.id} aria-current={contribution === extension ? 'page' : undefined}
          onClick={() => setPage(`extension:${extension.id}`)}>{extension.label}</button>)}
      </nav>
      {page === 'Chats' && <section className="live-sessions" aria-label="Conversations">
        <button className="live-new" disabled={create.isPending} onClick={() => create.mutate()}>New chat</button>
        {sessions.error && <p role="alert">{errorMessage(sessions.error)} <button onClick={() => void sessions.refetch()}>Retry</button></p>}
        {create.error && <p role="alert">{errorMessage(create.error)}</p>}
        {sessions.data?.sessions?.map(session => <button key={session.session_id}
          aria-current={active === session.session_id ? 'true' : undefined}
          onClick={() => openChat(session.session_id)}>{session.title || 'Untitled chat'}</button>)}
      </section>}
    </aside>
    <main className="live-main">
      <div className="live-chat-workspace" hidden={page !== 'Chats'}>
        {tabs.length > 0 && <div className="live-tabs" aria-label="Open chats">{tabs.map(id => <div key={id} className="live-tab">
          <button aria-current={id === active ? 'true' : undefined} onClick={() => openChat(id)}>{title(id)}</button>
          <button aria-label={`Close ${title(id)}`} onClick={() => closeTab(id)}>×</button>
        </div>)}</div>}
        {tabs.map(id => <div key={id} className="live-tab-pane" hidden={active !== id}><Chat id={id} /></div>)}
        {!active && <div className="live-empty">
          <h1>Chats</h1><button onClick={() => create.mutate()} disabled={create.isPending}>New conversation</button>
        </div>}
      </div>
      {page !== 'Chats' && <div className="live-page">
        <h1>{contribution?.label ?? (page.startsWith('extension:') ? 'Jaeger Market' : page)}</h1>
        {page === 'Agents' && <Agents />}
        {page === 'Connections' && <Connections />}
        {page === 'Jaeger Market' && (extensions.error
          ? <p role="alert">{errorMessage(extensions.error)}</p>
          : <Extensions extensions={extensions.data?.extensions ?? []} refresh={extensions.refetch} />)}
        {page === 'Library' && <Library />}
        {page === 'Routines' && <Routines />}
        {page === 'Notifications' && <Notifications />}
        {page === 'Settings' && <Settings theme={theme} onTheme={setTheme} />}
        {contribution && <ExtensionSlot contribution={contribution} />}
      </div>}
    </main>
  </div>
}

export function mountLive() {
  document.title = 'Jaeger'
  const root = document.getElementById('root')
  if (!root) throw new Error('Jaeger application root is missing.')
  createRoot(root).render(<QueryClientProvider client={query}><App /></QueryClientProvider>)
}
