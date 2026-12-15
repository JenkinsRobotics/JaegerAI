// Pure helpers for the empty-chat welcome area, copied from Hermes's check-in
// (app/discovery/check-in.tsx and first-time-copy.ts): the rows shown when Jaeger gives no
// suggestions, which action label a row carries, and whether the welcome has been dismissed
// in this browser. Nothing here touches the DOM, so the tests run in plain node.

/** localStorage key that records that the person dismissed the welcome in this browser. */
export const WELCOME_DISMISSED_KEY = 'nexus.welcome.dismissed';

/** What a row does when it is clicked: its title goes through the message bar, or the tour reopens. */
export type WelcomeRowKind = 'suggestion' | 'tour';

export type WelcomeRow = {
  /** Stable key for React. */
  id: string;
  /** document, routine or refresh: the icon at the left of the row. */
  glyph: 'document' | 'routine' | 'refresh';
  kind: WelcomeRowKind;
  title: string;
  /** The line under the title, in the mono font. */
  line: string;
};

export const WELCOME_EYEBROW = 'Return visit / Check in';
export const WELCOME_SUBTITLE = 'Keep going with what works, or try something new.';
export const WELCOME_LIST_LABEL = 'Things to try';
export const WELCOME_GOING_WELL = 'Going well';
export const WELCOME_COULD_BE_BETTER = 'Could be better';
export const WELCOME_DISMISS = 'Dismiss';

/** The action label of a row: "Try" for a suggestion, "Open" for the tour (as in Hermes). */
export function actionLabel(kind: WelcomeRowKind): 'Try' | 'Open' {
  return kind === 'tour' ? 'Open' : 'Try';
}

/** Hermes's three rows, used when Jaeger gives no suggestions. */
export const FALLBACK_ROWS: readonly WelcomeRow[] = [
  { id: 'try_video', glyph: 'document', kind: 'suggestion', title: 'Turn a video into a page', line: 'A useful way to save what you learn' },
  { id: 'try_weekly', glyph: 'routine', kind: 'suggestion', title: 'Keep me updated weekly', line: 'Let a routine follow a topic for you' },
  { id: 'open_tour', glyph: 'refresh', kind: 'tour', title: 'Show me around again', line: 'Reopen the product introduction' },
];

/** The tour row, always the last row of the card. */
export const TOUR_ROW: WelcomeRow = FALLBACK_ROWS[2];

/** The description under a suggestion Jaeger provided; Jaeger's suggestions are titles only. */
export function suggestionLine(name: string): string {
  return `Ask ${name} about this`;
}

/**
 * The card's three rows: Jaeger's suggestions as "Try" rows, then the tour as the "Open" row.
 * With no suggestions these are Hermes's three rows exactly.
 */
export function welcomeRows(suggestions: readonly string[], name: string): WelcomeRow[] {
  const titles = suggestions
    .map((text) => text.trim())
    .filter((text) => text.length > 0);
  if (titles.length === 0) return [...FALLBACK_ROWS];
  const own = titles
    .slice(0, FALLBACK_ROWS.length - 1)
    .map((text, index): WelcomeRow => {
      const template = FALLBACK_ROWS[index];
      return { id: `try_${index}`, glyph: template.glyph, kind: 'suggestion', title: text, line: suggestionLine(name) };
    });
  return [...own, TOUR_ROW];
}

/** The smallest part of a Storage the helpers need; window.localStorage has it, and so can a test. */
export type WelcomeStorage = Pick<Storage, 'getItem' | 'setItem' | 'removeItem'>;

/** The browser's localStorage, or null where there is none (private mode, tests, a blocked origin). */
export function welcomeStorage(): WelcomeStorage | null {
  try {
    const store = (globalThis as { localStorage?: WelcomeStorage }).localStorage;
    return store && typeof store.getItem === 'function' ? store : null;
  } catch {
    return null;
  }
}

/** True once the welcome was dismissed in this browser; anything else means it still shows. */
export function isWelcomeDismissed(storage: WelcomeStorage | null): boolean {
  try {
    return storage?.getItem(WELCOME_DISMISSED_KEY) === '1';
  } catch {
    return false;
  }
}

/** Record (or clear) the dismissal for this browser. A missing storage leaves nothing to remember. */
export function setWelcomeDismissed(storage: WelcomeStorage | null, dismissed: boolean): void {
  try {
    if (dismissed) storage?.setItem(WELCOME_DISMISSED_KEY, '1');
    else storage?.removeItem(WELCOME_DISMISSED_KEY);
  } catch {
    // The value could not be kept; the welcome still hides for this visit through state.
  }
}
