import { createElement } from 'react';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import {
  productPage,
  productPages,
  productURL,
  enginePages,
  nativeProductRoute,
  type ProductPageId,
} from './registry';
import { ProductPage } from './ProductPage';
import { sections } from '../navigation';

describe('JaegerAI composition', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        json: async () => ({ ok: true, items: [], workers: [], check_backs: [], plans: [], goals: [], workflows: [] }),
      }),
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('opens the new live Office, assignments and logs without the old shell', () => {
    for (const [id, view] of [['ai-office', 'office'], ['ai-assignments', 'assignments'], ['ai-logs', 'logs']]) {
      const url = new URL(productURL(id, 'dark'), location.origin);
      expect(url.pathname).toBe('/experience/');
      expect(url.searchParams.get('view')).toBe(view);
      expect(url.searchParams.get('foundation')).toBe('1');
      expect(url.searchParams.get('job_session')).toBe(view === 'assignments' ? 'sess_jaeger_chat' : null);
    }
    expect(productPage('ai-roster').path).toBe('/office');
    expect(enginePages.integrations).toBeUndefined();
    expect(enginePages.subagents).toBeUndefined();
  });

  it('keeps every original sidebar route plus side-by-side Chat v2 under the shell sections', () => {
    const navigation = sections(() => null);
    expect(navigation.map(section => section.title)).toEqual(['Chat', 'Chat v2', 'Work', 'Agents', 'Studio', 'Robot', 'Settings']);
    const namedPages = [
      'chat', 'chat-v2', 'rooms', 'pages', 'routines', 'board', 'efficiency', 'workspace', 'tasks', 'goals', 'subagents',
      'cadence', 'proposals', 'scheduled', 'integrations', 'skills', 'tools', 'perform', 'scenes', 'sequences',
      'bitmaps', 'editors', 'droid', 'device', 'outputs', 'system', 'avatars', 'character', 'demo', 'assets',
      'settings-home', 'ai-work', 'ai-goals', 'ai-research', 'ai-memory', 'ai-integrations', 'ai-tools', 'ai-skills',
      'ai-droid', 'ai-live', 'ai-settings-settings', 'ai-models-settings', 'ai-integrations-settings',
      'ai-office', 'ai-assignments', 'ai-logs', 'ai-roster', 'ai-agents', 'ai-feed', 'ai-creator', 'ai-youtube',
      'ai-studio', 'ai-media',
    ];
    const routeIds = navigation.flatMap(section => section.items.map(item => item.id));
    expect(new Set(routeIds).size).toBe(routeIds.length);
    expect(routeIds).toEqual(expect.arrayContaining(namedPages));
  });

  it('settings links keep their own shell selection and reach real feature pages', () => {
    expect(productPage('ai-settings').path).toBe('/settings');
    expect(productPage('ai-settings-settings').path).toBe('/settings');
    expect(productPage('ai-models-settings').path).toBe('/models');
    expect(Object.values(enginePages).every((page) => Boolean(productPage(page)))).toBe(true);
  });

  it('resolves native route descriptors for all 22 productPages and aliases', () => {
    const ids = Object.keys(productPages) as ProductPageId[];
    expect(ids).toHaveLength(22);
    for (const id of ids) {
      const route = nativeProductRoute(id);
      expect(route).toBeDefined();
      expect(route?.id).toBe(id);
    }
    expect(nativeProductRoute('ai-office')?.kind).toBe('office');
    expect(nativeProductRoute('ai-assignments')?.kind).toBe('assignments');
    expect(nativeProductRoute('ai-logs')?.kind).toBe('logs');
    expect(nativeProductRoute('ai-live')?.kind).toBe('live');
    expect(nativeProductRoute('ai-chat')?.kind).toBe('chat');
    expect(nativeProductRoute('ai-models-settings')).toMatchObject({ id: 'ai-models', kind: 'workspace' });
  });

  it('renders native feature sections without nested iframes', () => {
    const { container } = render(createElement(ProductPage, { page: 'ai-logs', theme: 'dark' }));
    const section = container.querySelector('section.ai-feature.ai-feature-native');
    expect(section).not.toBeNull();
    expect(section?.getAttribute('data-page')).toBe('ai-logs');
    expect(container.querySelectorAll('iframe')).toHaveLength(0);
  });
});
