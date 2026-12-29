// Append review feedback to a chat composer draft without overwriting existing text.
import type { ComposerDraftStore } from '../chat/composer-store.ts';

export function appendReviewDraft(
  store: Pick<ComposerDraftStore, 'update'>,
  sessionId: string | null | undefined,
  content: string,
): void {
  if (!content.trim()) return;
  store.update(sessionId, (draft) => {
    const existing = draft.text;
    if (existing === content || existing.endsWith('\n\n' + content)) return draft;
    const text = existing ? existing + '\n\n' + content : content;
    return { ...draft, text, selectionStart: text.length, selectionEnd: text.length };
  });
}
