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
  Link2,
  MessageSquare,
  Network,
  RefreshCw,
  Search,
  Sparkles,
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
import { SavedDiagram } from '../diagrams/SavedDiagram.tsx';
import './artifacts-hub.css';

type HubFilter = 'all' | 'creating' | 'created' | 'knowledge' | 'diagrams';

function isArtifactRow(x: unknown): x is CreatedArtifactItem {
  const row = x as CreatedArtifactItem;
  return (
    !!row &&
    (row.kind === 'image' || row.kind === 'file' || row.kind === 'link' ||
      (row.kind === 'diagram' && !!row.sessionId && typeof row.sessionId === 'string' && /^diagram-\d+-\d+$/.test(row.id))) &&
    typeof row.id === 'string' &&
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
  onOpenTab,
  onOpenChat,
  onNavigate,
}: {
  gateway: Gateway;
  onOpenTab: (tab: 'library' | 'live' | 'board' | 'plans') => void;
  onOpenChat: (sessionId?: string) => void;
  onNavigate: (dest: string) => void;
}) {
  const [filter, setFilter] = useState<HubFilter>('all');
  const [selected, setSelected] = useState<CreatedArtifactItem | null>(null);
  const [libraryFailed, setLibraryFailed] = useState(false);
  const [query, setQuery] = useState('');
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
        setGoals(goalsRes?.goals ?? []);
        setBoard(boardRes);
        setProjects(Array.isArray(projectsRes) ? projectsRes : []);
        const rawItems = Array.isArray(libRes?.items) ? libRes.items.filter(isArtifactRow) : [];
        setLibraryFailed(!Array.isArray(libRes?.items));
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
  }, [refresh]);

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
    if (filter === 'diagrams') {
      return summary.groups.map(group => ({
        ...group, inFlight: [], created: group.created.filter(item => item.kind === 'diagram'),
      })).filter(group => group.created.length > 0);
    }
    if (filter === 'creating') return summary.groups.filter((g) => g.inFlight.length > 0);
    if (filter === 'created') return summary.groups.filter((g) => g.created.length > 0);
    if (filter === 'knowledge') return [];
    return summary.groups;
  }, [summary.groups, filter]);

  const visibleKnowledge = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return knowledge;
    return knowledge.filter((k) =>
      `${k.title} ${k.summary} ${k.tags.join(' ')}`.toLowerCase().includes(q),
    );
  }, [knowledge, query]);

  return (
    <div className="jg-art-hub">
      {/* Top metrics & relationship filter strip */}
      <div className="jg-art-controls">
        <div className="jg-art-filters" role="group" aria-label="Artifact lifecycle filter">
          <button
            type="button"
            aria-pressed={filter === 'all'}
            className={`jg-art-filter-btn ${filter === 'all' ? 'is-active' : ''}`}
            onClick={() => setFilter('all')}
          >
            <Layers size={14} />
            <span>All Relationships</span>
            <span className="jg-art-count">{summary.linkedGroupsCount}</span>
          </button>
          <button
            type="button"
            aria-pressed={filter === 'creating'}
            className={`jg-art-filter-btn ${filter === 'creating' ? 'is-active' : ''}`}
            onClick={() => setFilter('creating')}
          >
            <Sparkles size={14} />
            <span>Being Created</span>
            <span className="jg-art-count">{summary.beingCreatedCount}</span>
          </button>
          <button
            type="button"
            aria-pressed={filter === 'created'}
            className={`jg-art-filter-btn ${filter === 'created' ? 'is-active' : ''}`}
            onClick={() => setFilter('created')}
          >
            <FileText size={14} />
            <span>Created</span>
            <span className="jg-art-count">{summary.createdCount}</span>
          </button>
          <button type="button" aria-pressed={filter === 'diagrams'}
            className={'jg-art-filter-btn' + (filter === 'diagrams' ? ' is-active' : '')}
            onClick={() => setFilter('diagrams')}>
            <Network size={14} />
            <span>Diagrams</span>
            <span className="jg-art-count">{created.filter(item => item.kind === 'diagram').length}</span>
          </button>
          <button
            type="button"
            aria-pressed={filter === 'knowledge'}
            className={`jg-art-filter-btn ${filter === 'knowledge' ? 'is-active' : ''}`}
            onClick={() => setFilter('knowledge')}
          >
            <BookOpen size={14} />
            <span>Knowledge</span>
            <span className="jg-art-count">{summary.knowledgeCount}</span>
          </button>
        </div>

        <div className="jg-art-search-wrap">
          <label className="jg-art-search">
            <Search size={14} aria-hidden="true" />
            <input
              type="search"
              placeholder="Filter objectives, work, files, or knowledge…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          <button
            type="button"
            className="jg-art-refresh-btn"
            onClick={() => void refresh()}
            disabled={loading}
            title="Refresh artifacts and work"
          >
            <RefreshCw size={14} />
          </button>
        </div>
      </div>

      {selected && <SavedDiagram key={selected.id} gateway={gateway} asset={selected} close={() => setSelected(null)} />}
      {libraryFailed && !loading && <p role="alert">The asset library is unavailable. Refresh to retry.</p>}
      {/* Lineage Groups: Objective / Project / Session -> Being Created -> Created */}
      {filter !== 'knowledge' && (
        <section className="jg-art-section" aria-label="Artifact relationships">
          {loading && visibleGroups.length === 0 ? (
            <p className="jg-art-empty" role="status">
              Mapping objectives, in-flight work, and created artifacts…
            </p>
          ) : filter === 'diagrams' && visibleGroups.length === 0 ? (
            libraryFailed ? null : <p className="jg-art-empty">No matching diagrams in recent replies.</p>
          ) : visibleGroups.length === 0 ? (
            <div className="jg-art-empty-card">
              <Layers size={18} />
              <div>
                <strong>No matching artifacts or active work yet.</strong>
                <p>
                  Everything Jaeger builds — plans, files, images, pages, and research — links here so you can see
                  what is being created and what has already shipped.
                </p>
                <div className="jg-art-empty-actions">
                  <button type="button" className="jg-art-link-btn" onClick={() => onOpenTab('plans')}>
                    Create a Project Plan
                  </button>
                  <button type="button" className="jg-art-link-btn" onClick={() => onOpenTab('library')}>
                    Open Asset Browser
                  </button>
                </div>
              </div>
            </div>
          ) : (
            <div className="jg-art-grid">
              {visibleGroups.map((group) => (
                <article key={group.id} className="jg-art-card">
                  <header className="jg-art-card-head">
                    <div className="jg-art-card-title">
                      <span className={`jg-art-kind-badge is-${group.kind}`}>
                        {groupIcon(group.kind)}
                        <span>{groupKindLabel(group.kind)}</span>
                      </span>
                      <h3>{group.title}{group.kind === 'session' && group.created.some(item => item.kind === 'diagram')
                        ? ' · ' + new Date(group.created[0].timestamp).toLocaleString() : ''}</h3>
                    </div>
                    <div className="jg-art-card-meta">
                      {group.domain && <span className="jg-art-meta-pill">{group.domain}</span>}
                      {group.sessionId && (
                        <button
                          type="button"
                          className="jg-art-inline-btn"
                          onClick={() => onOpenChat(group.sessionId)}
                        >
                          Open Chat <ExternalLink size={12} />
                        </button>
                      )}
                    </div>
                  </header>

                  <div className="jg-art-tracks">
                    {group.inFlight.length > 0 && (
                      <div className="jg-art-track is-creating">
                        <div className="jg-art-track-head">
                          <span>Being Created ({group.inFlight.length})</span>
                          <button type="button" className="jg-art-inline-btn" onClick={() => onOpenTab('board')}>
                            Board →
                          </button>
                        </div>
                        <ul>
                          {group.inFlight.slice(0, 4).map((w) => (
                            <li key={w.id}>
                              <button type="button" className="jg-art-row-btn" onClick={() => onOpenTab('live')}>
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

                    {group.inFlight.length > 0 && group.created.length > 0 && (
                      <div className="jg-art-connector" aria-hidden="true">
                        <ArrowRight size={15} />
                      </div>
                    )}

                    {group.created.length > 0 && (
                      <div className="jg-art-track is-created">
                        <div className="jg-art-track-head">
                          <span>Created ({group.created.length})</span>
                          {filter !== 'diagrams' && (group.created.some(asset => asset.kind === 'diagram') ?
                            <button type="button" className="jg-art-inline-btn" onClick={() => setFilter('diagrams')}>
                              All diagrams →
                            </button> :
                            <button type="button" className="jg-art-inline-btn" onClick={() => onOpenTab('library')}>
                              Inspect all →
                            </button>)}

                        </div>
                        <ul>
                          {(filter === 'diagrams' ? group.created : group.created.slice(0, 4)).map((asset) => (
                            <li key={asset.id}>
                              <button
                                type="button"
                                className="jg-art-row-btn"
                                onClick={() => asset.kind === 'diagram' ? setSelected(asset) : onOpenTab('library')}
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
          )}
        </section>
      )}

      {/* Knowledge & Wiki section */}
      {(filter === 'all' || filter === 'knowledge') && visibleKnowledge.length > 0 && (
        <section className="jg-art-knowledge" aria-label="Knowledge and Wiki">
          <div className="jg-art-section-head">
            <h3>
              <BookOpen size={15} /> Knowledge &amp; Learned Context ({visibleKnowledge.length})
            </h3>
            <div className="jg-art-section-actions">
              <button type="button" className="jg-art-inline-btn" onClick={() => onOpenTab('library')}>
                Browse Library →
              </button>
              <button type="button" className="jg-art-inline-btn" onClick={() => onNavigate('settings:memory')}>
                Memory Settings →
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
