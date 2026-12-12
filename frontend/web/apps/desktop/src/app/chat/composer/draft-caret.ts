import { caretOffsetInEditor, composerPlainText, placeCaretAtOffset } from './rich-editor'

// Selection belongs to a document, not a pane. Keep a collapsed caret only
// while its editor is mounted, and never override a deliberate pointer click.
const positions = new WeakMap<HTMLElement, { scope: string; text: string; offset: number }>()

export function saveDraftCaret(editor: HTMLElement, scope: string | null) {
  const selection = window.getSelection()
  positions.delete(editor)
  if (!scope || !selection?.isCollapsed || !editor.contains(selection.anchorNode)) return
  const text = composerPlainText(editor)
  if (text) positions.set(editor, { scope, text, offset: caretOffsetInEditor(editor) })
}

export function forgetDraftCaret(editor: HTMLElement) {
  positions.delete(editor)
}

export function resumeDraftCaret(editor: HTMLElement, scope: string | null) {
  const saved = positions.get(editor)
  positions.delete(editor)
  if (!saved || saved.scope !== scope) return
  // The automatic focus helper places a default end caret during focus.
  queueMicrotask(() => {
    if (document.activeElement === editor && composerPlainText(editor) === saved.text) {
      placeCaretAtOffset(editor, saved.offset)
    }
  })
}
