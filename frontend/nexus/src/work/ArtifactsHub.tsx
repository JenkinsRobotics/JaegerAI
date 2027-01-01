import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ArrowRight,
  BookOpen,
  Briefcase,
  ExternalLink,
  FileText,
  FolderKanban,
  Image as ImageIcon,
  Layers,
  Network,
  Link2,
  MessageSquare,
  RefreshCw,
  Search,
  Settings2,
  Target,
} from 'lucide-react';
import type { Gateway } from '../gateway/index.ts';
import type { AutonomyBoardState, Goal } from '../Work.tsx';
import { workRequest, workSources } from '../gateway/work.ts';
import { listProjects, type ProjectRecord } from '../gateway/projectsPlans.ts';
import {
  buildArtifactRelationships,
  type CreatedArtifactItem,
  type KnowledgeEntryItem,
} from './artifactsModel.ts';
import { assetKey, type WorkItem } from './workNavigation.ts';
import './artifacts-hub.css';

type HubFilter = 'all' | 'creating' | 'created' | 'knowledge' | 'diagram';

export type ArtifactFilters = { filter: HubFilter; query: string };

function isArtifactRow(x: unknown): x is CreatedArtifactItem {
  const row = x as CreatedArtifactItem;
  return (
    !!row &&
    (row.kind === 'image' || row.kind === 'file' || row.kind === 'link' ||
      (row.kind === 'diagram' && !!row.sessionId && typeof row.id === 'string' && /^diagram-\d+-\d+$/.test(row.id))) &&
    typeof row.id === 'string' &&
    typeof row.sessionId === 'string' &&
    typeof row.label === 'string'
  );
}

function assetIcon(kind: CreatedArtifactItem['kind']) {
  if (kind === 'diagram') return <Network size={14} />;
  if (kind === 'image') return <ImageIcon size={14} />;
  if (kind === 'link') return <Link2 size={14} />;
  return <FileText size={14} />;
}

function groupIcon(kind: 'goal' | 'project' | 'session' | 'unlinked') {
  if (kind === 'goal') return <Target size={15} />;
  if (kind === 'project') return <FolderKanban size={15} />;
  if (kind === 'session') return <MessageSquare size={15} />;
  return <Briefcase size={15} />;
}

function groupKindLabel(kind: 'goal' | 'project' | 'session' | 'unlinked'): string {
  if (kind === 'goal') return 'Objective';
  if (kind === 'project') return 'Project';
  if (kind === 'session') return 'Session';
  return 'Queue';
}

