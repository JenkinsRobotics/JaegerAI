import { useAuiState } from '@assistant-ui/react'

import { requestComposerInsertAcked } from '@/app/chat/composer/focus'
import { useComposerScope } from '@/app/chat/composer/scope'
import { Tip } from '@/components/ui/tooltip'
import { interruptedPrompt, plainPrompt } from '@/lib/workbench-transcript'
import { notify } from '@/store/notifications'

import { useTranscriptWindow } from './transcript-window'

/** An editable copy keeps the original exchange and never submits a tool or message. */
export function PromptCopy({ retry = false }: { retry?: boolean }) {
  const { target } = useComposerScope()
  const { isHistorical } = useTranscriptWindow()
  const text = useAuiState(s => {
    if (s.thread.isRunning) return null
    return retry ? interruptedPrompt(s.thread.messages, s.message.id) : plainPrompt(s.message)
  })

  if (!text || isHistorical) return null

  async function insert() {
    if (text && !await requestComposerInsertAcked(text, { mode: 'block', target })) {
      notify({ kind: 'warning', message: 'Open this chat’s composer to reuse the prompt.' })
    }
  }

  return (
    <Tip label="Copy the text into this chat’s draft. Review it before sending a new message.">
      <button
        className="text-xs text-muted-foreground hover:text-foreground hover:underline"
        onClick={() => void insert()}
        type="button"
      >
        {retry ? 'Retry as draft' : 'Edit a copy'}
      </button>
    </Tip>
  )
}
