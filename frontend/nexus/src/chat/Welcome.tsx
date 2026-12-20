// The empty-chat welcome area, a copy of Hermes's check-in (app/discovery/check-in.tsx): a small mono
// label, a large heading with one line under it, a card of three rows, two answers and a Dismiss link.
import { useEffect, useRef, useState, type ReactNode } from 'react';
import { ChevronRight, FileText, RefreshCw, X, Zap } from 'lucide-react';
import {
  WELCOME_COULD_BE_BETTER,
  WELCOME_DISMISS,
  WELCOME_EYEBROW,
  WELCOME_GOING_WELL,
  WELCOME_LIST_LABEL,
  WELCOME_SUBTITLE,
  actionLabel,
  isWelcomeDismissed,
  setWelcomeDismissed,
  welcomeRows,
  welcomeStorage,
  type WelcomeRow,
} from './welcome-helpers.ts';
import './welcome.css';

export type WelcomeProps = {
  setup?: import('react').ReactNode;
  name: string;
  suggestions: string[];
  onSuggestion: (text: string) => void;
  /** Reopens the product introduction; the "Show me around again" row does nothing without it. */
  onTour?: () => void;
  /** When its value changes, a dismissed welcome shows again. */
  resetKey?: string | number;
};

export function Welcome({ setup, name, suggestions, onSuggestion, onTour, resetKey }: WelcomeProps): ReactNode {
  const [dismissed, setDismissed] = useState(() => isWelcomeDismissed(welcomeStorage()));
  const [firstVisit] = useState(() => {
    try { return Boolean(setup) && !welcomeStorage()?.getItem('jaeger.welcome.seen') }
    catch { return Boolean(setup) }
  })
  useEffect(() => {
    if (firstVisit) {
      try { welcomeStorage()?.setItem('jaeger.welcome.seen', '1') } catch { /* Private browsing */ }
    }
  }, [firstVisit])
  const lastResetKey = useRef(resetKey);

  // A changed resetKey brings the welcome back and forgets the dismissal for this browser.
  useEffect(() => {
    if (lastResetKey.current === resetKey) return;
    lastResetKey.current = resetKey;
    setWelcomeDismissed(welcomeStorage(), false);
    setDismissed(false);
  }, [resetKey]);

  const rows = welcomeRows(suggestions, name);
  const dismiss = () => {
    setWelcomeDismissed(welcomeStorage(), true);
    setDismissed(true);
  };

  // Dismissed: nothing of the welcome shows; the spacer keeps the message bar where it was.
  if (dismissed) return <div className="nx-chat-welcome nx-chat-welcome-dismissed" data-dismissed="" />;

  return (
    <section className="nx-chat-welcome" aria-label={firstVisit ? 'Welcome to JaegerAI' : `How’s ${name} going so far?`}>
      <p className="nx-chat-welcome-eyebrow">{firstVisit ? 'Getting started' : WELCOME_EYEBROW}</p>
      <div className="nx-chat-welcome-heading">
        <h1 className="nx-chat-welcome-title">{firstVisit ? 'Welcome to JaegerAI' : `How’s ${name} going so far?`}</h1>
        <p className="nx-chat-welcome-sub">{firstVisit ? 'Connect a plan, choose what to share and start your first task.' : WELCOME_SUBTITLE}</p>
      </div>
      {setup}
      <ul aria-label={WELCOME_LIST_LABEL} className="nx-chat-welcome-card">
        {rows.map((row) => (
          <li key={row.id}>
            <button
              className="nx-chat-welcome-row"
              type="button"
              onClick={() => (row.kind === 'tour' ? onTour?.() : onSuggestion(row.title))}
              title={row.kind === 'tour' && !onTour ? 'The introduction is not connected yet' : undefined}
            >
              <WelcomeGlyph glyph={row.glyph} />
              <span className="nx-chat-welcome-text">
                <span className="nx-chat-welcome-name">{row.title}</span>
                <span className="nx-chat-welcome-line">{row.line}</span>
              </span>
              <span aria-hidden className="nx-chat-welcome-action">
                {actionLabel(row.kind)}
                <ChevronRight className="nx-chat-welcome-chevron" />
              </span>
            </button>
          </li>
        ))}
      </ul>
      {!firstVisit && <div className="nx-chat-welcome-answers">
        <button type="button" className="nx-chat-welcome-answer nx-chat-welcome-answer-primary" onClick={() => onSuggestion(WELCOME_GOING_WELL)}>
          {WELCOME_GOING_WELL}
        </button>
        <button type="button" className="nx-chat-welcome-answer nx-chat-welcome-answer-secondary" onClick={() => onSuggestion(WELCOME_COULD_BE_BETTER)}>
          {WELCOME_COULD_BE_BETTER}
        </button>
      </div>}
      <button type="button" className="nx-chat-welcome-dismiss" onClick={dismiss}>
        {WELCOME_DISMISS}
        <X aria-hidden className="nx-chat-welcome-close" />
      </button>
    </section>
  );
}

/** The glyph at the left of a row: a document, a routine's spark or a refresh arrow, as Hermes's. */
function WelcomeGlyph({ glyph }: { glyph: WelcomeRow['glyph'] }): ReactNode {
  const cls = 'nx-chat-welcome-glyph';
  if (glyph === 'document') return <FileText aria-hidden className={cls} />;
  if (glyph === 'routine') return <Zap aria-hidden className={cls} />;
  return <RefreshCw aria-hidden className={cls} />;
}
