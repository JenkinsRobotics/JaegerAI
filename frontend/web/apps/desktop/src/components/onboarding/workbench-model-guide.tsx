import { useStore } from '@nanostores/react'
import { useEffect, useState } from 'react'

import { SetupPreferences } from '@/app/awake/preferences'
import { Button } from '@/components/ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@/components/ui/dialog'
import { gatewayApprovalModes, gatewayApprovalScope, gatewayChoices } from '@/lib/workbench-approvals'
import { usesLocalWorkbench } from '@/lib/workbench-backend'
import { $activeConnectionId } from '@/store/connections'
import { $localApprovals, setApprovalModeForProfile, syncApprovalModeForProfile } from '@/store/approval-mode'
import { queryClient } from '@/lib/query-client'
import type { SetupModel } from '@/lib/workbench-setup'
import type { OnboardingRequest } from '@/store/setup-guide'

type Props = { request: OnboardingRequest; finish: () => Promise<void>; suspend: () => void }

function recommendedModel(models: SetupModel[]) {
  const marked = models.filter(item => item.recommended === true)
  const item = marked.length === 1 ? marked[0] : undefined
  return item?.is_cloud === false && item.available !== false && item.chat_capable !== false ? item.id : ''
}

function SetupPermissions({ request, busy, setBusy }: {
  request: OnboardingRequest; busy: boolean; setBusy: (busy: boolean) => void
}) {
  const local = usesLocalWorkbench(useStore($activeConnectionId))
  const { mode, disabled, saving } = useStore($localApprovals)
  const [error, setError] = useState('')
  if (!local) return null

  // The status bar already syncs this Gateway setting. Share its confirmation
  // and saved value so the first chat and every subsequent chat agree.
  async function update(value?: string) {
    const choice = gatewayChoices.find(item => item === value)
    setBusy(true)
    setError('')
    try {
      if (choice) await setApprovalModeForProfile(request, 'default', choice)
      else await syncApprovalModeForProfile(request, 'default')
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not update permissions.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="grid gap-1.5 text-sm">
      {mode ? <>
        <label className="flex items-center justify-between gap-3">
          Permissions
          <select className="min-w-0 rounded-md border bg-background px-2 py-1" value={mode}
            disabled={busy || saving} onChange={event => void update(event.target.value)}>
            {gatewayChoices.map(item => (
              <option key={item} value={item} disabled={disabled.includes(item)}>{gatewayApprovalModes[item].label}</option>
            ))}
          </select>
        </label>
        <p className="text-xs text-muted-foreground">{gatewayApprovalModes[mode].description} {gatewayApprovalScope}</p>
      </> : <Button variant="outline" type="button" disabled={busy} onClick={() => void update()}>Check permissions</Button>}
      {error && <p role="alert" className="text-destructive">{error}</p>}
    </div>
  )
}

export function WorkbenchModelGuide({ request, finish, suspend }: Props) {
  const [models, setModels] = useState<SetupModel[]>([])
  const [model, setModel] = useState('')
  const [loading, setLoading] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const [busy, setBusy] = useState(false)
  const [editingPermissions, setEditingPermissions] = useState(false)
  const [error, setError] = useState('')
  const [reply, setReply] = useState('')
  const [initiated, setInitiated] = useState(false)
  const [ready, setReady] = useState(false)
  const selected = models.find(item => item.id === model)
  const recommended = recommendedModel(models)

  useEffect(() => {
    let live = true
    setLoading(true)
    setError('')
    setModel('')
    setModels([])
    void request<{ models: SetupModel[]; initiated?: boolean; readyToWake?: string }>('setup.models').then(result => {
      if (!live) return
      setModels(result.models)
      setInitiated(Boolean(result.initiated))
      setReady(Boolean(result.readyToWake))
      setModel(result.readyToWake || recommendedModel(result.models))
    }, () => {
      if (live) setError('Could not load models. Check the Gateway and refresh.')
    }).finally(() => {
      if (live) setLoading(false)
    })
    return () => { live = false }
  }, [refresh, request])

  async function proceed() {
    setBusy(true)
    setError('')
    try {
      if (ready) {
        if (!initiated) {
          await request('setup.wake', { model })
          await queryClient.invalidateQueries({ queryKey: ['jaeger', 'awake'] })
        }
        await finish()
      } else {
        const result = await request<{ reply: string }>('setup.verify_model', { model }, 60000)
        setReply(result.reply)
        setReady(true)
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not complete setup. Try again.')
    } finally {
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={open => { if (!open && !busy && initiated) suspend() }}>
      <DialogContent data-workbench-setup="" showCloseButton={false} bodyClassName="grid gap-4 p-6">
        <DialogTitle>{ready ? initiated ? 'Model connected' : 'Ready to wake Jaeger' : 'Choose a chat model'}</DialogTitle>
        <DialogDescription>
          {ready ? initiated ? model + ' is now the default for new chats.'
            : 'Choose your preferences. Wake Up Jaeger starts his lifetime clock and opens your first chat.'
            : 'Check your connection with a short test message. Your first chat starts after setup.'}
        </DialogDescription>
        {ready ? <p role="status" className="rounded-lg bg-muted p-3 text-sm break-words">{model} · Connected{reply && <> · <span>{reply}</span></>}</p>
          : loading ? <p role="status">Looking for chat models…</p>
          : models.length ? (
            <div className="grid gap-2">
              <label className="grid gap-2 text-sm">
                Model
                <select className="w-full min-w-0 rounded-md border bg-background p-2" disabled={busy} value={model}
                  onChange={event => { setModel(event.target.value); setError('') }}>
                  <option value="">Select a model</option>
                  {[false, true].map(cloud => {
                    const group = models.filter(item => Boolean(item.is_cloud) === cloud)
                    return group.length > 0 && (
                      <optgroup key={String(cloud)} label={cloud ? 'Configured providers' : 'Local models'}>
                        {group.map(item => <option key={item.id} value={item.id}>
                          {[item.provider_label, item.id].filter(Boolean).join(' · ')}{item.id === recommended ? ' (recommended)' : ''}
                        </option>)}
                      </optgroup>
                    )
                  })}
                </select>
              </label>
              {selected && (
                <div data-testid="setup-selected-model" className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                  {selected.id === recommended && (
                    <span className="shrink-0 rounded-full bg-primary/10 px-2 py-0.5 font-medium text-primary">
                      Recommended local model
                    </span>
                  )}
                  <span className="min-w-0 break-all font-mono">{selected.id}</span>
                </div>
              )}
            </div>
          ) : !error && <p className="text-sm">No chat models found. Start Ollama or oMLX with a chat model, or configure a provider on the Gateway. Then refresh.</p>}
        {ready && !initiated && <>
          <SetupPermissions request={request} busy={busy || editingPermissions} setBusy={setEditingPermissions} />
          <SetupPreferences />
        </>}
        {selected?.is_cloud && !ready && <p className="text-sm">This check sends the test prompt to the provider. Usage charges may apply.</p>}
        {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
        <div className="flex flex-wrap justify-end gap-2">
          {ready && !initiated && <Button variant="outline" disabled={busy || editingPermissions} onClick={() => {
            setReady(false)
            setReply('')
            setError('')
          }}>Change model</Button>}
          {!ready && <>
            {initiated && <Button variant="ghost" onClick={suspend} disabled={busy}>Later</Button>}
            <Button variant="outline" onClick={() => setRefresh(n => n + 1)} disabled={busy || loading}>Refresh</Button>
          </>}
          <Button disabled={!selected || busy || editingPermissions} onClick={() => void proceed()}>
            {ready ? initiated ? 'Open chat' : busy ? 'Waking Jaeger…' : 'Wake Up Jaeger'
              : busy ? 'Checking reply…' : 'Verify and use model'}
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  )
}
