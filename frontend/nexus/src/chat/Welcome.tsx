import { useEffect, useRef, type ReactNode } from 'react';
import { ChevronRight, FileText, RefreshCw, X, Zap } from 'lucide-react';
import {
  WELCOME_COULD_BE_BETTER, WELCOME_GOING_WELL, WELCOME_LIST_LABEL,
  actionLabel, welcomeRows, type WelcomeRow,
} from './welcome-helpers.ts';
import './welcome.css';

export function Welcome({name}: {name: string}) {
  return (
    <section className="nx-chat-start" aria-label="New chat">
      <h1>Welcome back.</h1>
      <p>What would you like {name} to work on?</p>
    </section>
  );
}

type Options = {
  name: string;
  suggestions: string[];
  onSuggestion: (text: string) => void;
  onTour: () => void;
  onClose: () => void;
  children: ReactNode;
};

export function WelcomeOptions({ name, suggestions, onSuggestion, onTour, onClose, children }: Options) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const panel = dialog.current!;
    panel.showModal();
    return () => panel.close();
  }, []);
  const rows = welcomeRows(suggestions, name);
  return (
    <dialog className="nx-chat-welcome" ref={dialog} onCancel={onClose} aria-label="Setup and suggestions">
      <header>
        <h2>Setup and suggestions</h2>
        <button type="button" aria-label="Close setup and suggestions" onClick={onClose}><X size={18}/></button>
      </header>
      {children}
      <p>Choose a suggestion to edit in your message.</p>
      <ul aria-label={WELCOME_LIST_LABEL} className="nx-chat-welcome-card">
        {rows.map((row) => (
          <li key={row.id}>
            <button
              className="nx-chat-welcome-row"
              type="button"
              onClick={() => (row.kind === 'tour' ? onTour() : onSuggestion(row.title))}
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
      <p>How’s {name} going so far?</p>
      <div className="nx-chat-welcome-answers">
        <button type="button" className="nx-chat-welcome-answer nx-chat-welcome-answer-primary" onClick={() => onSuggestion(WELCOME_GOING_WELL)}>
          {WELCOME_GOING_WELL}
        </button>
        <button type="button" className="nx-chat-welcome-answer nx-chat-welcome-answer-secondary" onClick={() => onSuggestion(WELCOME_COULD_BE_BETTER)}>
          {WELCOME_COULD_BE_BETTER}
        </button>
      </div>
    </dialog>
  );
}

function WelcomeGlyph({ glyph }: { glyph: WelcomeRow['glyph'] }): ReactNode {
  const cls = 'nx-chat-welcome-glyph';
  if (glyph === 'document') return <FileText aria-hidden className={cls} />;
  if (glyph === 'routine') return <Zap aria-hidden className={cls} />;
  return <RefreshCw aria-hidden className={cls} />;
}
