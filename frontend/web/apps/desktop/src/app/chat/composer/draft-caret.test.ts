// @vitest-environment jsdom
import { afterEach, expect, it } from 'vitest'

import { forgetDraftCaret, resumeDraftCaret, saveDraftCaret } from './draft-caret'
import { caretOffsetInEditor, placeCaretAtOffset, RICH_INPUT_SLOT } from './rich-editor'

function editor() {
  const node = document.createElement('div')
  node.dataset.slot = RICH_INPUT_SLOT
  node.tabIndex = 0
  node.textContent = 'First 👋 draft'
  document.body.append(node)
  node.focus()
  placeCaretAtOffset(node, 8)
  saveDraftCaret(node, 'first')
  placeCaretAtOffset(node, 0)
  return node
}

afterEach(() => document.body.replaceChildren())

it('resumes a mounted draft at the prior caret after keyboard focus returns', async () => {
  const node = editor()
  resumeDraftCaret(node, 'first')
  await Promise.resolve()
  expect(caretOffsetInEditor(node)).toBe(8)
})

it.each(['pointer', 'changed', 'other', 'hidden'])('does not override a %s selection', async reason => {
  const node = editor()
  if (reason === 'pointer') forgetDraftCaret(node)
  if (reason === 'changed') node.textContent = 'Edited draft'
  placeCaretAtOffset(node, 1)
  resumeDraftCaret(node, reason === 'other' ? 'second' : 'first')
  const visible = reason === 'hidden' ? editor() : node
  placeCaretAtOffset(visible, 1)
  await Promise.resolve()
  expect(document.activeElement).toBe(visible)
  expect(caretOffsetInEditor(visible)).toBe(1)
})
