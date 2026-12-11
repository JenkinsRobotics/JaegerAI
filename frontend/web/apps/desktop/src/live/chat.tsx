import { useMutation, useQuery } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import type { PendingPromptEntry, PromptAttachment } from '../lib/jaeger-gateway-contract.generated'
import { errorMessage, useGateway } from './api'
import { gateway, listen, query } from './gateway'

type Model = { id: string; label?: string; provider?: string; is_cloud?: boolean }
type Turn = { generation: number; text: string; request: string; running: boolean; outcome?: string }

async function encodeFile(file: File): Promise<PromptAttachment> {
  if (file.size > 8 * 1024 * 1024) throw new Error(`${file.name} exceeds 8 MB.`)
  const data = await new Promise<string>((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',')[1])
    reader.onerror = () => reject(new Error(`Couldn't read ${file.name}.`))
    reader.readAsDataURL(file)
  })
  return { name: file.name, mime_type: file.type || 'application/octet-stream', data_base64: data }
}

type PromptAnswer = { decision: string } | { selected_ids: string[]; freeform_text: string }

function PromptCard({ prompt, onAnswer }: { prompt: PendingPromptEntry; onAnswer: (answer: PromptAnswer) => Promise<void> }) {
  const [selected, setSelected] = useState<string[]>([])
  const [text, setText] = useState('')
  const decide = useMutation({ mutationFn: onAnswer })
  const approval = prompt.approval
  const clarification = prompt.clarify
  if (clarification) return <form className="live-card live-clarification" onSubmit={event => {
    event.preventDefault()
    decide.mutate({ selected_ids: selected, freeform_text: text.trim() })
  }} aria-label="Clarification required">
    <fieldset disabled={decide.isPending || decide.isSuccess}>
      <legend>{clarification.question}</legend>
      {clarification.options?.map(option => <label key={option.id} className="live-choice">
        <input type={clarification.multi_select ? 'checkbox' : 'radio'} name={prompt.prompt_id} checked={selected.includes(option.id)}
          onChange={event => setSelected(current => clarification.multi_select
            ? (event.target.checked ? [...current, option.id] : current.filter(id => id !== option.id))
            : [option.id])} />
        <span>{option.label}{option.description && <small>{option.description}</small>}</span>
      </label>)}
      {clarification.allow_freeform && <label className="live-response">Your response
        <textarea value={text} onChange={event => setText(event.target.value)} rows={2} maxLength={4000} />
      </label>}
      <button type="submit" disabled={(!selected.length && !text.trim()) || decide.isPending || decide.isSuccess}>
        {decide.isPending ? 'Sending…' : decide.isSuccess ? 'Answer sent' : 'Send answer'}
      </button>
    </fieldset>
    {decide.error && <p role="alert">{errorMessage(decide.error)}</p>}
  </form>
  if (!approval) return null
  return <section className="live-card" aria-label="Approval required">
    <strong>{approval.tool_name}</strong>
    <p>{approval.summary}</p>
    {approval.command && <pre>{approval.command}</pre>}
    {approval.choices?.map(choice => <button key={choice} disabled={decide.isPending}
      onClick={() => decide.mutate({ decision: choice })}>
      {{ approve: 'Approve once', allow_always: 'Always allow', deny: 'Deny' }[choice]}
    </button>)}
    {decide.error && <p role="alert">{errorMessage(decide.error)}</p>}
  </section>
}

