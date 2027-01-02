import { memo, useEffect, useState } from 'react';
import { ArrowUpRight, X, Play, RotateCcw } from 'lucide-react';
import { cancelJob, startJob, studioFile, type Job } from '../gateway/studios.ts';
import { useStudios, refreshStudios, openStudio, useCatalog } from './store.ts';
import { running } from './model.ts';
import './studios.css';

export function StudioLinks({ plugin }: { plugin: string }) {
  const studio = useCatalog().find((s) => s.plugin === plugin);
  if (!studio) return null;
  return (
    <button
      className="studio-launch"
      type="button"
      aria-label={'Open ' + studio.title + ' in Work'}
      onClick={() => openStudio(studio)}
    >
      Open in Work <ArrowUpRight size={14} />
    </button>
  );
}

export function Preview({ job }: { job: Job }) {
  const src = studioFile(job.id);
  if (!job.file) return job.result ? <pre>{job.result}</pre> : null;
  return (
    <>
      {/\.(mp4|webm)$/i.test(job.file) ? (
        <video src={src} preload="metadata" controls playsInline aria-label={job.title} />
      ) : job.file.endsWith('.wav') ? (
        <audio src={src} controls preload="none" />
      ) : (
        <img src={src} alt={job.title} />
      )}
      <a href={src} download={job.file}>
        Save {job.file}
      </a>
    </>
  );
}

export function Cancel({ job }: { job: Job }) {
  const [error, set] = useState('');
  return (
    <>
      <button
        type="button"
        disabled={job.status === 'stopping'}
        onClick={() => {
          void cancelJob(job.id)
            .then(refreshStudios)
            .catch((e) => set(e.message));
        }}
      >
        Cancel
      </button>
      {error && <span role="alert">{error}</span>}
    </>
  );
}

export const StudioCard = memo(function StudioCard({
  session,
  tool,
}: {
  session: string | null;
  tool?: string;
}) {
  const { jobs, studios } = useStudios();
  const [hidden, hide] = useState('');
  const [preview, show] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  useEffect(() => {
    if (!session) return;
    const timer = setTimeout(refreshStudios, tool ? 350 : 0);
    return () => clearTimeout(timer);
  }, [session, tool]);
  const job = session
    ? jobs.find((j) => j.session === session && studios.some((s) => s.id === j.studio))
    : undefined;
  const spec = studios.find((s) => s.id === job?.studio);
  if (!job || !spec || hidden === job.id) return null;
  async function regenerate(j: Job) {
    setBusy(true);
    setError('');
    try {
      await startJob(j.studio, j.inputs, j.session, j.project);
      void refreshStudios();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  }
  return (
    <aside className="studio-ui studio-card" aria-label="Studio activity">
      <div className="studio-actions">
        <div className="studio-summary">
          <strong>
            {job.label} · {job.title}
          </strong>
          <span role="status">{job.message}</span>
        </div>
        {job.status === 'completed' && (
          <button
            type="button"
            aria-expanded={preview === job.id}
            onClick={() => show(preview === job.id ? '' : job.id)}
          >
            <Play size={14} />
            Preview
          </button>
        )}
        {running(job) ? (
          <Cancel job={job} />
        ) : (
          <button type="button" disabled={busy} onClick={() => void regenerate(job)}>
            <RotateCcw size={14} />
            Regenerate
          </button>
        )}
        <button type="button" onClick={() => openStudio(spec, job.project, job.title)}>
          Open in Work <ArrowUpRight size={15} />
        </button>
        <button type="button" aria-label="Dismiss studio activity" onClick={() => hide(job.id)}>
          <X size={14} />
        </button>
      </div>
      {error && <p role="alert">{error}</p>}
      {preview === job.id && <Preview job={job} />}
    </aside>
  );
});
