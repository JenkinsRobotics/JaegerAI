// Pure relationship model uniting "Being Created" (Goals, Board work, Project Plans)
// and "Created" (Files, Images, Links, Knowledge/Wiki) so users can trace every asset
// back to the objective, work item, agent, or session that produced it.

import type { AutonomyBoardState, Goal } from '../Work.tsx';
import { assetKey } from './workNavigation.ts';
import type { ProjectRecord } from '../gateway/projectsPlans.ts';

type AutonomyBoardItem = NonNullable<AutonomyBoardState['items']>[number];

export interface CreatedArtifactItem {
  id: string;
  kind: 'image' | 'file' | 'link' | 'diagram';
  label: string;
  value: string;
  sessionId: string;
  sessionTitle: string;
  timestamp: number;
  /** Optional explicit lineage foreign keys when persisted by Gateway. */
  goalId?: string;
  planId?: string;
  projectId?: string;
  runId?: string;
  agentId?: string;
}

export interface KnowledgeEntryItem {
  id: string;
  kind: 'learning' | 'wiki';
  title: string;
  summary: string;
  tags: string[];
  updatedAt: number;
}

export interface WorkInFlightNode {
  id: string;
  title: string;
  state: string;
  owner: string;
  goalId?: string;
  goalTitle?: string;
  brief?: string;
}

export interface ArtifactLineageGroup {
  id: string;
  title: string;
  kind: 'goal' | 'project' | 'session' | 'unlinked';
  status?: string;
  domain?: string;
  inFlight: WorkInFlightNode[];
  created: CreatedArtifactItem[];
  sessionId?: string;
}

export interface ArtifactsRelationshipSummary {
  beingCreatedCount: number;
  createdCount: number;
  knowledgeCount: number;
  knowledge: KnowledgeEntryItem[];
  linkedGroupsCount: number;
  groups: ArtifactLineageGroup[];
}

function normalizeToken(text: string): string {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, ' ').trim();
}

function matchesFilter(haystack: string, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return haystack.toLowerCase().includes(q);
}

/**
 * Connect Goals, active Board items, Projects, and Created Library assets into
 * traceable lineage groups so "what we're building" and "what we built" live together.
 */
