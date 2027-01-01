import { useEffect, useRef, useState } from 'react'

type Settings = { action(tab: string, command: string, data: Record<string, unknown>): Promise<Record<string, unknown>> }
const messages: Record<string, string> = {
  method_missing: 'Google returned 404 for Ultra. Check whether Google has enabled Jaeger AI for your plan.',
  unknown: 'Google did not return a new allowance. Any previous reading may be stale.',
  pending: 'Continue in Google to authorize Jaeger AI. Complete sign-in within 30 minutes.',
  checking: 'Checking your Google AI plan grant…',
  denied: 'Google sign-in was declined. No new grant was saved.',
  cancelled: 'Sign-in cancelled.',
  failed: 'Google could not confirm plan access. Check your account and retry.',
  port_busy: 'The Google callback port is in use. Close the other sign-in and try again.',
  invalid_client: 'Google rejected the OAuth client. Check the Jaeger registration.',
  invalid_grant: 'Google rejected the authorization code. Start a fresh sign-in.',
  unavailable: 'Open Settings on the Gateway computer to connect Gemini.',
  needs_client: 'No matching Jaeger OAuth registration is configured.',
  expired: 'Sign-in expired. Select Sign in with Google to open a fresh link.',
}

export function UltraSignIn({ settings, connected, signedIn }: { settings?: Settings; connected: () => void; signedIn: boolean }) {
  const [phase, setPhase] = useState('idle')
  const [url, setUrl] = useState('')
  const [busy, setBusy] = useState(false)
  const generation = useRef(0)
  const pending = phase === 'pending' || phase === 'checking'
  async function run(command: string) {
    const current = ++generation.current
    if (command !== 'ultra_status') setBusy(true)
    try {
      const result = await settings?.action('providers', command, { provider: 'google-ai-ultra' })
      if (current !== generation.current) return
      if (!result?.ok) throw new Error()
      if (result.phase === 'connected' || result.phase === 'signed_out' || result.phase === 'updated' || result.phase === 'method_missing') connected()
      if (command === 'ultra_start') setUrl(String(result.sign_in_url || ''))
      setPhase(String(result.phase))
    } catch {
      if (current === generation.current) setPhase('unavailable')
    } finally {
      if (current === generation.current) setBusy(false)
    }
  }
  useEffect(() => {
    if (!pending || busy) return
    let active = true
    let timer: number
    async function poll() {
      await run('ultra_status')
      if (active) timer = window.setTimeout(poll, 2000)
    }
    timer = window.setTimeout(poll, 2000)
    return () => { active = false; window.clearTimeout(timer) }
  }, [pending, busy, settings])
  return <div>
    {messages[phase] && <p role="status">{messages[phase]}</p>}
    {phase === 'pending' && url && <a target="_blank" rel="noopener noreferrer" href={url}>Continue with Google ↗</a>}
    {signedIn && <button disabled={busy || !settings} onClick={() => void run('ultra_balance')}>Check allowance</button>}
    {signedIn ? <button disabled={busy || !settings} onClick={() => void run('ultra_logout')}>Sign out locally</button> : pending
      ? <button disabled={busy} onClick={() => void run('ultra_cancel')}>Cancel sign-in</button>
      : <button disabled={busy || !settings} onClick={() => void run('ultra_start')}>Sign in with Google</button>}
  </div>
}