export function Chat({ id }: { id: string }) {
  const sessionKey = ['session', id]
  const snapshot = useQuery({ queryKey: sessionKey, queryFn: () => gateway.request('session.resume', { session_id: id }) })
  const models = useGateway<{ models: Model[]; active: string }>('/v1/models')
  const [draft, setDraft] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const [model, setModel] = useState('')
  const [turn, setTurn] = useState<Turn | null>(null)
  const [dictating, setDictating] = useState(false)
  const [voiceError, setVoiceError] = useState('')
  const transcript = useRef<HTMLDivElement>(null)
  const nearBottom = useRef(true)
  const submissionId = useRef(crypto.randomUUID())

  useEffect(() => listen(event => {
    if (event.session_id !== id) return
    const generation = event.execution_generation ?? 0
    if (event.event === 'turn.state') {
      const { state, request_id } = event.payload
      setTurn(old => old && old.generation > generation ? old : ({
        generation, request: request_id || '', text: old?.generation === generation ? old.text : '',
        running: state === 'running' || state === 'waiting_approval' || state === 'recovering'
      }))
    } else if (event.event === 'message.delta' && event.payload.channel !== 'reasoning') {
      const { delta, request_id } = event.payload
      setTurn(old => old && old.generation > generation ? old : ({
        generation, request: request_id, text: (old?.request === request_id ? old.text : '') + delta, running: true
      }))
    } else if (event.event === 'message.complete') {
      const { request_id, content, error, verdict } = event.payload
      setTurn(old => old && old.generation > generation ? old : ({
        generation, request: request_id, text: content, running: false,
        outcome: error ?? (verdict && verdict !== 'complete' ? verdict : undefined)
      }))
      void query.invalidateQueries({ queryKey: ['session', id] })
      void query.invalidateQueries({ queryKey: ['sessions'] })
    } else if (['request.open', 'request.cancel', 'session.updated'].includes(event.event)) {
      void query.invalidateQueries({ queryKey: ['session', id] })
    }
  }), [id])

  useEffect(() => {
    const panel = transcript.current
    if (panel && nearBottom.current) panel.scrollTop = panel.scrollHeight
  }, [turn, snapshot.data])

  const handle = snapshot.data?.handle
  const currentGeneration = turn?.generation ?? handle?.execution_generation ?? 0
  const running = turn?.running ?? (['running', 'recovering', 'waiting_approval'].includes(handle?.execution_state ?? ''))
  const control = useMutation({
    mutationFn: async (action: 'stop' | 'steer') => {
      const params = { session_id: id, execution_generation: currentGeneration }
      const response = action === 'stop'
        ? await gateway.request('prompt.stop', params)
        : await gateway.request('prompt.steer', { ...params, text: draft.trim() })
      if (!response.ok) throw new Error(response.detail || 'The Gateway declined the operation.')
      if (action === 'steer') resetDraft()
      await query.invalidateQueries({ queryKey: sessionKey })
    }
  })
  const submit = useMutation({
    mutationFn: async () => {
      const result = await gateway.request('prompt.submit', {
        session_id: id, input_id: submissionId.current, prompt: draft.trim(),
        attachments: await Promise.all(files.map(encodeFile)), model: model || undefined
      })
      if (!result.admitted) throw new Error(result.refusal_reason ?? 'The Gateway declined the message.')
      resetDraft()
      await query.invalidateQueries({ queryKey: sessionKey })
      await query.invalidateQueries({ queryKey: ['sessions'] })
    }
  })

  function resetDraft() {
    submissionId.current = crypto.randomUUID()
    setDraft('')
    setFiles([])
  }

  function send(event: FormEvent) {
    event.preventDefault()
    if (draft.trim() && !submit.isPending) submit.mutate()
  }

  const displayed = snapshot.data?.messages ?? []
  const savedReply = turn && displayed.some(message => message.role === 'assistant' && message.request_id === turn.request)
  const turnText = turn && !savedReply ? turn.text : ''

  async function answerPrompt(prompt: PendingPromptEntry, payload: PromptAnswer) {
    const result = await gateway.request('request.respond', {
      prompt_id: prompt.prompt_id, session_id: id, execution_generation: prompt.execution_generation,
      payload
    })
    if (!result.ok) throw new Error(result.status)
    await query.invalidateQueries({ queryKey: sessionKey })
  }

  async function dictate() {
    setVoiceError('')
    setDictating(true)
    let stream: MediaStream | undefined
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true })
      const recorder = new MediaRecorder(stream)
      const data = await new Promise<Blob>((resolve, reject) => {
        recorder.ondataavailable = event => resolve(event.data)
        recorder.onerror = reject
        recorder.start()
        window.setTimeout(() => {
          if (recorder.state === 'recording') recorder.stop()
        }, 4000)
      })
      const reply = await fetch('/v1/voice/transcribe', { method: 'POST', body: data, signal: AbortSignal.timeout(20000) })
      const result = await reply.json()
      if (!reply.ok || typeof result.transcript !== 'string') throw new Error(result.error || 'Dictation is unavailable.')
      submissionId.current = crypto.randomUUID()
      setDraft(value => [value, result.transcript.trim()].filter(Boolean).join(' '))
    } catch (error) {
      setVoiceError(errorMessage(error))
    } finally {
      stream?.getTracks().forEach(track => track.stop())
      setDictating(false)
    }
  }

  return <div className="live-chat">
    <div className="live-chat-title"><h1>{handle?.title || 'Chat'}</h1>
      <button onClick={() => void snapshot.refetch()}>Reload conversation</button>
    </div>
    {snapshot.error && <p role="alert">{errorMessage(snapshot.error)}</p>}
    <div className="live-transcript" ref={transcript} onScroll={event => {
      const panel = event.currentTarget
      nearBottom.current = panel.scrollHeight - panel.scrollTop - panel.clientHeight < 80
    }}>
      {displayed.filter(message => message.role === 'user' || message.role === 'assistant').map(message =>
        <article className="live-message" data-role={message.role} key={message.id}>{message.content}</article>)}
      {turnText && <article className="live-message" data-role="assistant" aria-live="polite">{turnText}</article>}
      {turn?.outcome && <p role="status">{turn.outcome}</p>}
      {snapshot.data?.open_requests?.map(prompt =>
        <PromptCard key={prompt.prompt_id} prompt={prompt} onAnswer={decision => answerPrompt(prompt, decision)} />)}
    </div>
    <form className="live-card live-composer" onSubmit={send}>
      <textarea rows={3} aria-label="Message" placeholder="Message Jaeger" value={draft} disabled={submit.isPending}
        onChange={event => { submissionId.current = crypto.randomUUID(); setDraft(event.target.value) }} />
      <div className="live-controls">
        <select aria-label="Model" value={model} onChange={event => {
          submissionId.current = crypto.randomUUID(); setModel(event.target.value)
        }}>
          <option value="">Gateway default{models.data?.active ? ` · ${models.data.active}` : ''}</option>
          {['Local', 'Cloud'].map(group => <optgroup label={group} key={group}>
            {models.data?.models.filter(item =>
              ((item.is_cloud ?? !/^(ollama|omlx|mlx|llama|local)$/i.test(item.provider ?? '')) ? 'Cloud' : 'Local') === group
            ).map(item => <option value={item.id} key={item.id}>{item.label || item.id}</option>)}
          </optgroup>)}
        </select>
        <label className="live-file">Attach<input type="file" multiple aria-label="Attach files" disabled={submit.isPending}
          onChange={event => {
            submissionId.current = crypto.randomUUID()
            setFiles([...event.target.files ?? []].slice(0, 3))
          }} /></label>
        <button type="button" disabled={dictating} onClick={() => void dictate()}>{dictating ? 'Recording…' : 'Dictate'}</button>
        {running && <>
          <button type="button" disabled={control.isPending || !currentGeneration} onClick={() => control.mutate('stop')}>Stop</button>
          <button type="button" disabled={control.isPending || !draft.trim() || !currentGeneration}
            onClick={() => control.mutate('steer')}>Steer</button>
        </>}
        <button type="submit" disabled={!draft.trim() || submit.isPending || !snapshot.data}>{running ? 'Queue' : 'Send'}</button>
      </div>
      {files.length > 0 && <p>{files.map(file => file.name).join(', ')} <button type="button" disabled={submit.isPending}
        onClick={() => { submissionId.current = crypto.randomUUID(); setFiles([]) }}>Remove files</button></p>}
      {(submit.error || control.error || models.error || voiceError) &&
        <p role="alert">{errorMessage(submit.error || control.error || models.error || voiceError)}</p>}
      {snapshot.data?.queued?.length ? <p>{snapshot.data.queued.length} queued</p> : null}
    </form>
  </div>
}
