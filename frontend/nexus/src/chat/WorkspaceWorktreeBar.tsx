import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  ArrowUp,
  Camera,
  Check,
  ChevronDown,
  ExternalLink,
  FileDiff,
  Folder,
  FolderOpen,
  FolderSearch,
  GitBranch,
  GitMerge,
  Globe,
  Monitor,
  Plus,
  RefreshCw,
  RotateCcw,
  Search,
  Trash2,
} from 'lucide-react';
import type { Gateway, SessionDiffInfo, WorktreeLease } from '../gateway/index.ts';
import { isNativeProjectPickerAvailable, pickNativeProjectPaths } from '../shell/macMenuBridge.ts';
import {
  cleanGitBranch,
  detectWorktreeForPath,
  folderLeafName,
  formatBranchModeLabel,
  formatWorktreeLabel,
  parentDirectory,
  persistSelectedWorktreeId,
  shortSha,
  summarizeWorktreePool,
} from './worktree-bar-model.ts';
import './worktree-bar.css';

export type WorkspaceWorktreeBarProps = {
  gateway: Gateway;
  sessionId: string | null;
  sessionWorkspace?: string | null;
  sessionDiff: SessionDiffInfo | null;
  offline: boolean;
  placement?: 'top' | 'composer';
  onOpenFiles: () => void;
  onOpenReview: () => void;
  onToggleBrowser?: () => void;
  onWorkspaceChanged?: (cwd: string) => void;
};

type ProjectItem = { name: string; path: string };
type GitBranchItem = { current: boolean; name: string; sha: string; subject: string };
type BrowseEntry = { name: string; path: string; directory: boolean };
type PopoverKind = '' | 'host' | 'folder' | 'branch';

