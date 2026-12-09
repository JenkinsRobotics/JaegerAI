import { useEffect, useRef, useState, type CSSProperties } from "react";
import { AlertTriangle, BookOpen, ChevronRight, Plus } from "lucide-react";
import {
  combineWork,
  localDate,
  matchesView,
  needs,
  sourceKey,
  summarizeFocus,
  type Coaching,
  type ReviewData,
  type WorkItem,
  type WorkSource,
} from "./workReviewModel";
import "./work-review.css";

const views = [
  ["today", "Today"], ["inbox", "Inbox"], ["next", "Next"], ["waiting", "Waiting"], ["all", "All work"],
];
const dispositions = [
  ["next", "Next action"], ["waiting", "Waiting"], ["inbox", "Keep in inbox"],
  ["reference", "Save as reference"], ["archived", "Archive"], ["done", "Done"],
];
const sourceNames = { capture: "Captured here", reminder: "Apple Reminders", goal: "Goal", task: "Chat task", plan: "Workflow" };
const tierColors = ["#9771d4", "#537fbe", "#428e91", "#aa7954", "#729153"];
type AppleReminder = { id: string; title: string; due?: string };

function isGuided(style: Coaching["style"] | undefined, reviewedCount: number) {
  return style === "guided" || (style === "adaptive" && reviewedCount < 3);
}

async function request<T>(path: string, body?: object, signal?: AbortSignal): Promise<T> {
  const response = await fetch(path, {
    cache: "no-store",
    signal,
    ...(body ? { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) } : {}),
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data?.ok) throw new Error(data?.error || "Work review requires the updated local Gateway.");
  return data;
}

