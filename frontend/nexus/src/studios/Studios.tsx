import { useEffect, useRef, useState, type FormEvent } from 'react';
import {
  ArrowLeft,
  ArrowUpRight,
  Clapperboard,
  Film,
  Image,
  Layers,
  Plus,
  RotateCcw,
  SlidersHorizontal,
} from 'lucide-react';
import { startJob, type Field, type Job, type Studio } from '../gateway/studios.ts';
import { inputValues, latestProjects, readInputs, running, studioItem, type StudioItem } from './model.ts';
import { loadOlder, refreshStudios, useCatalog, useStudios } from './store.ts';
import { Cancel, Preview } from './StudioLinks.tsx';

interface Props {
  item?: StudioItem;
  outputs: boolean;
  session: string;
  active: boolean;
  open: (item: StudioItem) => void;
  go: (page: string, sid?: string) => void;
  browse: (page: 'studios' | 'outputs' | 'plugins') => void;
}

function FieldInput({ field, value, change }: { field: Field; value: string; change: (v: string) => void }) {
  const { name, label, hint, kind, choices, required, maxLength, minLength } = field;
  const common = {
    name,
    required,
    value,
    onChange: (e: { target: { value: string } }) => change(e.target.value),
  };
  return (
    <label className={field.multiline || kind === 'array' ? 'studio-wide' : ''}>
      <span>
        {label}
        {required ? ' *' : ''}
      </span>
      {kind === 'boolean' || choices.length ? (
        <select {...common}>
          <option value="">Default</option>
          {kind === 'boolean' ? (
            <>
              <option value="true">Yes</option>
              <option value="false">No</option>
            </>
          ) : (
            choices.map((c) => <option key={c}>{c}</option>)
          )}
        </select>
      ) : field.multiline || kind === 'array' ? (
        <textarea
          {...common}
          rows={field.multiline ? 7 : 3}
          maxLength={maxLength}
          minLength={minLength}
          placeholder={kind === 'array' ? 'JSON list' : hint}
        />
      ) : (
        <input
          {...common}
          type={kind === 'string' ? 'text' : 'number'}
          min={field.minimum}
          max={field.maximum}
          step={kind === 'integer' ? 1 : 'any'}
          minLength={minLength}
          maxLength={maxLength}
        />
      )}
      {hint && <small>{hint}</small>}
    </label>
  );
}
function Editor({ spec, jobs, project, ...props }: Props & { spec: Studio; jobs: Job[]; project: string }) {
  const related = useCatalog().filter((s) => s.plugin === spec.plugin);
  const [initial, started] = useState<Job>();
  const revisions = jobs.filter((j) => j.project === (project || initial?.project));
  const latest = revisions[0];
  const [values, set] = useState<Record<string, string>>(() => inputValues(latest));
  const [error, report] = useState('');
  const [busy, pending] = useState(false);
  const [revision, choose] = useState('');
  const current = initial && (!latest || initial.created > latest.created) ? initial : latest;
  const job = revisions.find((j) => j.id === revision) ?? current;
  const session = useRef(current?.session ?? props.session);
  const working = current && running(current);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (busy || working) return;
    pending(true);
    report('');
    try {
      const { job } = await startJob(
        spec.id,
        readInputs(spec, values),
        session.current,
        project || initial?.project || '',
      );
      choose('');
      started(job);
      void refreshStudios();
    } catch (e) {
      report(e instanceof Error ? e.message : String(e));
    } finally {
      pending(false);
    }
  }
  const fields = spec.fields.map((f) => (
    <FieldInput
      key={f.name}
      field={f}
      value={values[f.name] ?? ''}
      change={(v) => set((old) => ({ ...old, [f.name]: v }))}
    />
  ));
  const primary = spec.fields.some((f) => f.multiline)
    ? spec.fields.findIndex((f) => f.multiline) + 1
    : fields.length;
  if (project && !latest && !initial)
    return (
      <p>
        This project is outside recent history.{' '}
        <button onClick={() => void loadOlder()}>Load older results</button>
      </p>
    );
  return (
    <>
      <div className="studio-actions">
        <button onClick={() => props.browse('studios')}>
          <ArrowLeft size={15} />
          Studios
        </button>
        {related.length > 1 && (
          <select
            aria-label="Studio tool"
            value={spec.id}
            onChange={(event) => {
              const next = related.find((s) => s.id === event.target.value);
              if (next) props.open(studioItem(next));
            }}
          >
            {related.map((s) => (
              <option key={s.id} value={s.id}>
                {s.action}
              </option>
            ))}
          </select>
        )}
        {session.current && <button onClick={() => props.go('chat', session.current)}>Open chat</button>}
        {current && (
          <button
            onClick={() => {
              if (project) props.open(studioItem(spec));
              else {
                started(undefined);
                set({});
                choose('');
                session.current = props.session;
              }
            }}
          >
            <Plus size={15} />
            New project
          </button>
        )}
      </div>
      <h2>{spec.title}</h2>
      <p>{spec.description}</p>
      <div className="studio-editor">
        <form onSubmit={submit}>
          <div className="studio-fields">{fields.slice(0, primary)}</div>
          {primary < fields.length && (
            <details open={!!spec.fields.slice(primary).some((f) => values[f.name])}>
              <summary>
                <SlidersHorizontal size={15} />
                Direction and options
              </summary>
              <div className="studio-fields">{fields.slice(primary)}</div>
            </details>
          )}
          <div className="studio-actions">
            <button className="studio-primary" disabled={busy || working} type="submit">
              {current ? <RotateCcw size={16} /> : <Clapperboard size={16} />}
              {busy ? 'Starting…' : current ? 'Regenerate' : spec.action}
            </button>
            {working && <Cancel job={current} />}
          </div>
          {error && <p role="alert">{error}</p>}
        </form>
        <section className="studio-review" aria-label="Preview">
          {job ? (
            <>
              <div className="studio-actions">
                <strong>{job.title}</strong>
                {revisions.length > 1 && (
                  <select
                    aria-label="Version"
                    value={job.id}
                    onChange={(e) => {
                      const j = revisions.find((j) => j.id === e.target.value);
                      choose(j?.id ?? '');
                      set(inputValues(j));
                    }}
                  >
                    {revisions.map((j, i) => (
                      <option key={j.id} value={j.id}>
                        Version {revisions.length - i} · {j.status}
                      </option>
                    ))}
                  </select>
                )}
              </div>
              <p role="status">{job.message}</p>
              {running(job) && <progress aria-label={job.message} />}
              {props.active && <Preview job={job} />}
              {job.file && (
                <details>
                  <summary>Production details</summary>
                  <pre>{job.result}</pre>
                </details>
              )}
            </>
          ) : (
            <div className="studio-empty">
              <Film size={32} strokeWidth={1.4} />
              <strong>Preview</strong>
              <span>Your result will appear here.</span>
            </div>
          )}
        </section>
      </div>
    </>
  );
}

