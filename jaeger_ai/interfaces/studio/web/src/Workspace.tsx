/** Agent space is a view of the robot's actual workspace and primary work queue. */
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { api } from "./api";
import { Icon } from "./app-shell/AppShell";
import { ReplyMarkdown } from "./ReplyMarkdown";
import "./workspace.css";
import { readWorkspaceDraft, keepWorkspaceDraft, type OpenFile } from "./workspaceDraft";
import {TaskReceipt} from './work/TaskReceipt';
import {type Task, type Goal, type Work, running} from './work/types';

type File = { path: string; size: number; modified: number };
const size = (n: number) => n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`;
const when = (n: number) => new Date(n * 1000).toLocaleString([], {month:"short", day:"numeric", hour:"numeric", minute:"2-digit"});
const download = (path: string) => `/api/workspace/download?path=${encodeURIComponent(path)}`;

export type WorkspaceView = "files" | "tasks" | "goals";
const workspaceViews = [["files", "Files"], ["tasks", "Tasks"], ["goals", "Goals"]] as const;
const workspaceTitles = { files: "Workspace", tasks: "Tasks", goals: "Goals" };

export function Workspace({ tick, view, onViewChange }: {
  tick: string;
  view?: WorkspaceView;
  onViewChange?: (view: WorkspaceView) => void;
}) {
  const [savedDraft] = useState(readWorkspaceDraft);
  const [paneView, setPaneView] = useState<WorkspaceView>("files");
  const tab = view ?? paneView;
  const [files, setFiles] = useState<File[]>([]), [folder, setFolder] = useState("");
  const [work, setWork] = useState<Work | null>(null), [find, setFind] = useState("");
  const [filter, setFilter] = useState("all");
  const [open, setOpen] = useState<OpenFile | null>(savedDraft?.open ?? null), [editing, setEditing] = useState(!!savedDraft);
  const openFile = useRef(open);
  const editRevision = useRef(0);
  const [fileName, setFileName] = useState(savedDraft?.name ?? ""), [fileText, setFileText] = useState(savedDraft?.text ?? "");
  const [request, setRequest] = useState(""), [goalId, setGoalId] = useState("");
  const taskDraftRevision = useRef(0);
  const [goalForm, setGoalForm] = useState<Goal | null>(null);
  const [error, setError] = useState(""), [notice, setNotice] = useState(savedDraft ? "Unsaved file edits restored in this window." : "");
  const [busy, setBusy] = useState(false);
  const [savingFile, setSavingFile] = useState(false);
  const [loadingFiles, setLoadingFiles] = useState(true), [loadingWork, setLoadingWork] = useState(true);
  const [filesError, setFilesError] = useState(""), [workError, setWorkError] = useState("");
  const [readingFile, setReadingFile] = useState("");
  const listingRevision = useRef(0);
  const workRevision = useRef(0);
  const fileRevision = useRef(0);
  const refreshFiles = useCallback(async () => {
    const revision = ++listingRevision.current;
    try {
      const space = await api<{ folder: string; files: File[] }>("/api/workspace");
      if (revision !== listingRevision.current) return;
      setFiles(space.files);
      setFolder(space.folder);
      setFilesError("");
    } catch (failure) {
      if (revision === listingRevision.current) setFilesError((failure as Error).message);
    } finally {
      if (revision === listingRevision.current) setLoadingFiles(false);
    }
  }, []);
  const refreshWork = useCallback(async () => {
    const revision = ++workRevision.current;
    try {
      const next = await api<Work>("/api/workspace/work");
      if (revision !== workRevision.current) return;
      setWork(next);
      setWorkError("");
    } catch (failure) {
      if (revision === workRevision.current) setWorkError((failure as Error).message);
    } finally {
      if (revision === workRevision.current) setLoadingWork(false);
    }
  }, []);
  const refresh = useCallback(async () => {
    await Promise.all([refreshFiles(), refreshWork()]);
  }, [refreshFiles, refreshWork]);
  useEffect(() => {
    let live = true;
    const timers = new Map<() => Promise<void>, number>();
    const poll = async (read: () => Promise<void>) => {
      await read();
      if (live) timers.set(read, window.setTimeout(() => void poll(read), 3000));
    };
    void poll(refreshFiles);
    void poll(refreshWork);
    return () => {
      live = false;
      ++listingRevision.current;
      ++workRevision.current;
      for (const timer of timers.values()) window.clearTimeout(timer);
    };
  }, [refreshFiles, refreshWork, tick]);
  useEffect(() => () => { ++fileRevision.current; }, []);
  const act = async (fn: () => Promise<void>) => {
    setBusy(true); setError(""); setNotice("");
    try {await fn();} catch (e) {setError((e as Error).message);} finally {setBusy(false);}
  };
  const dirty = editing && !!open && (fileText !== open.text || fileName !== open.path);
  useEffect(() => { keepWorkspaceDraft(dirty && open ? {open, name:fileName, text:fileText} : null); }, [dirty, open, fileName, fileText]);
  const leaveFile = () => !dirty || window.confirm("Discard unsaved file edits?");
  const updateOpenFile = (value: OpenFile | null) => {
    openFile.current = value;
    setOpen(value);
  };
  const cancelFilePreview = () => {
    ++fileRevision.current;
    setReadingFile("");
  };
  useLayoutEffect(() => {
    ++fileRevision.current;
    setReadingFile("");
  }, [tab]);
  const selectTab = (next: WorkspaceView) => {
    if (onViewChange) onViewChange(next);
    else setPaneView(next);
  };
  const showFile = async (path: string) => {
    const revision = ++fileRevision.current;
    setReadingFile(path);
    setError("");
    setNotice("");
    try {
      const value = await api<OpenFile>(`/api/workspace/file?path=${encodeURIComponent(path)}`);
      if (revision !== fileRevision.current) return;
      updateOpenFile(value);
      setFileName(value.path);
      setFileText(value.text);
      setEditing(false);
    } catch (failure) {
      if (revision === fileRevision.current) setError((failure as Error).message);
    } finally {
      if (revision === fileRevision.current) setReadingFile("");
    }
  };
  const newFile = () => {
    cancelFilePreview();
    setError("");
    setNotice("");
    updateOpenFile({ path: "", text: "", cut: false, revision: null });
    setFileName("");
    setFileText("");
    setEditing(true);
  };
  const taskLimit = goalId ? 4000 : 12000;
  const changeRequest = (text: string) => {
    ++taskDraftRevision.current;
    setRequest(text);
  };
  const chooseGoal = (id: string) => {
    ++taskDraftRevision.current;
    setGoalId(id);
  };
  const askFile = (path: string) => {
    const instruction = `Review the file workspace/${path} and help me with it.`;
    if (!request.split("\n\n").includes(instruction)) {
      const next = request.trim() ? `${request}\n\n${instruction}` : instruction;
      if (next.length > taskLimit) {
        setError("The task draft is too long to add this file. Shorten the draft and try again.");
        selectTab("tasks");
        return;
      }
      changeRequest(next);
    }
    setError("");
    selectTab("tasks");
  };
  const saveFile = () => void act(async () => {
    const submittedFile = openFile.current;
    const submittedEdit = editRevision.current;
    setSavingFile(true);
    try {
      const value = await api<OpenFile>("/api/workspace/file", {path:fileName, text:fileText, revision:submittedFile?.revision ?? null});
      if (openFile.current === submittedFile) {
        updateOpenFile(value);
        setFileName(value.path);
        if (editRevision.current === submittedEdit) {
          setFileText(value.text);
          setEditing(false);
        }
      }
      setNotice("File saved to the agent workspace.");
      await refreshFiles();
    } finally {
      setSavingFile(false);
    }
  });
  const updateGoal = (goal: Goal, status: string) => void act(async () => {await api("/api/workspace/goals", {id:goal.id, status}); await refresh();});
  const canAssign = !busy && !workError && !!work && ["ready", "working"].includes(work.state.status) && work.state.queued < 16;
  const active = work?.tasks.filter(running) || [];
  const selectedGoal = work?.goals.find(g => g.id === goalId && g.status !== "completed");
  const goalAlreadyRunning = !!goalId && active.some(t => t.goal_id === goalId);
  const taskReady = goalId ? !!selectedGoal && !goalAlreadyRunning : !!request.trim();
  const canSubmit = canAssign && taskReady && request.length <= taskLimit;
  const assign = () => {
    if (!canSubmit) return;
    const submittedDraft = taskDraftRevision.current;
    void act(async () => {
      const result = await api<{request_id: string}>(goalId ? "/api/workspace/goals/run" : "/api/workspace/run",
        goalId ? {id:goalId, instruction:request, session:work?.state.session} : {text:request, session:work?.state.session});
      if (taskDraftRevision.current === submittedDraft) setRequest("");
      setNotice(`Task queued for ${work?.state.robot_name || "Jaeger"}.`);
      await refreshWork();
      document.getElementById(`work-${result.request_id}`)?.scrollIntoView({block:"nearest"});
    });
  };
  const visibleTasks = (work?.tasks || []).filter(t => filter === "all" || (filter === "active" ? running(t) : t.kind === filter));
  const shown = files.filter(f => f.path.toLowerCase().includes(find.toLowerCase()));
  const taskRow = (task: Task) => work && <TaskReceipt key={task.id} {...{task, work, busy, act, refresh}} />;
  const loadError = tab === "files" ? filesError : workError;
  const refreshVisible = () => void act(async () => {
    if (tab === "files") {
      void refreshWork();
      await refreshFiles();
    } else {
      void refreshFiles();
      await refreshWork();
    }
  });
  const summary = work && !workError
    ? `${work.state.robot_name} · ${work.state.status} · ${active.length} active task${active.length === 1 ? "" : "s"}`
    : loadingWork ? "Loading work summary…" : "Work summary unavailable";
  return <div className="workspace agent-space">
    <header className="space-heading">
      <div><h2>{view ? workspaceTitles[view] : "Agent space"}</h2><p>{summary}</p></div>
      <button aria-label="Refresh Agent space" title="Refresh" disabled={busy} onClick={refreshVisible}>↻</button>
    </header>
    {view === undefined && (
      <nav className="workspace-pane-nav" aria-label="Workspace views">
        {workspaceViews.map(([id, label]) => (
          <button key={id} type="button" aria-current={tab === id ? "page" : undefined} onClick={() => selectTab(id)}>
            {label}
          </button>
        ))}
      </nav>
    )}
    {error && <p className="workspace-feedback error" role="alert">{error}</p>}
    {loadError && <p className="workspace-feedback error" role="alert">{loadError}</p>}
    {notice && <p className="workspace-feedback" role="status">{notice}</p>}
    {tab === "files" && (open ? <>
      <div className="workspace-bar"><button aria-label="Back to the workspace" onClick={() => {if (leaveFile()) {updateOpenFile(null); setEditing(false);}}}><Icon name="chevron-left" /></button><span>{open.path || "New file"}</span><a href={download(open.path)} download hidden={!open.path}>Download</a><button onClick={() => askFile(open.path)} disabled={!open.path}>Ask agent</button></div>
      {editing ? <form className="workspace-editor" onSubmit={e => {e.preventDefault(); saveFile();}}>
        <label>File name<input aria-label="Workspace file name" required maxLength={240} placeholder="notes/plan.md" value={fileName} readOnly={!!open.revision || savingFile} onChange={e => setFileName(e.target.value)} /></label>
        <textarea aria-label="File contents" value={fileText} onChange={e => {++editRevision.current; setFileText(e.target.value);}} spellCheck={false} />
        <div className="workspace-actions"><small>UTF-8 text · up to 200 KB</small><button className="primary" disabled={busy || !fileName.trim()} type="submit">Save file</button></div>
      </form> : <>
        <div className="workspace-actions"><button disabled={open.cut || open.read_only} onClick={() => setEditing(true)}>Edit file</button>{open.cut ? <small>Download to view the whole file.</small> : open.read_only && <small>Read-only preview. Download to keep a copy.</small>}</div>
        <div className="workspace-preview">{open.path.endsWith('.md') ? <ReplyMarkdown text={open.text} streaming={false} /> : <pre>{open.text}</pre>}</div>
      </>}
    </> : <>
      <div className="workspace-actions"><input type="search" aria-label="Search the workspace" placeholder="Search files" value={find} onChange={e => setFind(e.target.value)} /><button onClick={newFile}>New file</button></div>
      {readingFile && <p className="workspace-note" role="status">Opening {readingFile}…</p>}
      <h3 className="sr-only">Files</h3>
      <div className="workspace-files">{shown.map(file => <div className="workspace-file" key={file.path}>
        <button className="workspace-file-name" onClick={() => void showFile(file.path)} title={file.path}><Icon name="file" /><span>{file.path}<small>{size(file.size)} · {when(file.modified)}</small></span></button>
        <a href={download(file.path)} download aria-label={`Download ${file.path}`} title="Download"><Icon name="download" /></a>
        <button aria-label={`Ask agent about ${file.path}`} title="Ask agent" onClick={() => askFile(file.path)}><Icon name="comment" /></button>
      </div>)}</div>
      {!shown.length && !loadingFiles && !filesError && <div className="space-empty"><Icon name="folder" /><h3>{files.length ? "No matching files" : "Your agent’s working folder"}</h3><p>Create a note here, or ask the agent to make a file. Its saved outputs appear in this folder.</p><button onClick={() => selectTab("tasks")}>Give the agent a task</button></div>}
      <footer className="workspace-folder"><span title={folder}>{folder || (loadingFiles ? "Loading folder…" : "Folder unavailable")}</span><button disabled={!folder} onClick={() => void act(async () => {await navigator.clipboard.writeText(folder); setNotice("Workspace path copied.");})}>Copy path</button></footer>
    </>)}
    {tab === "tasks" && <>
      <form className="space-request" onSubmit={e => {e.preventDefault(); assign();}}>
        <label>Work with {work?.state.robot_name || "Jaeger"}<textarea aria-label="Agent task" placeholder="What should we work on? Ask for a plan, a file, research, or the next step on a goal…" value={request} maxLength={taskLimit} onChange={e => changeRequest(e.target.value)} /></label>
        <div className="workspace-actions"><select aria-label="Task goal" value={goalId} onChange={e => chooseGoal(e.target.value)}><option value="">Standalone task</option>{goalId && !selectedGoal && <option value={goalId} disabled>Selected goal unavailable</option>}{work?.goals.filter(g => g.status !== 'completed').map(g => <option key={g.id} value={g.id}>{g.title}</option>)}</select><button className="primary" disabled={!canSubmit}>Assign task</button></div>
        {request.length > taskLimit && <small>Shorten the draft to {taskLimit.toLocaleString()} characters for this task.</small>}
        <small>{canAssign ? `Runs in the current conversation with ${work?.state.model || "the selected model"}.` : "The agent must be ready before it can accept work."}</small>
      </form>
      <p className="workspace-note">{work?.helpers_enabled ? `${work.helper_active} / ${work.helper_limit} temporary helpers active. The primary agent can delegate read-only work.` : "Helpers are disabled. Work stays with the primary agent."}</p>
      <div className="workspace-actions"><h3>Recent work</h3><select aria-label="Filter work" value={filter} onChange={e => setFilter(e.target.value)}><option value="all">All work</option><option value="active">Active</option><option value="primary">Primary agent</option><option value="helper">Helpers</option></select></div>
      <div className="workspace-work">{visibleTasks.map(taskRow)}</div>
      {!visibleTasks.length && !loadingWork && !workError && <p className="workspace-note">No {filter === 'helper' ? 'helper tasks' : 'matching tasks'} yet. Assign work above to get started.</p>}
    </>}
    {tab === "goals" && <>
      <div className="workspace-actions"><p className="workspace-note">Track the outcome, assign steps, and review the results.</p><button onClick={() => setGoalForm({id:"",title:"",description:"",status:"planned"})}>New goal</button></div>
      {goalForm && <form className="space-goal-form" onSubmit={e => {
        e.preventDefault();
        void act(async () => {
          const { id, title, description, status } = goalForm;
          await api("/api/workspace/goals", id ? { id, title, description } : { title, description, status });
          setGoalForm(null);
          await refresh();
          setNotice("Goal saved.");
        });
      }}>
        <label>Goal title<input aria-label="Goal title" required maxLength={200} value={goalForm.title} onChange={e => setGoalForm({...goalForm,title:e.target.value})} /></label>
        <label>Outcome and notes<textarea aria-label="Goal notes" maxLength={8000} value={goalForm.description} onChange={e => setGoalForm({...goalForm,description:e.target.value})} placeholder="What should be true when this goal is done?" /></label>
        <div className="workspace-actions"><button type="button" onClick={() => setGoalForm(null)}>Cancel</button><button className="primary" disabled={busy || !goalForm.title.trim()}>Save goal</button></div>
      </form>}
      <div className="workspace-goals">{work?.goals.map(goal => {
        const linked = work.tasks.filter(t => t.goal_id === goal.id), working = linked.some(running);
        return <article className="space-goal" key={goal.id}>
          <header><h3>{goal.title}</h3><span className="work-status" data-status={goal.status}>{goal.status}</span></header>
          {goal.domain && goal.domain !== "general" && <small>Domain {goal.domain}</small>}
          {goal.description && <p>{goal.description}</p>}
          <div className="workspace-actions">
            {goal.status !== 'completed' && <button disabled={busy} onClick={() => {chooseGoal(goal.id); selectTab("tasks");}}>Work on goal</button>}
            <button disabled={busy} onClick={() => setGoalForm({...goal})}>Edit goal</button>
            {goal.status === 'active' && <button disabled={busy} onClick={() => updateGoal(goal,'paused')}>Pause goal</button>}
            {['planned','paused'].includes(goal.status) && <button disabled={busy} onClick={() => updateGoal(goal,'active')}>Activate goal</button>}
            <button disabled={busy || working} onClick={() => updateGoal(goal,goal.status === 'completed' ? 'planned' : 'completed')}>{goal.status === 'completed' ? 'Reopen goal' : 'Mark complete'}</button>
          </div>
          <details className="goal-tasks"><summary>{linked.length} linked task{linked.length === 1 ? '' : 's'}{working ? ' · work in progress' : ''}</summary>{linked.map(taskRow)}{!linked.length && <p className="workspace-note">No steps assigned yet.</p>}</details>
        </article>;
      })}</div>
      {!work?.goals.length && !goalForm && !loadingWork && !workError && <div className="space-empty"><Icon name="workflow" /><h3>A place for longer goals</h3><p>Save an outcome, give your agent a step to work on, and keep its results together. You decide when the goal is complete.</p></div>}
    </>}
  </div>;
}
