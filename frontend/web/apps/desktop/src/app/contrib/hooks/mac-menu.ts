type MenuActions = {
  local: () => boolean
  newChat: () => (() => void) | null
  open: (sessionId: string) => void
  focusExisting?: (sessionId: string) => void
}

/** Acknowledge navigation only after the main workbench can handle it. No tool or approval authority. */
export function listenForMenuActions(actions: MenuActions) {
  const onCommand = (event: Event) => {
    if (!(event instanceof CustomEvent) || event.defaultPrevented || !actions.local()) return
    const { action, sessionId } = event.detail ?? {}
    if (action === 'new') {
      const start = actions.newChat()
      if (!start) return
      start()
    } else if (action === 'open' && typeof sessionId === 'string' && sessionId.trim()) {
      actions.open(sessionId)
    } else {
      return
    }
    event.preventDefault()
  }

  // Pasting an Activity link to the already-routed main chat changes only
  // the query when another tab is in front. React Router has no new session
  // to resume. Reveal that existing pane without reopening the saved layout
  // on a reload or interpreting links for registered remote connections.
  const revealLink = () => {
    const id = /^#\/(sess_[A-Za-z0-9_.-]+)\?profile=default$/.exec(window.location.hash)?.[1]
    if (id && actions.local()) actions.focusExisting?.(id)
  }
  window.addEventListener('jaeger:menu', onCommand)
  window.addEventListener('hashchange', revealLink)
  return () => {
    window.removeEventListener('jaeger:menu', onCommand)
    window.removeEventListener('hashchange', revealLink)
  }
}
