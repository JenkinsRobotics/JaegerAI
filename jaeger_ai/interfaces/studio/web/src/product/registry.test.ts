import { createElement } from 'react';
import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { render, cleanup } from '@testing-library/react';
import {
  extendSections,
  productPage,
  productPages,
  productURL,
  enginePages,
  nativeProductRoute,
  type ProductPageId,
} from './registry';
import { ProductPage } from './ProductPage';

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
  });

  it('retains every foundation section and adds Office and Studio', () => {
    const base = ['chat', 'space', 'customize', 'animatronics', 'robot', 'settings'].map((id) => ({
      id,
      title: id,
      icon: 'folder',
      items: [{ id: id + '-original', label: id, icon: 'folder' }],
    }));
    const extended = extendSections(base);
    for (const section of base) expect(extended.find((s) => s.id === section.id)?.items).toContainEqual(section.items[0]);
    expect(extended.map((s) => s.id)).toEqual(expect.arrayContaining(['office', 'studio']));
    expect(base.every((s) => s.items.length === 1)).toBe(true);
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
