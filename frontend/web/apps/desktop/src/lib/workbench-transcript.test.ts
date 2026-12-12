// @vitest-environment jsdom
import type { ThreadMessage } from '@assistant-ui/react'
import { expect, it } from 'vitest'

import type { SessionMessage } from '@/types/hermes'
import { toChatMessages } from './chat-messages'
import { messageRows } from './workbench-sessions'
import { interruptedPrompt, plainPrompt } from './workbench-transcript'

const question = { id: 'q', role: 'user', content: [{ type: 'text', text: 'What happened?' }] } as ThreadMessage
const answer = { id: 'a', role: 'assistant', content: [], metadata: { custom: { interrupted: true } } } as unknown as ThreadMessage

it('offers text from an interrupted plain turn and excludes tools, commands, attachments and later turns', () => {
  expect(interruptedPrompt([question, answer], 'a')).toBe('What happened?')
  expect(interruptedPrompt([question, answer, question], 'a')).toBeNull()
  expect(interruptedPrompt([question, { ...answer, content: [{ type: 'tool-call' }] } as ThreadMessage], 'a')).toBeNull()
  expect(plainPrompt({ ...question, content: [{ type: 'text', text: '  /retry' }] } as ThreadMessage)).toBeNull()
  expect(plainPrompt({ ...question, attachments: [{ id: 'image' }] } as ThreadMessage)).toBeNull()
})

it('preserves the original stopped reply and receipt identity after hydration', () => {
  const stored = messageRows([
    { id: 6, created_at: 1, role: 'user', content: 'What happened?' },
    { id: 7, created_at: 2, role: 'assistant', content: 'Partial reply', metadata: { verdict: 'interrupted' } }
  ])
  const messages = toChatMessages(stored as SessionMessage[])
  expect(messages).toHaveLength(2)
  expect(messages[1]).toMatchObject({ rowId: 7, interrupted: true, parts: [{ type: 'text', text: 'Partial reply' }] })
})