export function ArtifactsHub({
  gateway,
  onBrowse,
  onOpenWork,
  filters: { filter, query },
  onFiltersChange,
  onOpenChat,
  onNavigate,
}: {
  gateway: Gateway;
  filters: ArtifactFilters;
  onFiltersChange: (next: ArtifactFilters) => void;
  onBrowse: (tab: 'library' | 'live' | 'board' | 'plans') => void;
  onOpenChat: (sessionId?: string) => void;
  onOpenWork: (item: WorkItem) => void;
  onNavigate: (dest: string) => void;
}) {
  const [revision, setRevision] = useState(0);
  const [unavailable, setUnavailable] = useState<string[]>([]);
  const [loading, setLoading] = useState(true);
  const [goals, setGoals] = useState<Goal[]>([]);
  const [board, setBoard] = useState<AutonomyBoardState | undefined>(undefined);
  const [projects, setProjects] = useState<ProjectRecord[]>([]);
  const [created, setCreated] = useState<CreatedArtifactItem[]>([]);
  const [knowledge, setKnowledge] = useState<KnowledgeEntryItem[]>([]);

  const refresh = useCallback(
    async (signal?: AbortSignal) => {
      setLoading(true);
      try {
        const [goalsRes, boardRes, projectsRes, libRes, learnRes] = await Promise.all([
          workRequest<{ goals: Goal[] }>(workSources.goals, { signal }).catch(() => undefined),
          workRequest<AutonomyBoardState>(workSources.board, { signal }).catch(() => undefined),
          listProjects().catch(() => [] as ProjectRecord[]),
          gateway.destinations?.read('library').catch(() => undefined),
          gateway.listLearningKnowledge?.().catch(() => [] as KnowledgeEntryItem[]) ?? Promise.resolve([]),
        ]);
        if (signal?.aborted) return;
        const missing = [];
        if (!goalsRes) missing.push('goals');
        if (!boardRes) missing.push('board');
        if (!Array.isArray(libRes?.items)) missing.push('library');
        setUnavailable(missing);
        setGoals(goalsRes?.goals ?? []);
        setBoard(boardRes);
        setProjects(Array.isArray(projectsRes) ? projectsRes : []);
        const rawItems = Array.isArray(libRes?.items) ? libRes.items.filter(isArtifactRow) : [];
        setCreated(rawItems);
        setKnowledge(Array.isArray(learnRes) ? learnRes : []);
      } finally {
        if (!signal?.aborted) setLoading(false);
      }
    },
    [gateway],
  );

  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh, revision]);

  const summary = useMemo(
    () =>
      buildArtifactRelationships({
        goals,
        boardItems: board?.items,
        projects,
        created,
        knowledge,
        query,
      }),
    [goals, board, projects, created, knowledge, query],
  );

  const visibleGroups = useMemo(() => {
    if (filter === 'creating') return summary.groups.filter((g) => g.inFlight.length > 0);
    if (filter === 'created') return summary.groups.filter((g) => g.created.length > 0);
    if (filter === 'diagram') return summary.groups.map(group => ({
      ...group, inFlight: [], created: group.created.filter(item => item.kind === 'diagram'),
    })).filter(group => group.created.length > 0);
    if (filter === 'knowledge') return [];
    return summary.groups;
  }, [summary.groups, filter]);

  const visibleKnowledge = summary.knowledge;
  const showKnowledge = filter === 'all' || filter === 'knowledge';
  const empty = !visibleGroups.length && !(showKnowledge && visibleKnowledge.length);
  const filtered = !!query.trim() || filter !== 'all';

  return (
    <div className="jg-art-hub">
      <div className="jg-art-controls">
        <label className="jg-art-search">
          <Search size={16} aria-hidden="true" />
          <input
            type="search"
            aria-label="Search artifacts"
            placeholder="Search work, files and knowledge"
            value={query}
            onChange={event => onFiltersChange({ filter, query: event.target.value })}
          />
        </label>
        <select className="jg-art-filter" aria-label="Show artifacts" value={filter}
          onChange={event => onFiltersChange({ query, filter: event.target.value as HubFilter })}>
          <option value="all">All items</option>
          <option value="creating">In progress ({summary.beingCreatedCount})</option>
          <option value="created">Created ({summary.createdCount})</option>
          <option value="diagram">Diagrams</option>
          <option value="knowledge">Knowledge ({summary.knowledgeCount})</option>
        </select>
        <button type="button" className="jg-art-refresh-btn" disabled={loading}
          onClick={() => setRevision(n => n + 1)} aria-label="Refresh artifacts" title="Refresh artifacts">
          <RefreshCw size={16} />
        </button>
        <button type="button" className="jg-art-refresh-btn" onClick={() => onNavigate('settings:memory')}
          aria-label="Memory settings" title="Memory settings">
          <Settings2 size={16} />
        </button>
      </div>

      {!loading && unavailable.length > 0 && (
        <p className="jg-plans-notice" role="status">Couldn’t load {unavailable.join(', ')}. Refresh to retry.</p>
      )}
      {empty && (loading ? (
        <p className="jg-art-empty" role="status">Loading artifacts…</p>
      ) : (
        <div className="jg-art-empty-card">
          <Layers size={24} aria-hidden="true" />
          <strong role="status">{filtered
            ? filter === 'knowledge' ? 'No matching knowledge' : 'No matching items'
            : unavailable.length ? 'No items to display' : 'No artifacts yet'}</strong>
          <p>{filtered ? 'Try another search or clear the filters.'
            : 'Track work here and find the files, images and links it produces.'}</p>
          <div className="jg-art-empty-actions">
            {filtered ? (
              <button type="button" className="jg-art-link-btn"
                onClick={() => onFiltersChange({ filter: 'all', query: '' })}>Clear filters</button>
            ) : (
              <>
                <button type="button" className="jg-art-link-btn" onClick={() => onBrowse('plans')}>View plans</button>
                <button type="button" className="jg-art-link-btn" onClick={() => onBrowse('library')}>Open library</button>
              </>
            )}
          </div>
        </div>
      ))}

      {visibleGroups.length > 0 && (
        <section className="jg-art-section" aria-label="Artifact relationships">
          <div className="jg-art-grid">
            {visibleGroups.map((group) => (
              <article key={group.id} className="jg-art-card">
                <header className="jg-art-card-head">
                  <div className="jg-art-card-title">
                    <span className={`jg-art-kind-badge is-${group.kind}`}>
                      {groupIcon(group.kind)}
                      <span>{groupKindLabel(group.kind)}</span>
                    </span>
                    <h3>{group.title}</h3>
                  </div>
                  <div className="jg-art-card-meta">
                    {group.domain && <span className="jg-art-meta-pill">{group.domain}</span>}
                    {group.sessionId && (
                      <button
                        type="button"
                        className="jg-art-inline-btn"
                        onClick={() => onOpenChat(group.sessionId)}
                      >
                        Open chat <ExternalLink size={12} />
                      </button>
                    )}
                  </div>
                </header>

                <div className="jg-art-tracks">
                  {filter !== 'created' && group.inFlight.length > 0 && (
                    <div className="jg-art-track is-creating">
                      <div className="jg-art-track-head">
                        <span>In progress ({group.inFlight.length})</span>
                        <button type="button" className="jg-art-inline-btn" onClick={() => onBrowse('board')}>
                          Board →
                        </button>
                      </div>
                      <ul>
                        {group.inFlight.slice(0, 4).map((w) => (
                          <li key={w.id}>
                            <button type="button" className="jg-art-row-btn" onClick={() => onOpenWork({ kind: 'task', id: w.id, label: w.title })}>
                              <span className="jg-art-row-title">{w.title}</span>
                              <span className="jg-art-row-tags">
                                <span className="jg-art-state-pill">{w.state.replaceAll('_', ' ')}</span>
                                <span className="jg-art-owner-pill">{w.owner}</span>
                              </span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}

                  {filter === 'all' && group.inFlight.length > 0 && group.created.length > 0 && (
                    <div className="jg-art-connector" aria-hidden="true">
                      <ArrowRight size={15} />
                    </div>
                  )}

                  {filter !== 'creating' && group.created.length > 0 && (
                    <div className="jg-art-track is-created">
                      <div className="jg-art-track-head">
                        <span>Created ({group.created.length})</span>
                        <button type="button" className="jg-art-inline-btn" onClick={() => onBrowse('library')}>
                          Library →
                        </button>
                      </div>
                      <ul>
                        {group.created.slice(0, 4).map((asset) => (
                          <li key={assetKey(asset)}>
                            <button
                              type="button"
                              className="jg-art-row-btn"
                              onClick={() => onOpenWork({ kind: 'asset', id: asset.id, label: asset.label, sessionId: asset.sessionId })}
                            >
                              <span className="jg-art-asset-label">
                                {assetIcon(asset.kind)}
                                <span>{asset.label}</span>
                              </span>
                              <span className="jg-art-owner-pill">{asset.kind}</span>
                            </button>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              </article>
            ))}
          </div>
        </section>
      )}

      {/* Knowledge & Wiki section */}
      {showKnowledge && visibleKnowledge.length > 0 && (
        <section className="jg-art-knowledge" aria-label="Knowledge and Wiki">
          <div className="jg-art-section-head">
            <h3>
              <BookOpen size={15} /> Knowledge ({visibleKnowledge.length})
            </h3>
            <div className="jg-art-section-actions">
              <button type="button" className="jg-art-inline-btn" onClick={() => onBrowse('library')}>
                Library →
              </button>
            </div>
          </div>
          <div className="jg-art-knowledge-grid">
            {visibleKnowledge.slice(0, filter === 'knowledge' ? 24 : 6).map((item) => (
              <article key={item.id} className="jg-art-k-card">
                <div className="jg-art-k-top">
                  <strong>{item.title}</strong>
                  <span className="jg-art-meta-pill">{item.kind}</span>
                </div>
                {item.summary && <p>{item.summary}</p>}
                {item.tags.length > 0 && (
                  <div className="jg-art-k-tags">
                    {item.tags.slice(0, 4).map((t) => (
                      <span key={t} className="jg-art-owner-pill">
                        {t}
                      </span>
                    ))}
                  </div>
                )}
              </article>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
