import type { ReactNode } from 'react'

/** Jump to an already open session through the same path as the Mac menu.
 * The hash alone identifies the main chat, which may be behind an active tab. */
export function ChatLink({ session, className, children }: {
  session: string
  className?: string
  children: ReactNode
}) {
  return <a className={className} href={'#/' + encodeURIComponent(session) + '?profile=default'}
    onClick={event => {
      if (event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
      const action = new CustomEvent('jaeger:menu', {
        cancelable: true, detail: { action: 'open', sessionId: session }
      })
      if (!window.dispatchEvent(action)) event.preventDefault()
      event.currentTarget.closest('dialog')?.close()
    }}>{children}</a>
}
