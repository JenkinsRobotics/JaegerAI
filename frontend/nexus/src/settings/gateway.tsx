import { useEffect, useState } from 'react'
import type {TabProps} from './shared'
import type {GatewayRunRecord, OpenAIResponseRecord, PeerExchangeRecord, PeerLinkRecord, PeerLinkSummary} from '../gateway/types'

const modes = [
  ['local', 'Local', 'Run Jaeger on this computer.'],
  ['cloud', 'Cloud', 'Use a hosted gateway.'],
  ['remote', 'Remote', 'Connect to a gateway by URL.'],
  ['ssh', 'SSH', 'Connect through a trusted SSH host.'],
] as const

type Mode = typeof modes[number][0]
type Data = Record<string, unknown>
type Release = { latest: string; available: boolean; notes: string }

export default function Page({gateway,open}:TabProps) {
  const client = gateway?.settings
  const [refresh, setRefresh] = useState(0)
  const [health, setHealth] = useState('Unavailable')
  const [config, setConfig] = useState<Data>({})
  const [draft, setDraft] = useState<Mode>()
  const [address, setAddress] = useState('')
  const [user, setUser] = useState('')
  const [port, setPort] = useState('')
  const [busy, setBusy] = useState(false)
  const [message, setMessage] = useState('')
  const [release, setRelease] = useState<Release>()
  const [responses, setResponses] = useState<OpenAIResponseRecord[]>([])
  const [responsesStatus, setResponsesStatus] = useState('')
  const [responsePrompt, setResponsePrompt] = useState('')
  const [prevResponseId, setPrevResponseId] = useState('')
  const [storeResponse, setStoreResponse] = useState(true)
  const [apiBusy, setApiBusy] = useState(false)
  const [runs, setRuns] = useState<GatewayRunRecord[]>([])
  const [runFilter, setRunFilter] = useState('')
  const [runsStatus, setRunsStatus] = useState('')
  const [runPrompt, setRunPrompt] = useState('')
  const [runsBusy, setRunsBusy] = useState(false)
  const [peers, setPeers] = useState<PeerLinkRecord[]>([])
  const [peerSummary, setPeerSummary] = useState<PeerLinkSummary>({ total: 0, enabled: 0, online: 0 })
  const [peerExchanges, setPeerExchanges] = useState<PeerExchangeRecord[]>([])
  const [exchangeDirection, setExchangeDirection] = useState<'' | 'inbound' | 'outbound'>('')
  const [peersBusy, setPeersBusy] = useState(false)
  const [peersStatus, setPeersStatus] = useState('')
  const [peerTokenOnce, setPeerTokenOnce] = useState<{ peerId: string; peerName: string; token: string } | null>(null)
  const [peerName, setPeerName] = useState('')
  const [peerBaseUrl, setPeerBaseUrl] = useState('')
  const [peerRemoteBot, setPeerRemoteBot] = useState('jaeger')
  const [peerLocalBot, setPeerLocalBot] = useState('jaeger')
  const [peerScope, setPeerScope] = useState('message')
  const [peerOutboundToken, setPeerOutboundToken] = useState('')
  const [peerNotes, setPeerNotes] = useState('')
  const [sendPeerId, setSendPeerId] = useState('')
  const [sendPeerContent, setSendPeerContent] = useState('')
  const [sendPeerDispatch, setSendPeerDispatch] = useState(false)
  const current = modes.find(([id]) => id === config.mode)
  const mode = draft ?? current?.[0]
  const locked = config.envOverride === true

  useEffect(() => {
    let active = true
    setHealth(gateway ? 'Checking…' : 'Unavailable')
    setConfig({})
    async function check() {
      try {
        const status = await gateway?.health()
        if (active && typeof status?.ok === 'boolean') {
          setHealth([status.ok ? 'Reachable' : 'Health check failed', status.version].filter(Boolean).join(' · '))
        } else if (active) setHealth('Unavailable')
      } catch { if (active) setHealth('Unavailable') }
    }
    async function read() {
      try {
        const data = await client?.read('gateway')
        if (active && data && data.ok !== false && data.available !== false && !data.error) setConfig(data)
      } catch { if (active) setConfig({}) }
    }
    async function loadApiData() {
      if (gateway?.listOpenAIResponses) {
        try {
          const rows = await gateway.listOpenAIResponses({ limit: 20 })
          if (active) setResponses(rows)
        } catch { if (active) setResponses([]) }
      }
      if (gateway?.listRuns) {
        try {
          const rows = await gateway.listRuns({ status: runFilter || undefined, limit: 25 })
          if (active) setRuns(rows)
        } catch { if (active) setRuns([]) }
      }
      if (gateway?.listPeers) {
        try {
          const res = await gateway.listPeers()
          if (active) {
            setPeers(res.peers)
            setPeerSummary(res.summary)
            if (res.peers.length > 0) setSendPeerId(prev => prev || res.peers[0].peer_id)
          }
        } catch {
          if (active) {
            setPeers([])
            setPeerSummary({ total: 0, enabled: 0, online: 0 })
          }
        }
      }
      if (gateway?.listPeerExchanges) {
        try {
          const rows = await gateway.listPeerExchanges({ direction: exchangeDirection || undefined, limit: 25 })
          if (active) setPeerExchanges(rows)
        } catch { if (active) setPeerExchanges([]) }
      }
    }
    void check()
    void read()
    void loadApiData()
    return () => { active = false }
  }, [gateway, client, refresh, runFilter, exchangeDirection])

  async function refreshResponses() {
    if (!gateway?.listOpenAIResponses) return
    setApiBusy(true)
    try {
      setResponses(await gateway.listOpenAIResponses({ limit: 20 }))
      setResponsesStatus('')
    } catch { setResponsesStatus('Unable to load stored OpenAI responses.') }
    finally { setApiBusy(false) }
  }

  async function handleCreateResponse() {
    const prompt = responsePrompt.trim()
    if (!prompt || !gateway?.createOpenAIResponse || apiBusy) return
    setApiBusy(true)
    setResponsesStatus('Creating response…')
    try {
      const created = await gateway.createOpenAIResponse({
        input: prompt,
        previous_response_id: prevResponseId.trim() || undefined,
        store: storeResponse,
      })
      setResponsePrompt('')
      if (storeResponse) setPrevResponseId(created.id)
      setResponsesStatus('Response ' + created.id + ' (' + created.status + ') — ' + (created.output_text.slice(0, 140) || 'no output text'))
      if (gateway.listOpenAIResponses) setResponses(await gateway.listOpenAIResponses({ limit: 20 }))
    } catch { setResponsesStatus('Create response failed or gateway unavailable.') }
    finally { setApiBusy(false) }
  }

  async function handleDeleteResponse(id: string) {
    if (!gateway?.deleteOpenAIResponse || apiBusy) return
    if (!window.confirm('Delete stored response ' + id + '?')) return
    setApiBusy(true)
    try {
      await gateway.deleteOpenAIResponse(id)
      setResponses(prev => prev.filter(r => r.id !== id))
      if (prevResponseId === id) setPrevResponseId('')
      setResponsesStatus('Deleted ' + id + '.')
    } catch { setResponsesStatus('Unable to delete ' + id + '.') }
    finally { setApiBusy(false) }
  }

  async function refreshRuns(statusOverride?: string) {
    if (!gateway?.listRuns) return
    const status = statusOverride !== undefined ? statusOverride : runFilter
    setRunsBusy(true)
    try {
      setRuns(await gateway.listRuns({ status: status || undefined, limit: 25 }))
      setRunsStatus('')
    } catch { setRunsStatus('Unable to load top-level runs.') }
    finally { setRunsBusy(false) }
  }

  async function handleSubmitRun() {
    const prompt = runPrompt.trim()
    if (!prompt || !gateway?.submitRun || runsBusy) return
    setRunsBusy(true)
    setRunsStatus('Queueing run…')
    try {
      const created = await gateway.submitRun({ prompt, wait: false })
      setRunPrompt('')
      setRunsStatus('Queued run ' + created.run_id + ' (' + created.status + ').')
      if (gateway.listRuns) setRuns(await gateway.listRuns({ status: runFilter || undefined, limit: 25 }))
    } catch { setRunsStatus('Submit run failed or gateway unavailable.') }
    finally { setRunsBusy(false) }
  }

  async function handleCancelRun(runId: string) {
    if (!gateway?.cancelRun || runsBusy) return
    setRunsBusy(true)
    try {
      const res = await gateway.cancelRun(runId)
      setRunsStatus(res.cancelled ? 'Cancelled run ' + runId + '.' : 'Run ' + runId + ' is already ' + (res.status || 'finished') + '.')
      if (gateway.listRuns) setRuns(await gateway.listRuns({ status: runFilter || undefined, limit: 25 }))
    } catch { setRunsStatus('Unable to cancel run ' + runId + '.') }
    finally { setRunsBusy(false) }
  }

  async function perform(label: string, work: () => Promise<void | string>) {
    if (busy) return
    setBusy(true)
    setMessage(`${label}…`)
    try {
      setMessage((await work()) || '')
    } catch { setMessage(`${label}: unavailable or not confirmed.`) }
    finally { setBusy(false) }
  }

  function action(label: string, name: string, input?: Data) {
    return perform(label, async () => {
      const result = await client?.action('gateway', name, input)
      if (result?.ok !== true || result.available === false || result.error) throw Error()
      if (name === 'test') {
        if (result.connected !== true) throw Error()
        return 'Connection test passed.'
      }
      setRefresh(value => value + 1)
      return `${label}: request accepted.`
    })
  }

  function connect(name: 'test' | 'save' | 'saveAndReconnect') {
    if (!mode || locked) return
    const input: Data = { mode }
    if (mode === 'remote') {
      try {
        const url = new URL(address.trim())
        if (!['https:', 'http:', 'wss:', 'ws:'].includes(url.protocol) || url.username || url.password || url.search || url.hash || url.pathname !== '/') throw Error()
        input.remoteUrl = url.origin
      } catch { setMessage('Enter a gateway origin only, without credentials, paths, query or fragment.'); return }
    }
    if (mode === 'ssh') {
      if (!/^[a-z0-9][a-z0-9.-]*$/i.test(address.trim()) || (user && !/^[a-z_][a-z0-9_.-]*$/i.test(user)) || (port && (!/^\d+$/.test(port) || +port < 1 || +port > 65535))) {
        setMessage('Enter a host name and, optionally, a username and port from 1 to 65535.'); return
      }
      input.sshHost = address.trim()
      if (user) input.sshUser = user
      if (port) input.sshPort = Number(port)
    }
    if (name === 'saveAndReconnect' && !window.confirm('Reconnect Jaeger now? This may interrupt active work.')) return
    void action(name === 'test' ? 'Test connection' : 'Save connection', name, input)
  }

  function checkUpdates(apply = false) {
    const footer = gateway?.footer
    if (apply && !window.confirm('Apply this Jaeger gateway update? This may interrupt active work.')) return
    void perform(apply ? 'Apply update' : 'Check for updates', async () => {
      if (!footer) throw Error()
      setRelease(undefined)
      if (apply && release?.available) await footer.apply('backend', release.latest)
      setRelease(await footer.updates('backend'))
      if (apply) setRefresh(value => value + 1)
    })
  }

  async function refreshPeers(dirOverride?: '' | 'inbound' | 'outbound') {
    if (!gateway?.listPeers) return
    const dir = dirOverride !== undefined ? dirOverride : exchangeDirection
    setPeersBusy(true)
    try {
      const res = await gateway.listPeers()
      setPeers(res.peers)
      setPeerSummary(res.summary)
      if (res.peers.length > 0 && !res.peers.some(p => p.peer_id === sendPeerId)) {
        setSendPeerId(res.peers[0].peer_id)
      }
      if (gateway.listPeerExchanges) {
        setPeerExchanges(await gateway.listPeerExchanges({ direction: dir || undefined, limit: 25 }))
      }
      setPeersStatus('')
    } catch { setPeersStatus('Unable to load LAN peer links.') }
    finally { setPeersBusy(false) }
  }

  async function handleCreatePeer() {
    const name = peerName.trim()
    const baseUrl = peerBaseUrl.trim()
    if (!name || !baseUrl || !gateway?.createPeer || peersBusy) return
    setPeersBusy(true)
    setPeersStatus('Adding peer link…')
    try {
      const created = await gateway.createPeer({
        name,
        base_url: baseUrl,
        remote_bot_id: peerRemoteBot.trim() || 'jaeger',
        local_bot_id: peerLocalBot.trim() || 'jaeger',
        scope: peerScope || 'message',
        outbound_token: peerOutboundToken.trim() || undefined,
        notes: peerNotes.trim() || undefined,
      })
      setPeerName('')
      setPeerBaseUrl('')
      setPeerOutboundToken('')
      setPeerNotes('')
      setSendPeerId(created.peer.peer_id)
      if (created.inbound_token_once) {
        setPeerTokenOnce({ peerId: created.peer.peer_id, peerName: created.peer.name, token: created.inbound_token_once })
      }
      setPeersStatus('Added peer ' + created.peer.name + ' (' + created.peer.peer_id + ').')
      await refreshPeers()
    } catch (err) {
      setPeersStatus(err instanceof Error ? err.message : 'Unable to create LAN peer link.')
    } finally { setPeersBusy(false) }
  }

  async function handlePingPeer(peer: PeerLinkRecord) {
    if (!gateway?.pingPeer || peersBusy) return
    setPeersBusy(true)
    setPeersStatus('Pinging ' + peer.name + '…')
    try {
      const res = await gateway.pingPeer(peer.peer_id)
      setPeersStatus(
        res.reachable
          ? peer.name + ' reachable (HTTP ' + (res.http_status ?? '200') + (res.latency_ms !== null ? ', ' + res.latency_ms + ' ms' : '') + ').'
          : peer.name + ' unreachable: ' + (res.error || res.peer.last_error || 'no response')
      )
      await refreshPeers()
    } catch (err) {
      setPeersStatus(err instanceof Error ? err.message : 'Ping failed.')
    } finally { setPeersBusy(false) }
  }

  async function handleTogglePeer(peer: PeerLinkRecord) {
    if (!gateway?.updatePeer || peersBusy) return
    setPeersBusy(true)
    try {
      await gateway.updatePeer(peer.peer_id, { enabled: !peer.enabled })
      setPeersStatus((peer.enabled ? 'Disabled ' : 'Enabled ') + peer.name + '.')
      await refreshPeers()
    } catch (err) {
      setPeersStatus(err instanceof Error ? err.message : 'Unable to update peer.')
    } finally { setPeersBusy(false) }
  }

  async function handleRotatePeerToken(peer: PeerLinkRecord) {
    if (!gateway?.rotatePeerToken || peersBusy) return
    if (!window.confirm('Rotate inbound bearer token for ' + peer.name + '? The remote peer must be updated with the new token.')) return
    setPeersBusy(true)
    try {
      const rotated = await gateway.rotatePeerToken(peer.peer_id)
      if (rotated.inbound_token_once) {
        setPeerTokenOnce({ peerId: rotated.peer.peer_id, peerName: rotated.peer.name, token: rotated.inbound_token_once })
      }
      setPeersStatus('Rotated inbound token for ' + peer.name + '.')
      await refreshPeers()
    } catch (err) {
      setPeersStatus(err instanceof Error ? err.message : 'Unable to rotate peer token.')
    } finally { setPeersBusy(false) }
  }

  async function handleDeletePeer(peer: PeerLinkRecord) {
    if (!gateway?.deletePeer || peersBusy) return
    if (!window.confirm('Remove LAN peer ' + peer.name + ' (' + peer.peer_id + ')?')) return
    setPeersBusy(true)
    try {
      await gateway.deletePeer(peer.peer_id)
      if (peerTokenOnce?.peerId === peer.peer_id) setPeerTokenOnce(null)
      setPeersStatus('Removed peer ' + peer.name + '.')
      await refreshPeers()
    } catch (err) {
      setPeersStatus(err instanceof Error ? err.message : 'Unable to remove peer.')
    } finally { setPeersBusy(false) }
  }

  async function handleSendPeerMessage() {
    const pid = sendPeerId.trim()
    const content = sendPeerContent.trim()
    if (!pid || !content || !gateway?.sendPeerMessage || peersBusy) return
    setPeersBusy(true)
    setPeersStatus('Sending message to peer…')
    try {
      const res = await gateway.sendPeerMessage(pid, { content, dispatch: sendPeerDispatch })
      setSendPeerContent('')
      setPeersStatus('Relayed message (' + res.exchange.status + ') to ' + (res.peer?.name || pid) + '.')
      await refreshPeers()
    } catch (err) {
      setPeersStatus(err instanceof Error ? err.message : 'Peer message relay failed.')
    } finally { setPeersBusy(false) }
  }

  async function handleCopyPeerToken() {
    if (!peerTokenOnce) return
    try {
      await navigator.clipboard.writeText(peerTokenOnce.token)
      setPeersStatus('Copied one-time inbound token for ' + peerTokenOnce.peerName + '.')
    } catch {
      setPeersStatus('Copy failed — select and copy the token manually.')
    }
  }

  return <>
    <section><h2>Connection mode</h2><div className="ns-card">
      <div className="ns-line"><div><strong>Jaeger gateway</strong><p role="status">{health} · Current mode: {current?.[1] ?? 'Unavailable'}</p></div>
        <button disabled={busy} onClick={() => setRefresh(value => value + 1)}>Refresh</button></div>
      {modes.map(([id, title, description]) => <div className="ns-line" key={id}>
        <div><strong>{title}</strong><p>{description}</p></div>
        <input type="radio" name="gateway-mode" aria-label={title} checked={mode === id} disabled={busy || locked} onChange={() => {
          setDraft(id); setAddress(''); setUser(''); setPort(''); setMessage('')
        }} />
      </div>)}
      {locked ? <p>Connection mode is managed by the environment.</p> : mode === 'cloud' ?
        <div className="ns-line"><strong>Cloud account</strong><button disabled={busy} onClick={() => action('Cloud sign-in', 'signIn')}>Sign in</button></div> : mode && <>
        {(mode === 'remote' || mode === 'ssh') && <div className="ns-line">
          <label htmlFor="gateway-address">{mode === 'remote' ? 'Gateway URL' : 'SSH host or alias'}</label>
          <input id="gateway-address" autoComplete="off" disabled={busy} value={address} onChange={e => setAddress(e.target.value)} />
        </div>}
        {mode === 'ssh' && <>
          <label className="ns-line">SSH user<input disabled={busy} value={user} onChange={e => setUser(e.target.value)} /></label>
          <label className="ns-line">SSH port<input disabled={busy} type="number" min={1} max={65535} value={port} onChange={e => setPort(e.target.value)} /></label>
        </>}
        <div className="ns-line">
          {mode !== 'local' && <button disabled={busy} onClick={() => connect('test')}>Test connection</button>}
          <button disabled={busy} onClick={() => connect('save')}>Save for restart</button>
          <button disabled={busy} onClick={() => connect('saveAndReconnect')}>Save and reconnect</button>
        </div>
      </>}
    </div></section>
    {message && <p role="status">{message}</p>}
    <section><h2>Saved connections</h2><div className="ns-card">
      {Array.isArray(config.connections) ? config.connections.length === 0 ? <p>No saved connections.</p> : config.connections.map((entry, index) => {
        if (typeof entry?.id !== 'string' || !entry.id || typeof entry.name !== 'string') return <p key={index}>Connection unavailable</p>
        return <div className="ns-line" key={entry.id}><strong>{entry.name}</strong>
          {config.activeConnectionId === entry.id ? <span>Connected</span> : <>
            <button disabled={busy} onClick={() => action('Connect', 'connect', {id: entry.id})}>Connect</button>
            <button disabled={busy} onClick={() => { if (window.confirm('Remove this saved connection?')) void action('Remove connection', 'remove', {id: entry.id}) }}>Remove</button>
          </>}
        </div>
      }) : <div className="ns-line">Saved connections unavailable.</div>}
    </div></section>
    <section><h2>Gateway updates</h2><div className="ns-card"><div className="ns-line">
      <div><strong>Jaeger backend</strong>{release && <p>{release.available ? `Available: ${release.latest}` : 'No update available.'} {release.notes}</p>}</div>
      <button disabled={busy} onClick={() => checkUpdates()}>Check for updates</button>
      {release?.available && <button disabled={busy} onClick={() => checkUpdates(true)}>Apply update</button>}
    </div></div></section>
    <section><h2>This computer</h2><div className="ns-card">
      <div className="ns-line"><strong>Web access</strong><button disabled={busy} onClick={() => action('Web access', 'manageWebAccess')}>Manage</button></div>
      <div className="ns-line"><div><strong>Start gateway at login</strong><p>{typeof config.autostart === 'boolean' ? (config.autostart ? 'On' : 'Off') : 'Unavailable'}</p></div>
        <button disabled={busy || typeof config.autostart !== 'boolean'} onClick={() => action('Start at login', 'autostart', {enabled: !config.autostart})}>{config.autostart === true ? 'Disable' : 'Enable'}</button></div>
      <div className="ns-line"><div><strong>Diagnostics</strong><p>View gateway logs on this computer.</p></div>
        <button disabled={busy} onClick={() => action('Show logs', 'revealLogs')}>Show logs</button></div>
    </div></section>
    <section><h2>OpenAI-compatible API</h2><div className="ns-card">
      <div className="ns-line">
        <div><strong>Endpoints</strong><p><code>/v1/chat/completions</code> · <code>/v1/responses</code> · <code>/v1/runs</code> · <code>/v1/models</code></p></div>
        <button disabled={apiBusy || !gateway?.listOpenAIResponses} onClick={() => void refreshResponses()}>Refresh</button>
      </div>
      <div className="ns-line">
        <label htmlFor="openai-response-input">Test <code>/v1/responses</code></label>
        <input id="openai-response-input" placeholder="Prompt input" disabled={apiBusy || !gateway?.createOpenAIResponse} value={responsePrompt} onChange={e => setResponsePrompt(e.target.value)} />
      </div>
      <div className="ns-line">
        <label htmlFor="openai-prev-response">Previous response ID (optional)</label>
        <input id="openai-prev-response" placeholder="resp_..." autoComplete="off" disabled={apiBusy} value={prevResponseId} onChange={e => setPrevResponseId(e.target.value)} />
      </div>
      <div className="ns-line">
        <label><input type="checkbox" checked={storeResponse} disabled={apiBusy} onChange={e => setStoreResponse(e.target.checked)} /> Store response in gateway SQLite</label>
        <button disabled={apiBusy || !responsePrompt.trim() || !gateway?.createOpenAIResponse} onClick={() => void handleCreateResponse()}>Send response</button>
      </div>
      {responsesStatus && <p role="status">{responsesStatus}</p>}
      {responses.length === 0 ? <div className="ns-line"><p>No stored OpenAI responses.</p></div> : responses.map(resp => (
        <div className="ns-line" key={resp.id}>
          <div>
            <strong>{resp.id}</strong> · <span>{resp.status}</span>{resp.model ? <> · <span>{resp.model}</span></> : null}
            <p>{resp.output_text ? resp.output_text.slice(0, 140) : '(empty output)'} · {resp.usage.total_tokens} tok{resp.previous_response_id ? ' · prev: ' + resp.previous_response_id : ''}</p>
          </div>
          <div>
            <button disabled={apiBusy} onClick={() => setPrevResponseId(resp.id)}>Chain</button>
            <button disabled={apiBusy} onClick={() => void handleDeleteResponse(resp.id)}>Delete</button>
          </div>
        </div>
      ))}
    </div></section>
    <section><h2>Top-level runs</h2><div className="ns-card">
      <div className="ns-line">
        <label htmlFor="runs-status-filter">Status filter</label>
        <select id="runs-status-filter" disabled={runsBusy} value={runFilter} onChange={e => setRunFilter(e.target.value)}>
          <option value="">All statuses</option>
          <option value="queued">Queued</option>
          <option value="running">Running</option>
          <option value="completed">Completed</option>
          <option value="failed">Failed</option>
          <option value="cancelled">Cancelled</option>
        </select>
        <button disabled={runsBusy || !gateway?.listRuns} onClick={() => void refreshRuns()}>Refresh</button>
      </div>
      <div className="ns-line">
        <label htmlFor="runs-submit-prompt">Queue run (<code>POST /v1/runs</code>)</label>
        <input id="runs-submit-prompt" placeholder="Prompt to queue" disabled={runsBusy || !gateway?.submitRun} value={runPrompt} onChange={e => setRunPrompt(e.target.value)} />
        <button disabled={runsBusy || !runPrompt.trim() || !gateway?.submitRun} onClick={() => void handleSubmitRun()}>Queue</button>
      </div>
      {runsStatus && <p role="status">{runsStatus}</p>}
      {runs.length === 0 ? <div className="ns-line"><p>No top-level runs found.</p></div> : runs.map(run => (
        <div className="ns-line" key={run.run_id}>
          <div>
            <strong>{run.run_id}</strong> · <span>{run.status}</span>{run.session_id ? <> · <span>{run.session_id}</span></> : null}
            <p>{run.prompt ? run.prompt.slice(0, 140) : (run.error || 'No prompt preview')}</p>
          </div>
          {(run.status === 'queued' || run.status === 'running') && (
            <button disabled={runsBusy} onClick={() => void handleCancelRun(run.run_id)}>Cancel</button>
          )}
        </div>
      ))}
    </div></section>
    <section className="ns-group"><h3>LAN Peer Links (H23)</h3><div className="ns-card">
      <div className="ns-line">
        <div>
          <strong>Bot-to-bot peers across machines</strong>
          <p><code>{peerSummary.total}</code> configured · <code>{peerSummary.enabled}</code> enabled · <code>{peerSummary.online}</code> online. LAN, loopback, and Tailscale URLs only.</p>
        </div>
        <button disabled={peersBusy || !gateway?.listPeers} onClick={() => void refreshPeers()}>Refresh</button>
      </div>
      {peerTokenOnce && (
        <div className="ns-line" role="status">
          <div>
            <strong>One-time inbound bearer token for {peerTokenOnce.peerName} (<code>{peerTokenOnce.peerId}</code>)</strong>
            <p>Shown once — copy it into the remote gateway's outbound token field: <code>{peerTokenOnce.token}</code></p>
          </div>
          <div className="ns-actions">
            <button onClick={() => void handleCopyPeerToken()}>Copy</button>
            <button onClick={() => setPeerTokenOnce(null)}>Dismiss</button>
          </div>
        </div>
      )}
      <div className="ns-line">
        <label htmlFor="peer-name">Peer name</label>
        <input id="peer-name" placeholder="Lab Mac Studio" disabled={peersBusy || !gateway?.createPeer} value={peerName} onChange={e => setPeerName(e.target.value)} />
      </div>
      <div className="ns-line">
        <label htmlFor="peer-base-url">Base URL</label>
        <input id="peer-base-url" placeholder="http://192.168.1.50:33418" disabled={peersBusy || !gateway?.createPeer} value={peerBaseUrl} onChange={e => setPeerBaseUrl(e.target.value)} />
      </div>
      <div className="ns-line">
        <label htmlFor="peer-remote-bot">Remote / Local bot IDs</label>
        <div className="ns-actions">
          <input id="peer-remote-bot" placeholder="Remote bot (jaeger)" disabled={peersBusy} value={peerRemoteBot} onChange={e => setPeerRemoteBot(e.target.value)} />
          <input aria-label="Local bot ID" placeholder="Local bot (jaeger)" disabled={peersBusy} value={peerLocalBot} onChange={e => setPeerLocalBot(e.target.value)} />
          <select aria-label="Peer scope" disabled={peersBusy} value={peerScope} onChange={e => setPeerScope(e.target.value)}>
            <option value="message">message</option>
            <option value="dispatch">dispatch</option>
          </select>
        </div>
      </div>
      <div className="ns-line">
        <label htmlFor="peer-outbound-token">Outbound bearer token (optional)</label>
        <input id="peer-outbound-token" type="password" placeholder="Token issued by remote peer" disabled={peersBusy} value={peerOutboundToken} onChange={e => setPeerOutboundToken(e.target.value)} />
      </div>
      <div className="ns-line">
        <label htmlFor="peer-notes">Notes (optional)</label>
        <input id="peer-notes" placeholder="Purpose or machine role" disabled={peersBusy} value={peerNotes} onChange={e => setPeerNotes(e.target.value)} />
        <button disabled={peersBusy || !peerName.trim() || !peerBaseUrl.trim() || !gateway?.createPeer} onClick={() => void handleCreatePeer()}>Add peer</button>
      </div>
      {peersStatus && <p role="status">{peersStatus}</p>}
      {peers.length === 0 ? <div className="ns-line"><p>No LAN peer links configured.</p></div> : peers.map(peer => (
        <div className="ns-line" key={peer.peer_id}>
          <div>
            <strong>{peer.name}</strong> · <code>{peer.peer_id}</code> · <span>{peer.enabled ? peer.status : 'disabled'}</span>
            {peer.last_latency_ms !== null ? <> · <span>{peer.last_latency_ms} ms</span></> : null}
            <p>
              <code>{peer.base_url}</code> · {peer.local_bot_id} → {peer.remote_bot_id} · scope <code>{peer.scope}</code>
              {' · '}outbound {peer.has_outbound_token ? 'set' : 'none'} · inbound {peer.has_inbound_token ? 'set' : 'none'}
              {peer.last_error ? <> · error: {peer.last_error}</> : null}
            </p>
          </div>
          <div className="ns-actions">
            <button disabled={peersBusy || !gateway?.pingPeer} onClick={() => void handlePingPeer(peer)}>Ping</button>
            <button disabled={peersBusy || !gateway?.updatePeer} onClick={() => void handleTogglePeer(peer)}>{peer.enabled ? 'Disable' : 'Enable'}</button>
            <button disabled={peersBusy || !gateway?.rotatePeerToken} onClick={() => void handleRotatePeerToken(peer)}>Rotate token</button>
            <button disabled={peersBusy || !gateway?.deletePeer} onClick={() => void handleDeletePeer(peer)}>Remove</button>
          </div>
        </div>
      ))}
      <div className="ns-line">
        <label htmlFor="peer-send-target">Relay message (<code>POST /v1/peers/&#123;id&#125;/message</code>)</label>
        <select id="peer-send-target" disabled={peersBusy || peers.length === 0} value={sendPeerId} onChange={e => setSendPeerId(e.target.value)}>
          {peers.length === 0 ? <option value="">No peers</option> : peers.map(p => <option key={p.peer_id} value={p.peer_id}>{p.name} ({p.peer_id})</option>)}
        </select>
      </div>
      <div className="ns-line">
        <input aria-label="Peer message content" placeholder="Message to send to remote bot" disabled={peersBusy || !sendPeerId || !gateway?.sendPeerMessage} value={sendPeerContent} onChange={e => setSendPeerContent(e.target.value)} />
        <label><input type="checkbox" checked={sendPeerDispatch} disabled={peersBusy} onChange={e => setSendPeerDispatch(e.target.checked)} /> Dispatch turn</label>
        <button disabled={peersBusy || !sendPeerId || !sendPeerContent.trim() || !gateway?.sendPeerMessage} onClick={() => void handleSendPeerMessage()}>Send</button>
      </div>
      <div className="ns-line">
        <label htmlFor="peer-exchange-dir">Recent peer exchanges</label>
        <div className="ns-actions">
          <select id="peer-exchange-dir" disabled={peersBusy} value={exchangeDirection} onChange={e => setExchangeDirection(e.target.value as '' | 'inbound' | 'outbound')}>
            <option value="">All directions</option>
            <option value="outbound">Outbound</option>
            <option value="inbound">Inbound</option>
          </select>
          <button disabled={peersBusy || !gateway?.listPeerExchanges} onClick={() => void refreshPeers()}>Reload</button>
        </div>
      </div>
      {peerExchanges.length === 0 ? <div className="ns-line"><p>No peer exchanges recorded.</p></div> : peerExchanges.map(ex => (
        <div className="ns-line" key={ex.exchange_id}>
          <div>
            <strong>{ex.direction}</strong> · <code>{ex.peer_id}</code> · {ex.from_bot} → {ex.to_bot} · <span>{ex.status}</span>
            <p>{ex.content.slice(0, 160)}{ex.error ? <> · error: {ex.error}</> : null}</p>
          </div>
        </div>
      ))}
    </div></section>
  </>
}
