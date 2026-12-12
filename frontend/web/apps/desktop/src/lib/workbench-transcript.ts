import type { ThreadMessage } from '@assistant-ui/react'

import { type Fields, WorkbenchRequestError } from './workbench-backend'

export const unfinishedVerdicts = new Set([
  'interrupted', 'cancelled', 'incomplete', 'failed', 'error', 'loop_halted', 'budget_exhausted', 'outcome_unknown'
])

export const LOCAL_HISTORY_NOTICE = 'Local chats keep the original exchange. Send a new message to continue.'

export const localRewriteCommand = (text: string) => /^\s*\/(?:branch|fork|undo|rewind|retry|regenerate|edit)(?:\s|$)/i.test(text)

/** Reject history operations before the adapter can accidentally turn one into a plain send or creation. */
export function guardLocalTranscript(method: string, params: Fields) {
  const raw = params.payload ?? params.patch
  const patch = raw && typeof raw === 'object' ? raw as Fields : params
  const blocked =
    /^session\.(?:rewind|branch(?:_stored|_whole)?|fork|retry|edit)$/.test(method) ||
    (method === 'prompt.submit' && Object.keys(params).some(key => key.startsWith('truncate_before_') ||
      ['confirm_truncate', 'confirm_empty_truncate', 'confirm_deep_truncate', 'rebind_survivor_row_ids'].includes(key))) ||
    (method === 'session.create' && (params.parent_session_id || (Array.isArray(params.messages) && params.messages.length))) ||
    (method === 'session.mutate' && (
      ['branch', 'rewind', 'retry', 'undo', 'edit', 'regenerate'].includes(String(params.operation ?? patch.operation)) ||
      'target_message_id' in patch || 'through_message_id' in patch
    ))

  if (blocked) throw new WorkbenchRequestError(LOCAL_HISTORY_NOTICE, 501)
}

/** Reuse text only. The user must review the draft and explicitly send a new turn. */
export function plainPrompt(message: ThreadMessage | undefined): string | null {
  if (!message || message.role !== 'user' || message.attachments?.length || message.content.some(part => part.type !== 'text')) return null
  const refs = message.metadata?.custom?.attachmentRefs
  if (refs != null && (!Array.isArray(refs) || refs.length)) return null

  const text = message.content.map(part => part.type === 'text' ? part.text : '').join('\n').trim()

  return text && !text.startsWith('/') && !/@(?:file|image):/i.test(text) ? text : null
}

export function interruptedPrompt(messages: readonly ThreadMessage[], messageId: string): string | null {
  const tail = messages.at(-1)
  if (tail?.role !== 'assistant' || tail.id !== messageId || tail.metadata?.custom?.interrupted !== true ||
    tail.content.some(part => part.type !== 'text' && part.type !== 'reasoning')) return null
  return plainPrompt(messages.at(-2))
}