export function WorkspaceWorktreeBar({
  gateway,
  sessionId,
  sessionWorkspace,
  sessionDiff,
  offline,
  placement = 'composer',
  onOpenFiles,
  onOpenReview,
  onToggleBrowser,
  onWorkspaceChanged,
}: WorkspaceWorktreeBarProps) {
  const [openMenu, setOpenMenu] = useState<PopoverKind>('');
  const [defaultCwd, setDefaultCwd] = useState<string>('');
  const [defaultBranch, setDefaultBranch] = useState<string>('');
  const [chosenFolder, setChosenFolder] = useState<string | null>(null);
  const [projects, setProjects] = useState<ProjectItem[]>([]);
  const [projectFilter, setProjectFilter] = useState('');
  const [browseMode, setBrowseMode] = useState(false);
  const [browseDir, setBrowseDir] = useState('');
  const [browseEntries, setBrowseEntries] = useState<BrowseEntry[]>([]);
  const [browseLoading, setBrowseLoading] = useState(false);

  const [leases, setLeases] = useState<WorktreeLease[]>([]);
  const [gitBranch, setGitBranch] = useState<string>('');
  const [gitDirtyCount, setGitDirtyCount] = useState<number>(0);
  const [branches, setBranches] = useState<GitBranchItem[]>([]);
  const [branchFilter, setBranchFilter] = useState('');
  const [newWtName, setNewWtName] = useState('');
  const [newWtOpen, setNewWtOpen] = useState(false);
  const [remoteHosts, setRemoteHosts] = useState<Array<{ name: string; host?: string }>>([]);

  const [loading, setLoading] = useState(false);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<string>('');
  const [diffPreview, setDiffPreview] = useState<{ leaseId: string; diff: string } | null>(null);
  const [nativePickerAvailable, setNativePickerAvailable] = useState(false);
  const popRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    setNativePickerAvailable(isNativeProjectPickerAvailable());
  }, []);

  useEffect(() => {
    setDiffPreview(null);
    setNotice('');
    setChosenFolder(null);
    setNewWtOpen(false);
    setNewWtName('');
    setOpenMenu('');
  }, [sessionId]);

  const workspacePath = useMemo(
    () => (chosenFolder ?? sessionWorkspace ?? sessionDiff?.workspace ?? defaultCwd ?? '').trim(),
    [chosenFolder, sessionWorkspace, sessionDiff?.workspace, defaultCwd],
  );

  const activeWorktree = useMemo(
    () => detectWorktreeForPath(workspacePath, leases),
    [workspacePath, leases],
  );

  const repoForGit = useMemo(
    () => activeWorktree?.repo || workspacePath || defaultCwd || '',
    [activeWorktree?.repo, workspacePath, defaultCwd],
  );

  const refresh = useCallback(async () => {
    if (offline) return;
    setLoading(true);
    try {
      const [cwdRes, branchRes, wtRes, projRes] = await Promise.all([
        gateway.workspace?.defaultCwd ? gateway.workspace.defaultCwd().catch(() => '') : Promise.resolve(''),
        gateway.workspace?.defaultBranch ? gateway.workspace.defaultBranch().catch(() => '') : Promise.resolve(''),
        gateway.listWorktrees ? gateway.listWorktrees({ limit: 30 }).catch(() => null) : Promise.resolve(null),
        gateway.footer?.projects ? gateway.footer.projects().catch(() => []) : Promise.resolve([]),
      ]);
      if (cwdRes) setDefaultCwd(cwdRes);
      if (branchRes) setDefaultBranch(branchRes);
      if (wtRes?.leases) setLeases(wtRes.leases.filter((l: WorktreeLease) => l.state !== 'released'));
      if (Array.isArray(projRes)) setProjects(projRes);

      const effectivePath = (chosenFolder ?? sessionWorkspace ?? sessionDiff?.workspace ?? cwdRes ?? '').trim();
      if (effectivePath && gateway.getGitStatus) {
        const gs = await gateway.getGitStatus(effectivePath).catch(() => null);
        if (gs?.ok) {
          setGitBranch(cleanGitBranch(gs.branch));
          setGitDirtyCount(gs.dirty_count);
        }
      }
    } finally {
      setLoading(false);
    }
  }, [gateway, offline, chosenFolder, sessionWorkspace, sessionDiff?.workspace]);

  useEffect(() => {
    if (!offline) void refresh();
  }, [offline, sessionId, sessionWorkspace, refresh]);

  const loadBranchesAndGit = useCallback(async () => {
    if (offline || !repoForGit) return;
    const [gs, br] = await Promise.all([
      gateway.getGitStatus ? gateway.getGitStatus(workspacePath || repoForGit).catch(() => null) : Promise.resolve(null),
      gateway.listGitBranches ? gateway.listGitBranches(repoForGit).catch(() => null) : Promise.resolve(null),
    ]);
    if (gs?.ok) {
      setGitBranch(cleanGitBranch(gs.branch));
      setGitDirtyCount(gs.dirty_count);
    }
    if (br?.ok) setBranches(br.branches);
  }, [gateway, offline, repoForGit, workspacePath]);

  const loadRemoteHosts = useCallback(async () => {
    if (offline || !gateway.listRemoteHosts) return;
    const res = await gateway.listRemoteHosts().catch(() => null);
    const list = Array.isArray(res) ? res : [];
    setRemoteHosts(
      list
        .map((h) => ({
          name: String(h.alias || h.hostname || '').trim(),
          host: h.hostname ? `${h.user ? `${h.user}@` : ''}${h.hostname}` : undefined,
        }))
        .filter((h) => Boolean(h.name)),
    );
  }, [gateway, offline]);

  const loadBrowseDir = useCallback(
    async (targetPath: string) => {
      if (offline || !gateway.workspace?.list) return;
      setBrowseLoading(true);
      setNotice('');
      try {
        const rows = await gateway.workspace.list(targetPath, false);
        const dirs = rows
          .filter((e) => e.directory)
          .sort((a, b) => a.name.localeCompare(b.name));
        setBrowseDir(targetPath);
        setBrowseEntries(dirs);
      } catch (e) {
        setNotice((e as Error).message || 'Could not browse this folder.');
      } finally {
        setBrowseLoading(false);
      }
    },
    [gateway, offline],
  );

  useEffect(() => {
    if (!openMenu) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        setOpenMenu('');
      }
    };
    const onDown = (e: PointerEvent) => {
      if (!popRef.current?.contains(e.target as Node)) setOpenMenu('');
    };
    document.addEventListener('keydown', onKey, true);
    document.addEventListener('pointerdown', onDown);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      document.removeEventListener('pointerdown', onDown);
    };
  }, [openMenu]);

  const applyWorkspacePath = async (nextPath: string, leaseId: string | null = null) => {
    if (offline || !sessionId || !gateway.footer?.change) {
      setNotice(sessionId ? 'Workspace switching is unavailable.' : 'Open a chat before switching folders.');
      return;
    }
    setBusyId('cwd');
    setNotice('');
    try {
      const confirmed = await gateway.footer.change(sessionId, nextPath);
      const resolved = confirmed || nextPath;
      setChosenFolder(resolved);
      persistSelectedWorktreeId(sessionId, leaseId, typeof window !== 'undefined' ? window.localStorage : null);
      onWorkspaceChanged?.(resolved);
      setOpenMenu('');
      await refresh();
    } catch (e) {
      setNotice((e as Error).message || 'Could not switch workspace folder.');
    } finally {
      setBusyId(null);
    }
  };

  const pickWithNativeMacDialog = async () => {
    if (offline || !sessionId) return;
    setBusyId('native');
    setNotice('');
    try {
      const paths = await pickNativeProjectPaths({ multiple: false });
      const chosen = paths[0];
      if (chosen) await applyWorkspacePath(chosen, null);
    } catch (e) {
      setNotice((e as Error).message || 'Could not open folder picker.');
    } finally {
      setBusyId(null);
    }
  };

  const handleCreateWorktree = async () => {
    if (offline || !gateway.acquireWorktree) {
      setNotice('Worktree creation is unavailable.');
      return;
    }
    const repo = repoForGit;
    if (!repo) {
      setNotice('Select a Git repository first.');
      return;
    }
    setBusyId('create-wt');
    setNotice('');
    try {
      const lease = await gateway.acquireWorktree({
        repo,
        name: newWtName.trim() || undefined,
        base_ref: 'HEAD',
        session_id: sessionId || undefined,
      });
      setNewWtName('');
      setNewWtOpen(false);
      if (sessionId && gateway.footer?.change) {
        await applyWorkspacePath(lease.path, lease.lease_id);
      } else {
        await refresh();
      }
    } catch (e) {
      setNotice((e as Error).message || 'Could not create worktree.');
    } finally {
      setBusyId(null);
    }
  };

  const handleSwitchBranch = async (branchName: string) => {
    if (offline || !gateway.switchGitBranch || !repoForGit) return;
    setBusyId(`branch:${branchName}`);
    setNotice('');
    try {
      const res = await gateway.switchGitBranch(repoForGit, branchName);
      if (!res.ok) {
        setNotice(res.error || `Could not switch to ${branchName}.`);
      } else {
        setGitBranch(branchName);
        setNotice(`Switched to ${branchName}`);
        await loadBranchesAndGit();
      }
    } catch (e) {
      setNotice((e as Error).message || 'Branch switch failed.');
    } finally {
      setBusyId(null);
    }
  };

  const inspectDiff = async (leaseId: string) => {
    if (!gateway.getWorktree) return;
    setBusyId(leaseId);
    setNotice('');
    try {
      const detail = await gateway.getWorktree(leaseId, { include_diff: true, max_chars: 12000 });
      setDiffPreview({
        leaseId,
        diff: detail.diff?.trim() || 'Working tree clean (no uncommitted diff).',
      });
    } catch (e) {
      setNotice((e as Error).message || 'Could not load worktree diff.');
    } finally {
      setBusyId(null);
    }
  };

  const runWorktreeAction = async (leaseId: string, kind: 'snapshot' | 'merge' | 'release') => {
    setBusyId(leaseId);
    setNotice('');
    try {
      if (kind === 'snapshot' && gateway.snapshotWorktree) {
        const res = await gateway.snapshotWorktree(leaseId);
        setNotice(`Snapshotted ${res.snapshot_ref}`);
      } else if (kind === 'merge' && gateway.mergeBackWorktree) {
        const res = await gateway.mergeBackWorktree(leaseId, { strategy: 'cherry-pick' });
        setNotice(res.ok ? 'Merged worktree back cleanly.' : res.result?.error || 'Merge reported conflicts.');
      } else if (kind === 'release' && gateway.releaseWorktree) {
        const releasingActive = activeWorktree?.lease_id === leaseId;
        const fallbackRepo = activeWorktree?.repo || defaultCwd;
        await gateway.releaseWorktree(leaseId, {});
        if (releasingActive && fallbackRepo && sessionId && gateway.footer?.change) {
          await applyWorkspacePath(fallbackRepo, null);
        }
        setNotice('Released worktree lease.');
      }
      await refresh();
    } catch (e) {
      setNotice((e as Error).message || `Worktree ${kind} failed.`);
    } finally {
      setBusyId(null);
    }
  };

  const toggleMenu = (kind: PopoverKind) => {
    const next = openMenu === kind ? '' : kind;
    setOpenMenu(next);
    setNotice('');
    if (next === 'host') void loadRemoteHosts();
    if (next === 'folder') {
      setBrowseMode(false);
      setProjectFilter('');
      if (!offline) void refresh();
    }
    if (next === 'branch') {
      setBranchFilter('');
      if (!offline) {
        void refresh();
        void loadBranchesAndGit();
      }
    }
  };

  const summary = useMemo(() => summarizeWorktreePool(leases), [leases]);
  const folderName = folderLeafName(activeWorktree?.repo || workspacePath) || 'Workspace';
  const branchBadge = useMemo(
    () => formatBranchModeLabel(gitBranch || defaultBranch, activeWorktree),
    [gitBranch, defaultBranch, activeWorktree],
  );
  const changedCount = Math.max(sessionDiff?.changedFiles.length ?? 0, gitDirtyCount);

  const filteredProjects = useMemo(() => {
    const q = projectFilter.trim().toLowerCase();
    const list = projects.slice();
    if (workspacePath && !list.some((p) => p.path === workspacePath)) {
      list.unshift({ name: folderLeafName(workspacePath) || workspacePath, path: workspacePath });
    }
    if (!q) return list;
    return list.filter((p) => p.name.toLowerCase().includes(q) || p.path.toLowerCase().includes(q));
  }, [projects, projectFilter, workspacePath]);

  const filteredBranches = useMemo(() => {
    const q = branchFilter.trim().toLowerCase();
    if (!q) return branches;
    return branches.filter((b) => b.name.toLowerCase().includes(q) || b.subject.toLowerCase().includes(q));
  }, [branches, branchFilter]);

  return (
    <div
      className={`nx-wt-bar nx-wt-bar-${placement}`}
      ref={popRef}
      role="region"
      aria-label="Target computer, working folder, and Git worktree"
    >
      <div className="nx-wt-bar-left">
        {/* 1. Host / Target pill */}
        <button
          type="button"
          className="nx-wt-pill nx-wt-pill-host"
          aria-haspopup="dialog"
          aria-expanded={openMenu === 'host'}
          title={workspacePath ? `This Computer · ${workspacePath}` : 'This Computer'}
          onClick={() => toggleMenu('host')}
        >
          <Monitor size={13} strokeWidth={1.8} aria-hidden="true" />
          <span className="nx-wt-pill-text">This Computer</span>
          <ChevronDown size={11} strokeWidth={1.8} aria-hidden="true" />
        </button>

        {/* 2. Project / Folder Picker pill */}
        <button
          type="button"
          className="nx-wt-pill nx-wt-pill-folder"
          aria-haspopup="dialog"
          aria-expanded={openMenu === 'folder'}
          title={workspacePath ? `Editing folder: ${workspacePath}` : 'Choose working folder'}
          onClick={() => toggleMenu('folder')}
        >
          <Folder size={13} strokeWidth={1.8} aria-hidden="true" />
          <span className="nx-wt-pill-text">{folderName}</span>
          <ChevronDown size={11} strokeWidth={1.8} aria-hidden="true" />
        </button>

        {/* 3. Branch & Worktree Mode pill */}
        <button
          type="button"
          className={`nx-wt-pill nx-wt-pill-branch${branchBadge.mode === 'worktree' ? ' nx-wt-pill-worktree' : ''}`}
          aria-haspopup="dialog"
          aria-expanded={openMenu === 'branch'}
          title={
            activeWorktree
              ? `Isolated worktree: ${activeWorktree.branch} (${activeWorktree.path})`
              : `Local checkout: ${branchBadge.label} (${workspacePath || 'default workspace'})`
          }
          onClick={() => toggleMenu('branch')}
        >
          <GitBranch size={13} strokeWidth={1.8} aria-hidden="true" />
          <span className="nx-wt-pill-text">{branchBadge.label}</span>
          <span className="nx-wt-mode-sep" aria-hidden="true">·</span>
          <span className="nx-wt-mode-tag" data-mode={branchBadge.mode}>
            {branchBadge.mode === 'worktree' ? 'worktree' : 'local'}
          </span>
          {summary.active > 0 && <span className="nx-wt-count">{summary.active}</span>}
          <ChevronDown size={11} strokeWidth={1.8} aria-hidden="true" />
        </button>
      </div>

      <div className="nx-wt-bar-right">
        {changedCount > 0 && (
          <button
            type="button"
            className="nx-wt-diff-pill"
            title="Review uncommitted workspace changes"
            onClick={onOpenReview}
          >
            <FileDiff size={12} strokeWidth={1.8} aria-hidden="true" />
            <span>{changedCount} {changedCount === 1 ? 'change' : 'changes'}</span>
          </button>
        )}
        {onToggleBrowser && (
          <button
            type="button"
            className="nx-wt-pill"
            title="Open right-side Browser pane"
            onClick={onToggleBrowser}
          >
            <Globe size={13} strokeWidth={1.8} aria-hidden="true" />
            <span className="nx-wt-pill-text">Browser</span>
          </button>
        )}
      </div>

      {/* Host Popover */}
      {openMenu === 'host' && (
        <div className={`nx-wt-popover nx-wt-popover-${placement}`} role="dialog" aria-label="Target environment">
          <div className="nx-wt-pop-head">
            <div>
              <div className="nx-wt-pop-title">Active Target · This Computer</div>
              <div className="nx-wt-pop-sub">
                {activeWorktree ? 'Isolated Git worktree active' : 'Direct local checkout active'}
              </div>
            </div>
            <span className="nx-wt-state-badge" data-state="active">local</span>
          </div>
          <div className="nx-wt-path-box" title={workspacePath}>
            {workspacePath || 'Default configured workspace'}
          </div>
          <div className="nx-wt-item-actions">
            <button type="button" className="nx-wt-action-btn" onClick={() => { setOpenMenu(''); onOpenFiles(); }}>
              <FolderOpen size={11} aria-hidden="true" /> Open files
            </button>
            <button type="button" className="nx-wt-action-btn" onClick={() => { setOpenMenu(''); onOpenReview(); }}>
              <FileDiff size={11} aria-hidden="true" /> Review diff{changedCount ? ` (${changedCount})` : ''}
            </button>
            {workspacePath && gateway.footer?.reveal && (
              <button
                type="button"
                className="nx-wt-action-btn"
                disabled={offline}
                onClick={() => void gateway.footer!.reveal(workspacePath).catch((e) => setNotice((e as Error).message))}
              >
                <ExternalLink size={11} aria-hidden="true" /> Reveal in Finder
              </button>
            )}
            {sessionWorkspace && sessionId && (
              <button
                type="button"
                className="nx-wt-action-btn"
                disabled={offline || busyId !== null}
                onClick={() => void applyWorkspacePath('', null)}
              >
                <RotateCcw size={11} aria-hidden="true" /> Reset to default
              </button>
            )}
          </div>
          {remoteHosts.length > 0 && (
            <div className="nx-wt-section">
              <div className="nx-wt-section-label">Configured SSH / Remote Hosts</div>
              {remoteHosts.map((h) => (
                <div key={h.name} className="nx-wt-row-static">
                  <Monitor size={12} aria-hidden="true" />
                  <span>{h.name}</span>
                  {h.host && <span className="nx-wt-item-meta">{h.host}</span>}
                </div>
              ))}
            </div>
          )}
          {notice && <div className="nx-wt-notice" role="status">{notice}</div>}
        </div>
      )}

      {/* Folder / Project Picker Popover */}
      {openMenu === 'folder' && (
        <div className={`nx-wt-popover nx-wt-popover-${placement}`} role="dialog" aria-label="Choose workspace folder">
          <div className="nx-wt-pop-head">
            <div>
              <div className="nx-wt-pop-title">{browseMode ? 'Browse Folders' : 'Switch Project'}</div>
              <div className="nx-wt-pop-sub">
                {workspacePath ? `Current: ${folderName}` : 'Choose a folder without typing paths'}
              </div>
            </div>
            <div className="nx-wt-item-actions">
              {nativePickerAvailable && (
                <button
                  type="button"
                  className="nx-wt-action-btn"
                  disabled={offline || !sessionId || busyId !== null}
                  onClick={() => void pickWithNativeMacDialog()}
                >
                  <FolderSearch size={11} aria-hidden="true" /> Finder…
                </button>
              )}
              {gateway.workspace?.list && (
                <button
                  type="button"
                  className="nx-wt-action-btn"
                  disabled={offline}
                  onClick={() => {
                    const next = !browseMode;
                    setBrowseMode(next);
                    if (next) void loadBrowseDir(workspacePath || defaultCwd || '');
                  }}
                >
                  <FolderOpen size={11} aria-hidden="true" /> {browseMode ? 'Projects' : 'Browse'}
                </button>
              )}
            </div>
          </div>

          {!browseMode ? (
            <>
              <div className="nx-wt-search-wrap">
                <Search size={12} aria-hidden="true" />
                <input
                  type="text"
                  className="nx-wt-search-input"
                  placeholder="Filter projects or enter folder path (~/… or /…)…"
                  value={projectFilter}
                  onChange={(e) => setProjectFilter(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter') {
                      const raw = projectFilter.trim();
                      if (raw.startsWith('/') || raw.startsWith('~/')) {
                        e.preventDefault();
                        void applyWorkspacePath(raw, null);
                      }
                    }
                  }}
                  autoFocus
                />
                {(projectFilter.trim().startsWith('/') || projectFilter.trim().startsWith('~/')) && (
                  <button
                    type="button"
                    className="nx-wt-action-btn"
                    disabled={offline || !sessionId || busyId !== null}
                    onClick={() => void applyWorkspacePath(projectFilter.trim(), null)}
                  >
                    Use folder
                  </button>
                )}
              </div>
              <div className="nx-wt-list">
                {filteredProjects.length === 0 ? (
                  <div className="nx-wt-pop-sub">No matching projects. Click Browse to pick a folder.</div>
                ) : (
                  filteredProjects.map((proj) => {
                    const isCurrent = proj.path === workspacePath;
                    return (
                      <button
                        key={proj.path}
                        type="button"
                        className="nx-wt-pick-row"
                        data-selected={isCurrent ? 'true' : 'false'}
                        disabled={offline || !sessionId || busyId !== null}
                        onClick={() => void applyWorkspacePath(proj.path, null)}
                      >
                        <Folder size={13} aria-hidden="true" />
                        <span className="nx-wt-pick-main">
                          <span className="nx-wt-pick-name">{proj.name}</span>
                          <span className="nx-wt-item-meta">{proj.path}</span>
                        </span>
                        {isCurrent && <Check size={13} aria-hidden="true" />}
                      </button>
                    );
                  })
                )}
              </div>
            </>
          ) : (
            <>
              <div className="nx-wt-browse-bar">
                <button
                  type="button"
                  className="nx-wt-action-btn"
                  disabled={browseLoading || !parentDirectory(browseDir)}
                  onClick={() => {
                    const up = parentDirectory(browseDir);
                    if (up) void loadBrowseDir(up);
                  }}
                >
                  <ArrowUp size={11} aria-hidden="true" /> Up
                </button>
                <span className="nx-wt-item-meta" title={browseDir}>{browseDir || 'Authorized roots'}</span>
                {browseDir && (
                  <button
                    type="button"
                    className="nx-wt-action-btn nx-wt-action-primary"
                    disabled={offline || !sessionId || busyId !== null}
                    onClick={() => void applyWorkspacePath(browseDir, null)}
                  >
                    <Check size={11} aria-hidden="true" /> Use folder
                  </button>
                )}
              </div>
              <div className="nx-wt-list">
                {browseLoading ? (
                  <div className="nx-wt-pop-sub">Loading folders…</div>
                ) : browseEntries.length === 0 ? (
                  <div className="nx-wt-pop-sub">No subfolders here.</div>
                ) : (
                  browseEntries.map((entry) => (
                    <button
                      key={entry.path}
                      type="button"
                      className="nx-wt-pick-row"
                      onClick={() => void loadBrowseDir(entry.path)}
                    >
                      <Folder size={13} aria-hidden="true" />
                      <span className="nx-wt-pick-main">
                        <span className="nx-wt-pick-name">{entry.name}</span>
                      </span>
                    </button>
                  ))
                )}
              </div>
            </>
          )}
          {notice && <div className="nx-wt-notice" role="status">{notice}</div>}
        </div>
      )}

      {/* Branch & Worktree Popover */}
      {openMenu === 'branch' && (
        <div className={`nx-wt-popover nx-wt-popover-${placement}`} role="dialog" aria-label="Branch and Git worktree">
          <div className="nx-wt-pop-head">
            <div>
              <div className="nx-wt-pop-title">Branch & Worktree</div>
              <div className="nx-wt-pop-sub">
                {offline
                  ? 'Gateway offline'
                  : `${folderName} · ${summary.active} active worktree${summary.active === 1 ? '' : 's'}`}
              </div>
            </div>
            <div className="nx-wt-item-actions">
              {gateway.acquireWorktree && (
                <button
                  type="button"
                  className="nx-wt-action-btn nx-wt-action-primary"
                  disabled={offline || busyId !== null}
                  onClick={() => setNewWtOpen((v) => !v)}
                >
                  <Plus size={11} aria-hidden="true" /> New worktree
                </button>
              )}
              <button
                type="button"
                className="nx-wt-action-btn"
                disabled={offline || loading}
                onClick={() => { void refresh(); void loadBranchesAndGit(); }}
              >
                <RefreshCw size={11} aria-hidden="true" />
              </button>
            </div>
          </div>

          {/* Inline New Worktree Creator */}
          {newWtOpen && (
            <div className="nx-wt-create-box">
              <input
                type="text"
                className="nx-wt-search-input"
                placeholder="Worktree name (optional, e.g. fix-picker)"
                value={newWtName}
                onChange={(e) => setNewWtName(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') void handleCreateWorktree(); }}
                autoFocus
              />
              <button
                type="button"
                className="nx-wt-action-btn nx-wt-action-primary"
                disabled={offline || busyId !== null}
                onClick={() => void handleCreateWorktree()}
              >
                {busyId === 'create-wt' ? 'Creating…' : 'Create & switch'}
              </button>
            </div>
          )}

          {/* Switch back to Local Checkout when currently in a worktree */}
          {activeWorktree && (
            <button
              type="button"
              className="nx-wt-pick-row"
              disabled={offline || !sessionId || busyId !== null}
              onClick={() => void applyWorkspacePath(activeWorktree.repo, null)}
            >
              <Monitor size={13} aria-hidden="true" />
              <span className="nx-wt-pick-main">
                <span className="nx-wt-pick-name">Switch back to local checkout ({folderLeafName(activeWorktree.repo)})</span>
                <span className="nx-wt-item-meta">{activeWorktree.repo}</span>
              </span>
            </button>
          )}

          {/* Active Worktrees */}
          {leases.length > 0 && (
            <div className="nx-wt-section">
              <div className="nx-wt-section-label">Isolated Worktrees</div>
              <div className="nx-wt-list">
                {leases.map((lease) => {
                  const selected = activeWorktree?.lease_id === lease.lease_id;
                  const busy = busyId === lease.lease_id;
                  return (
                    <div key={lease.lease_id} className="nx-wt-item" data-selected={selected ? 'true' : 'false'}>
                      <div className="nx-wt-item-top">
                        <button
                          type="button"
                          className="nx-wt-item-select"
                          disabled={offline || !sessionId || busy}
                          onClick={() => void applyWorkspacePath(lease.path, lease.lease_id)}
                        >
                          <GitBranch size={12} aria-hidden="true" />
                          <span className="nx-wt-pill-text">{formatWorktreeLabel(lease)}</span>
                        </button>
                        <span className="nx-wt-state-badge" data-state={lease.state}>
                          {selected ? 'editing' : lease.state}
                        </span>
                      </div>
                      <div className="nx-wt-item-meta" title={lease.path}>
                        {folderLeafName(lease.path)}
                        {shortSha(lease.base_sha) ? ` · ${shortSha(lease.base_sha)}` : ''}
                      </div>
                      <div className="nx-wt-item-actions">
                        {gateway.getWorktree && (
                          <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void inspectDiff(lease.lease_id)}>
                            <FileDiff size={11} aria-hidden="true" /> Diff
                          </button>
                        )}
                        {gateway.snapshotWorktree && (
                          <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runWorktreeAction(lease.lease_id, 'snapshot')}>
                            <Camera size={11} aria-hidden="true" /> Snapshot
                          </button>
                        )}
                        {gateway.mergeBackWorktree && (
                          <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runWorktreeAction(lease.lease_id, 'merge')}>
                            <GitMerge size={11} aria-hidden="true" /> Merge back
                          </button>
                        )}
                        {gateway.releaseWorktree && (
                          <button type="button" className="nx-wt-action-btn" disabled={busy} onClick={() => void runWorktreeAction(lease.lease_id, 'release')}>
                            <Trash2 size={11} aria-hidden="true" /> Release
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}

          {/* Local Git Branches */}
          {branches.length > 0 && !activeWorktree && (
            <div className="nx-wt-section">
              <div className="nx-wt-section-label">Local Branches</div>
              {branches.length > 6 && (
                <div className="nx-wt-search-wrap">
                  <Search size={12} aria-hidden="true" />
                  <input
                    type="text"
                    className="nx-wt-search-input"
                    placeholder="Filter branches…"
                    value={branchFilter}
                    onChange={(e) => setBranchFilter(e.target.value)}
                  />
                </div>
              )}
              <div className="nx-wt-list nx-wt-list-branches">
                {filteredBranches.map((br) => (
                  <button
                    key={br.name}
                    type="button"
                    className="nx-wt-pick-row"
                    data-selected={br.current ? 'true' : 'false'}
                    disabled={offline || br.current || busyId !== null}
                    onClick={() => void handleSwitchBranch(br.name)}
                  >
                    <GitBranch size={12} aria-hidden="true" />
                    <span className="nx-wt-pick-main">
                      <span className="nx-wt-pick-name">{br.name}</span>
                      <span className="nx-wt-item-meta">{br.sha} · {br.subject}</span>
                    </span>
                    {br.current && <Check size={12} aria-hidden="true" />}
                  </button>
                ))}
              </div>
            </div>
          )}

          {diffPreview && <pre className="nx-wt-diff-box">{diffPreview.diff}</pre>}
          {notice && <div className="nx-wt-notice" role="status">{notice}</div>}
        </div>
      )}
    </div>
  );
}