export function buildArtifactRelationships(input: {
  goals?: Goal[];
  boardItems?: AutonomyBoardItem[];
  projects?: ProjectRecord[];
  created?: CreatedArtifactItem[];
  knowledge?: KnowledgeEntryItem[];
  query?: string;
}): ArtifactsRelationshipSummary {
  const query = (input.query ?? '').trim();
  const goals = input.goals ?? [];
  const boardItems = input.boardItems ?? [];
  const projects = input.projects ?? [];
  const created = input.created ?? [];
  const knowledge = input.knowledge ?? [];

  const goalMap = new Map<string, Goal>();
  for (const g of goals) {
    if (g.goal_id) goalMap.set(g.goal_id, g);
  }

  const inFlightItems = boardItems.filter(
    (item) => item.state !== 'done' && item.state !== 'cancelled',
  );

  const groups: ArtifactLineageGroup[] = [];
  const claimedCreatedIds = new Set<string>();
  const claimedBoardIds = new Set<string>();

  // 1. Goal-rooted lineage groups (Objective -> In-Flight Work -> Related Created Assets)
  for (const goal of goals) {
    const goalKey = normalizeToken(goal.title);
    const matchingWork = inFlightItems
      .filter((item) => item.goal_id === goal.goal_id)
      .map<WorkInFlightNode>((item) => {
        claimedBoardIds.add(item.item_id);
        return {
          id: item.item_id,
          title: item.title,
          state: item.state,
          owner: item.holder || item.for_bot || 'Jaeger',
          goalId: goal.goal_id,
          goalTitle: goal.title,
          brief: item.brief,
        };
      });

    const matchingCreated = created.filter((asset) => {
      if (claimedCreatedIds.has(assetKey(asset))) return false;
      if (asset.goalId && asset.goalId === goal.goal_id) {
        claimedCreatedIds.add(assetKey(asset));
        return true;
      }
      if (!goalKey || goalKey.length < 3) return false;
      if (asset.kind === 'diagram') return false;
      const hay = normalizeToken(`${asset.label} ${asset.sessionTitle} ${asset.value}`);
      if (hay.includes(goalKey)) {
        claimedCreatedIds.add(assetKey(asset));
        return true;
      }
      return false;
    });

    if (matchingWork.length > 0 || matchingCreated.length > 0 || goal.status === 'active') {
      groups.push({
        id: `goal:${goal.goal_id}`,
        title: goal.title,
        kind: 'goal',
        status: goal.status,
        domain: goal.domain,
        inFlight: matchingWork,
        created: matchingCreated,
      });
    }
  }

  // 2. Project-rooted lineage groups for created assets matching project names
  for (const proj of projects) {
    const projKey = normalizeToken(proj.name);
    if (!projKey || projKey.length < 3) continue;
    const matchingCreated = created.filter((asset) => {
      if (claimedCreatedIds.has(assetKey(asset))) return false;
      if (asset.projectId && asset.projectId === proj.id) {
        claimedCreatedIds.add(assetKey(asset));
        return true;
      }
      if (asset.kind === 'diagram') return false;
      const hay = normalizeToken(`${asset.label} ${asset.sessionTitle} ${asset.value}`);
      if (hay.includes(projKey)) {
        claimedCreatedIds.add(assetKey(asset));
        return true;
      }
      return false;
    });
    if (matchingCreated.length > 0) {
      groups.push({
        id: `project:${proj.id}`,
        title: proj.name,
        kind: 'project',
        status: proj.status,
        inFlight: [],
        created: matchingCreated,
      });
    }
  }

  // 3. Remaining in-flight work items not attached to a Goal
  const unlinkedWork: WorkInFlightNode[] = inFlightItems
    .filter((item) => !claimedBoardIds.has(item.item_id))
    .map((item) => ({
      id: item.item_id,
      title: item.title,
      state: item.state,
      owner: item.holder || item.for_bot || 'Jaeger',
      goalId: item.goal_id,
      goalTitle: item.goal_id ? goalMap.get(item.goal_id)?.title : undefined,
      brief: item.brief,
    }));

  if (unlinkedWork.length > 0) {
    groups.push({
      id: 'work:standalone',
      title: 'Active Work Queue',
      kind: 'unlinked',
      status: 'active',
      inFlight: unlinkedWork,
      created: [],
    });
  }

  // 4. Remaining created artifacts grouped by originating Session (Session -> Created Assets)
  const bySession = new Map<string, { title: string; items: CreatedArtifactItem[] }>();
  for (const asset of created) {
    if (claimedCreatedIds.has(assetKey(asset))) continue;
    const entry = bySession.get(asset.sessionId) ?? {
      title: asset.sessionTitle || 'Conversation Outputs',
      items: [],
    };
    entry.items.push(asset);
    bySession.set(asset.sessionId, entry);
  }
  for (const [sessionId, entry] of bySession.entries()) {
    groups.push({
      id: `session:${sessionId}`,
      title: entry.title,
      kind: 'session',
      sessionId,
      inFlight: [],
      created: entry.items,
    });
  }

  // Apply search query across groups while preserving relationship context
  const filteredGroups = query
    ? groups
        .map((g) => {
          const groupMatch = matchesFilter(`${g.title} ${g.domain ?? ''}`, query);
          if (groupMatch) return g;
          const nextInFlight = g.inFlight.filter((w) =>
            matchesFilter(`${w.title} ${w.owner} ${w.state} ${w.brief ?? ''}`, query),
          );
          const nextCreated = g.created.filter((c) =>
            matchesFilter(`${c.label} ${c.value} ${c.kind} ${c.sessionTitle}`, query),
          );
          return { ...g, inFlight: nextInFlight, created: nextCreated };
        })
        .filter((g) => g.inFlight.length > 0 || g.created.length > 0 || matchesFilter(g.title, query))
    : groups;

  const filteredKnowledge = knowledge.filter((entry) =>
    matchesFilter(`${entry.title} ${entry.summary} ${entry.tags.join(' ')}`, query),
  );

  return {
    beingCreatedCount: filteredGroups.reduce((count, group) => count + group.inFlight.length, 0),
    createdCount: filteredGroups.reduce((count, group) => count + group.created.length, 0),
    knowledgeCount: filteredKnowledge.length,
    knowledge: filteredKnowledge,
    linkedGroupsCount: filteredGroups.length,
    groups: filteredGroups,
  };
}
