import { Fragment, useEffect, useRef, useState } from "react";
import { api } from "../api";

type SpellSegment = { kind: "same" | "add" | "fix" | "swap"; text: string };
type SpellOption = { word: string; tip?: string; segments?: SpellSegment[] };
export type SpellIssue = {
  word: string;
  start: number;
  end: number;
  tip: string;
  suggestions: string[];
  segments?: SpellSegment[];
  options?: SpellOption[];
};

function HighlightedWord({ segments = [] }: { segments?: SpellSegment[] }) {
  return <span className="spell-word">{segments.map((segment, index) =>
    segment.kind === "same"
      ? <Fragment key={index}>{segment.text}</Fragment>
      : <mark key={index} className={`spell-hl-${segment.kind}`}>{segment.text}</mark>,
  )}</span>;
}

export function useSpellingCoach(draft: string, setDraft: (text: string) => void) {
  const [enabled, setEnabled] = useState(() => {
    try { return localStorage.getItem("jaeger.webui.spellcoach") !== "off"; } catch { return true; }
  });
  const [issues, setIssues] = useState<SpellIssue[]>([]);
  const [ignored, setIgnored] = useState<string[]>([]);
  const [learning, setLearning] = useState<string[]>([]);
  const [note, setNote] = useState("");
  const request = useRef(0);
  const noteTimer = useRef<number | undefined>(undefined);

  const flash = (message: string) => {
    setNote(message);
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
    noteTimer.current = window.setTimeout(() => setNote(""), 4800);
  };

  useEffect(() => () => {
    if (noteTimer.current) window.clearTimeout(noteTimer.current);
  }, []);

  useEffect(() => {
    const sequence = ++request.current;
    setIssues([]);
    if (!enabled || !draft.trim()) {
      return;
    }
    const timer = window.setTimeout(() => {
      void api<{ issues?: SpellIssue[] }>("/api/spellcheck", { text: draft }).then((result) => {
        if (sequence !== request.current) return;
        const hidden = new Set(ignored);
        setIssues((result.issues || []).filter((issue) => !hidden.has(issue.word.toLowerCase())));
      }, () => {
        if (sequence === request.current) setIssues([]);
      });
    }, 340);
    return () => { ++request.current; window.clearTimeout(timer); };
  }, [draft, enabled, ignored]);

  const replace = (issue: SpellIssue, replacement: string, tip?: string) => {
    setIssues((current) => current.filter((item) => item !== issue));
    if (draft.slice(issue.start, issue.end) !== issue.word) return;
    setDraft(draft.slice(0, issue.start) + replacement + draft.slice(issue.end));
    flash(`${issue.word} → ${replacement}${tip ? ` (${tip})` : ""}`);
  };

  const fixAll = () => {
    const fixes = issues.filter((issue) => issue.suggestions.length).sort((a, b) => b.start - a.start);
    let next = draft;
    let applied = 0;
    for (const issue of fixes) {
      if (next.slice(issue.start, issue.end) === issue.word) {
        next = next.slice(0, issue.start) + issue.suggestions[0] + next.slice(issue.end);
        applied++;
      }
    }
    setDraft(next);
    setIssues([]);
    if (applied) flash(`Fixed ${applied} spelling ${applied === 1 ? "tip" : "tips"}`);
  };

  const ignore = (word: string) => {
    const normalized = word.toLowerCase();
    setIgnored((current) => current.includes(normalized) ? current : [...current, normalized]);
    setIssues((current) => current.filter((issue) => issue.word.toLowerCase() !== normalized));
  };

  const learn = async (word: string) => {
    const normalized = word.toLowerCase();
    if (learning.includes(normalized)) return;
    setLearning((current) => [...current, normalized]);
    try {
      const result = await api<{ learned: boolean }>("/api/spellcheck/learn", { word });
      if (!result.learned) throw new Error("Dictionary unavailable");
      ignore(word);
      flash(`Added "${word}" to your dictionary`);
    } catch {
      flash(`Could not add "${word}" to your dictionary. Try again.`);
    } finally {
      setLearning((current) => current.filter((pending) => pending !== normalized));
    }
  };

  const toggle = () => setEnabled((current) => {
    const next = !current;
    try { localStorage.setItem("jaeger.webui.spellcoach", next ? "on" : "off"); } catch { /* storage is optional */ }
    if (!next) setIssues([]);
    return next;
  });

  return {
    enabled,
    inputProps: { spellCheck: enabled, autoCorrect: enabled ? "on" : "off", autoCapitalize: "sentences" } as const,
    toggle,
    panel: enabled && (issues.length || note) ? <div className="spell-coach" role="region" aria-label="Spelling Coach">
      {issues.length ? <>
        <div className="spell-coach-head">
          <span><strong>Spelling Coach</strong> <small>{issues.length} {issues.length === 1 ? "tip" : "tips"}</small></span>
          {issues.some((issue) => issue.suggestions.length) && <button type="button" onClick={fixAll}>Fix all</button>}
        </div>
        <div className="spell-coach-list">{issues.map((issue, index) => {
          const options = issue.options?.length
            ? issue.options
            : issue.suggestions.map((word) => ({ word, tip: issue.tip, segments: issue.segments }));
          const primary = options[0];
          const learningWord = learning.includes(issue.word.toLowerCase());
          return <div className="spell-pill" key={`${issue.start}-${issue.word}-${index}`}>
            {primary ? <button type="button" className="spell-pill-main" onClick={() => replace(issue, primary.word, primary.tip)}>
              <del>{issue.word}</del><span aria-hidden="true">→</span><HighlightedWord segments={primary.segments}/><small>{primary.tip}</small>
            </button> : <span>{issue.word} · {issue.tip}</span>}
            {options.slice(1, 3).map((option) => <button type="button" key={option.word} onClick={() => replace(issue, option.word, option.tip)}>{option.word}</button>)}
            <button type="button" title={`Add "${issue.word}" to your dictionary`} aria-label={`Add ${issue.word} to dictionary`} disabled={learningWord} onClick={() => void learn(issue.word)}>+</button>
            <button type="button" title={`Ignore "${issue.word}"`} aria-label={`Ignore ${issue.word}`} onClick={() => ignore(issue.word)}>×</button>
          </div>;
        })}</div>
      </> : null}
      {note && <div className="spell-coach-note" role="status">{note}</div>}
    </div> : null,
  };
}