export function WorkReviewPanel({
  baseUrl = "",
  sources,
  onCoachDraft,
}: {
  baseUrl?: string;
  sources: WorkSource[];
  onCoachDraft: (text: string) => void;
}) {
  const [data, setData] = useState<ReviewData>();
  const [error, setError] = useState("");
  const [view, setView] = useState("today");
  const [area, setArea] = useState("");
  const [tier, setTier] = useState("");
  const [days, setDays] = useState(30);
  const [editor, setEditor] = useState<WorkItem | null>(null);
  const [capture, setCapture] = useState("");
  const [pending, setPending] = useState(false);
  const [minutes, setMinutes] = useState("30");
  const [focusDate, setFocusDate] = useState(localDate);
  const [review, setReview] = useState<Coaching | null>(null);
  const [areaText, setAreaText] = useState("");
  const [notice, setNotice] = useState("");
  const [lists, setLists] = useState<string[] | null>(null);
  const [selectedList, setSelectedList] = useState("");
  const [reminders, setReminders] = useState<WorkSource[]>([]);
  const editorForm = useRef<HTMLFormElement>(null);
  const focusMinutes = useRef<HTMLInputElement>(null);
  const focusDay = useRef<HTMLInputElement>(null);
  const editorKey = editor ? sourceKey(editor) : review ? "weekly-review" : "";

  useEffect(() => {
    if (editorKey) editorForm.current?.scrollIntoView({ block: "nearest" });
  }, [editorKey]);

  useEffect(() => {
    const controller = new AbortController();
    request<ReviewData>(`${baseUrl}/v1/work/review`, undefined, controller.signal).then(setData, (failure) => {
      if (!controller.signal.aborted) setError(failure.message);
    });
    return () => controller.abort();
  }, [baseUrl]);

  async function perform<T>(action: () => Promise<T>, apply: (value: T) => void) {
    setPending(true);
    setError("");
    setNotice("");
    try { apply(await action()); }
    catch (failure) { setError((failure as Error).message); }
    finally { setPending(false); }
  }

  const save = (body: object, after: (next: ReviewData) => void) =>
    perform(() => request<ReviewData>(`${baseUrl}/v1/work/review`, body), (next) => {
      setData(next);
      after(next);
    });

  const items = combineWork([...sources, ...reminders], data?.items ?? []);
  const projects = sources.filter((source) => source.kind === "goal" || source.kind === "plan");
  const focus = summarizeFocus(data?.focus ?? [], days);
  const today = localDate();
  const risks = items
    .filter((item) => item.risk && !["done", "reference", "archived"].includes(item.state))
    .sort((a, b) => (a.due || "9999").localeCompare(b.due || "9999"));
  const pyramidItems = items.filter((item) => !["archived", "reference"].includes(item.state));
  const filtered = (tier ? pyramidItems : items).filter(
    (item) => matchesView(item, view, today) && (!area || area === item.area) && (!tier || (tier === "unassigned" ? !item.need : tier === item.need)),
  );
  const coaching = data?.coaching;
  const reviewedCount = data?.items.filter((item) => item.reviewed_at !== null).length ?? 0;
  const guided = isGuided(coaching?.style, reviewedCount);

  const edit = (item: WorkItem) => {
    setReview(null);
    setMinutes("30");
    setFocusDate(today);
    setEditor({ ...item, state: item.state === "unfiled" ? "inbox" : item.state });
  };
  const update = (field: keyof WorkItem, value: string) => setEditor((current) => (current ? { ...current, [field]: value } : null));
  const openReview = () => {
    if (!coaching) return;
    setEditor(null);
    setReview(coaching);
    setAreaText(coaching.areas.join("\n"));
  };
  function draftGuide() {
    if (!review) return;
    const style = isGuided(review.style, reviewedCount) ? "Use one short worked example when helpful." : "Keep prompts brief.";
    const text = [
      "Help me review work one item at a time. Do not file, schedule, or act without asking.",
      "Ask for a next action. Explain whether it is a finite project or an ongoing area. Offer a needs label only if I want one.",
      "Use recorded focus as a conversation starter. Ask about risks I identify and when they need attention.",
      style,
      review.instructions ? "My teaching preference: " + review.instructions : "",
    ]
      .filter(Boolean)
      .join("\n");
    onCoachDraft(text);
  }
  const savedEditor = data?.items.find((item) => editor && sourceKey(item) === sourceKey(editor));
  function logFocus() {
    if (!editor || !focusMinutes.current?.reportValidity() || !focusDay.current?.reportValidity()) return;
    void save(
      {
        action: "focus",
        kind: editor.kind,
        source_id: editor.source_id,
        minutes: Number(minutes),
        entry_id: crypto.randomUUID(),
        ...(focusDate === today ? {} : { recorded_at: new Date(focusDate + "T12:00:00").getTime() / 1000 }),
      },
      () => setNotice("Focus recorded using the saved life area and need."),
    );
  }

  return (
    <section className="work-review" aria-label="Life and work">
      {error && <p className="review-feedback" role="alert">{error}</p>}
      {notice && <p className="review-feedback" role="status">{notice}</p>}
      {!!risks.length && (
        <section className="review-risks" aria-label="Risks needing attention">
          <h2><AlertTriangle size={17} aria-hidden="true" /> Risks needing attention</h2>
          {risks.map((item) => (
            <button type="button" key={sourceKey(item)} onClick={() => edit(item)}>
              <strong>{item.title}</strong>
              <span>{item.risk}</span>
              <span>{item.due ? (item.due < today ? "Overdue · " : "Due · ") + item.due : "No date set"}</span>
            </button>
          ))}
        </section>
      )}
      <div className="review-board">
        <section className="review-queue" aria-label="Work inbox and actions">
          <div className="review-controls">
            <div className="review-views" aria-label="Work view">
              {views.map(([id, name]) => (
                <button type="button" key={id} aria-pressed={view === id} onClick={() => { setView(id); setTier(""); }}>{name}</button>
              ))}
            </div>
            <select aria-label="Filter by life area" value={area} onChange={(e) => setArea(e.target.value)}>
              <option value="">All life areas</option>
              {[...new Set([...(coaching?.areas ?? []), ...items.flatMap((i) => (i.area ? [i.area] : []))])].map((name) => (
                <option key={name}>{name}</option>
              ))}
            </select>
          </div>
          <form
            className="review-capture"
            onSubmit={(event) => {
              event.preventDefault();
              if (!capture.trim() || pending) return;
              void save({ action: "capture", source_id: crypto.randomUUID(), title: capture.trim() }, () => {
                setCapture(""); setView("inbox"); setTier(""); setArea("");
              });
            }}
          >
            <input aria-label="Capture a thought or task" placeholder="Capture a thought or task…" value={capture} maxLength={400} onChange={(e) => setCapture(e.target.value)} />
            <button type="submit" className="ghost" disabled={!capture.trim() || pending || !data}>
              <Plus size={15} aria-hidden="true" /> Capture
            </button>
          </form>
          {view === "inbox" && (
            <div className="review-import">
              <button type="button" className="work-chat-link" disabled={pending} onClick={() => void perform(() => request<{ lists: string[] }>(`${baseUrl}/v1/work/apple-reminders`), (v) => setLists(v.lists))}>
                Choose an Apple Reminders list
              </button>
              {lists && (
                <select
                  aria-label="Apple Reminders list"
                  value={selectedList}
                  disabled={pending}
                  onChange={(event) => {
                    const name = event.target.value;
                    setSelectedList(name);
                    setReminders([]);
                    if (name) {
                      void perform(
                        () => request<{ reminders: AppleReminder[] }>(`${baseUrl}/v1/work/apple-reminders?list=${encodeURIComponent(name)}`),
                        (value) => setReminders(value.reminders.filter((i) => i.id && i.title).map((i) => ({ kind: "reminder", source_id: i.id, title: i.title, due: i.due?.slice(0, 10) }))),
                      );
                    }
                  }}
                >
                  <option value="">Select an open list</option>
                  {lists.map((name) => <option key={name}>{name}</option>)}
                </select>
              )}
            </div>
          )}
          {tier && (
            <p className="review-filter">
              Showing {needs.find((need) => need.id === tier)?.name ?? "unassigned work"}
              <button type="button" className="work-chat-link" onClick={() => setTier("")}>Clear filter</button>
            </p>
          )}
          <ul className="review-items" tabIndex={0} aria-label="Review items">
            {filtered.map((item) => (
              <li key={sourceKey(item)}>
                <button type="button" onClick={() => edit(item)} disabled={!data}>
                  <span>
                    <strong>{item.next_action || item.title}</strong>
                    <small>{[item.area, projects.find((p) => sourceKey(p) === item.project)?.title, sourceNames[item.kind], item.due].filter(Boolean).join(" · ")}</small>
                  </span>
                  <ChevronRight size={15} aria-hidden="true" />
                </button>
              </li>
            ))}
          </ul>
          {!filtered.length && <p className="work-empty">{view === "today" ? "Nothing due today. Check Inbox or Next for more." : "Nothing in this view yet."}</p>}
        </section>
        <section className="focus-card" aria-labelledby="work-pyramid">
          <header>
            <h2 id="work-pyramid">Needs pyramid</h2>
            <select aria-label="Focus period" value={days} onChange={(e) => setDays(Number(e.target.value))}>
              <option value={7}>Last 7 days</option><option value={30}>Last 30 days</option><option value={90}>Last 90 days</option>
            </select>
          </header>
          <p>Color shows where you logged time. Select a layer to see its goals, plans, and tasks.</p>
          <div className="focus-pyramid">
            {needs.map((need, i) => {
              const count = pyramidItems.filter((item) => item.need === need.id).length;
              const time = focus.tiers.get(need.id) ?? 0;
              return (
                <button
                  type="button"
                  key={need.id}
                  aria-pressed={tier === need.id}
                  onClick={() => { setView("all"); setArea(""); setTier(tier === need.id ? "" : need.id); }}
                  style={{ "--tier-color": tierColors[i], "--tier-width": 58 + i * 10.5 + "%", "--tier-strength": (time ? 25 + Math.round((time / focus.total) * 65) : 0) + "%" } as CSSProperties}
                >
                  <strong>{need.name}</strong>
                  <small>{count} {count === 1 ? "item" : "items"} · {time} min</small>
                </button>
              );
            })}
          </div>
          <div className="focus-meta">
            <button type="button" className="work-chat-link" aria-pressed={tier === "unassigned"} onClick={() => { setView("all"); setArea(""); setTier((c) => (c === "unassigned" ? "" : "unassigned")); }}>
              Unassigned ({pyramidItems.filter((item) => !item.need).length})
            </button>
            <button type="button" className="work-chat-link" onClick={openReview} disabled={!data}>
              <BookOpen size={14} aria-hidden="true" /> Weekly review
            </button>
          </div>
          {focus.total ? (
            <ul className="focus-areas" tabIndex={0} aria-label="Recorded time by life area">
              {focus.areas.map(([name, amount]) => <li key={name}><span>{name}</span><strong>{amount} min</strong></li>)}
            </ul>
          ) : (
            <p className="work-empty">No focus logged in this period. Open an item to record time.</p>
          )}
        </section>
      </div>
      {editor && (
        <form
          ref={editorForm}
          className="review-editor"
          aria-label="Review a work item"
          onSubmit={(event) => {
            event.preventDefault();
            void save({ action: "review", ...editor }, (next) => {
              setEditor(next.items.find((item) => sourceKey(item) === sourceKey(editor)) ?? null);
              setNotice("Review saved.");
            });
          }}
        >
          <header><div><small>{sourceNames[editor.kind]}</small><h2>{editor.title}</h2></div><button type="button" className="ghost" onClick={() => setEditor(null)}>Close</button></header>
          <label>What is the next thing you can do?
            <input maxLength={400} value={editor.next_action} onChange={(e) => update("next_action", e.target.value)} placeholder="Start with a verb" />
            {guided && <small>GTD turns a vague commitment into a step you can take.</small>}
          </label>
          <div className="review-fields">
            <label>What should happen to it?
              <select value={editor.state} onChange={(e) => update("state", e.target.value)}>
                {dispositions.map(([id, name]) => <option key={id} value={id}>{name}</option>)}
              </select>
            </label>
            <label>Which part of life does it belong to?
              <select value={editor.area} onChange={(e) => update("area", e.target.value)}>
                <option value="">Unfiled</option>
                {[...new Set([...(coaching?.areas ?? []), ...(editor.area ? [editor.area] : [])])].map((name) => <option key={name}>{name}</option>)}
              </select>
            </label>
            <label>Why does it matter? (Optional)
              <select value={editor.need} onChange={(e) => update("need", e.target.value)}>
                <option value="">No needs label</option>{needs.map((n) => <option value={n.id} key={n.id}>{n.name}</option>)}
              </select>
            </label>
            {editor.kind !== "goal" && editor.kind !== "plan" && (
              <label>Which finite project or goal does it move forward? (Optional)
                <select value={editor.project} onChange={(e) => update("project", e.target.value)}>
                  <option value="">Standalone work</option>
                  {editor.project && !projects.some((p) => sourceKey(p) === editor.project) && <option value={editor.project}>Previously linked project</option>}
                  {projects.map((p) => <option key={sourceKey(p)} value={sourceKey(p)}>{p.title}</option>)}
                </select>
              </label>
            )}
            <label>Due date <input type="date" value={editor.due} onChange={(e) => update("due", e.target.value)} /></label>
          </div>
          {guided && <small>PARA separates projects you can finish from areas you keep up over time. Resources support work, and Archive keeps inactive material. Needs can explain why the work matters to you.</small>}
          <label>What’s at risk if this slips? (Optional)
            <input maxLength={400} value={editor.risk} onChange={(e) => update("risk", e.target.value)} placeholder="Example: Housing paperwork expires" />
          </label>
          <div className="review-actions">
            <button type="submit" className="ghost" disabled={pending}>Save review</button>
            {savedEditor?.area && savedEditor.need && (
              <div className="review-log">
                <label>Focus minutes <input ref={focusMinutes} type="number" min={1} max={1440} value={minutes} onChange={(e) => setMinutes(e.target.value)} /></label>
                <label>Focus date <input ref={focusDay} type="date" value={focusDate} max={today} onChange={(e) => setFocusDate(e.target.value)} /></label>
                <button type="button" className="ghost" disabled={pending || !minutes || !focusDate || editor.area !== savedEditor.area || editor.need !== savedEditor.need} onClick={logFocus}>Log focus</button>
              </div>
            )}
          </div>
        </form>
      )}
      {review && (
        <form
          ref={editorForm}
          className="review-editor"
          aria-label="Weekly review"
          onSubmit={(event) => {
            event.preventDefault();
            void save(
              { action: "coaching", style: review.style, instructions: review.instructions, reviewed: true, areas: areaText.split("\n").map((n) => n.trim()).filter(Boolean) },
              () => { setReview(null); setNotice("Weekly review and coaching preferences saved."); },
            );
          }}
        >
          <header><h2>Weekly review</h2><button type="button" className="ghost" onClick={() => setReview(null)}>Close</button></header>
          <p>{focus.areas.length ? <>Most recorded time in this period: <strong>{focus.areas[0][0]}</strong>. What do you want to make room for next?</> : "What took your attention this week? What would you like to make room for next?"}</p>
          <label>Coaching style<select value={review.style} onChange={(e) => setReview({ ...review, style: e.target.value as Coaching["style"] })}>
            <option value="adaptive">Adapt after three reviewed items</option><option value="guided">Keep the examples</option><option value="brief">Keep prompts brief</option>
          </select></label>
          <label>What should Jaeger do differently when guiding you?<textarea maxLength={500} rows={2} value={review.instructions} onChange={(e) => setReview({ ...review, instructions: e.target.value })} /></label>
          <label>Your life areas (one per line)<textarea rows={5} value={areaText} onChange={(e) => setAreaText(e.target.value)} /></label>
          <div className="review-actions"><button type="submit" className="ghost" disabled={pending}>Save weekly review</button><button type="button" className="work-chat-link" onClick={draftGuide}>Draft a coaching chat</button></div>
        </form>
      )}
    </section>
  );
}