export default function Studios(props: Props) {
  const { item, outputs, open, browse, active } = props;
  const { studios, jobs, revision, error, older } = useStudios();
  const [query, search] = useState('');
  useEffect(() => {
    if (active) void refreshStudios();
  }, [active]);
  const spec = studios.find((s) => s.id === item?.id);
  const matches = (text: string) => text.toLowerCase().includes(query.trim().toLowerCase());
  const list = (outputs ? jobs.filter((j) => j.status === 'completed') : latestProjects(jobs)).filter((j) =>
    matches(j.label + ' ' + j.title + ' ' + j.file),
  );
  return (
    <div className="studio-ui studio-page">
      {error && revision && (
        <div role="alert">
          {error} <button onClick={() => void refreshStudios()}>Retry</button>
        </div>
      )}
      {error && !revision ? (
        <div role="alert">
          <p>{error}</p>
          <button onClick={() => void refreshStudios()}>Retry</button>
        </div>
      ) : !revision ? (
        <p role="status">Loading studios…</p>
      ) : item ? (
        spec ? (
          <Editor {...props} spec={spec} jobs={jobs} project={item.project} />
        ) : (
          <p>Enable this plugin in Settings.</p>
        )
      ) : (
        <>
          <div className="studio-actions">
            <h2>{outputs ? 'Studio outputs' : 'Start a project'}</h2>
            <button onClick={() => browse(outputs ? 'studios' : 'outputs')}>
              {outputs ? 'Open studios' : 'View outputs'} <ArrowUpRight size={16} />
            </button>
            {!outputs && <button onClick={() => browse('plugins')}>Browse plugins</button>}
          </div>
          {!outputs && (
            <div className="studio-grid">
              {studios.map((s) => (
                <button className="studio-tile" key={s.id} onClick={() => open(studioItem(s))}>
                  <span>
                    {s.fields.some((f) => f.name === 'prompt') ? <Image size={19} /> : <Layers size={19} />}
                    <ArrowUpRight size={16} />
                  </span>
                  <strong>{s.title}</strong>
                  <small>{s.action}</small>
                </button>
              ))}
              {!studios.length && (
                <p>Install a studio from Extensions and enable it in Settings → Plugins.</p>
              )}
            </div>
          )}
          <div className="studio-actions">
            <h3>{outputs ? 'Saved results' : 'Recent projects'}</h3>
            <input
              type="search"
              aria-label="Find a project"
              placeholder="Search recent work"
              value={query}
              onChange={(e) => search(e.target.value)}
            />
          </div>
          {!list.length && (
            <p>
              {query
                ? 'No matching projects.'
                : outputs
                  ? 'Completed results will appear here.'
                  : 'Start a project here or ask an agent in Chat.'}
            </p>
          )}
          {list.map((j) => {
            const studio = studios.find((s) => s.id === j.studio);
            return (
              <article key={j.id}>
                <div className="studio-actions">
                  <div className="studio-summary">
                    <strong>{j.title}</strong>
                    <small>
                      {j.label} · {new Date(j.created / 1000).toLocaleString()} · {j.status}
                    </small>
                  </div>
                  {running(j) && studio && <Cancel job={j} />}
                  {studio ? (
                    <button onClick={() => open(studioItem(studio, j.project, j.title))}>Open project</button>
                  ) : (
                    <button onClick={() => props.go('settings:plugins')}>Manage plugin</button>
                  )}
                </div>
                {outputs && <Result job={j} />}
              </article>
            );
          })}
          {older && <button onClick={() => void loadOlder()}>Load older results</button>}
        </>
      )}
    </div>
  );
}
function Result({ job }: { job: Job }) {
  const [show, set] = useState(false);
  return (
    <details onToggle={(e) => set(e.currentTarget.open)}>
      <summary>{job.file || 'View result'}</summary>
      {show && <Preview job={job} />}
    </details>
  );
}
