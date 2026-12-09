import {describe, it, expect} from 'vitest';
import {extendSections, productPage, productURL, enginePages} from './registry';
describe('JaegerAI composition', () => {
  it('opens the new live Office, assignments and logs without the old shell', () => {
    for (const [id, view] of [['ai-office','office'],['ai-assignments','assignments'],['ai-logs','logs']]) {
      const url = new URL(productURL(id, 'dark'), location.origin);
      expect(url.pathname).toBe('/experience/');
      expect(url.searchParams.get('view')).toBe(view);
      expect(url.searchParams.get('foundation')).toBe('1');
      expect(url.searchParams.get('job_session')).toBe(view === 'assignments' ? 'sess_jaeger_chat' : null);
    }
    expect(productPage('ai-roster').path).toBe('/office');
    expect(enginePages.integrations).toBeUndefined(); // Native 1.6 messaging remains configurable.
  });
  it('retains every foundation section and adds Office and Studio', () => {
    const base=['chat','space','customize','animatronics','robot','settings'].map(id=>({id,title:id,icon:'folder',items:[{id:id+'-original',label:id,icon:'folder'}]}));
    const extended=extendSections(base);
    for(const section of base) expect(extended.find(s=>s.id===section.id)?.items).toContainEqual(section.items[0]);
    expect(extended.map(s=>s.id)).toEqual(expect.arrayContaining(['office','studio']));
    expect(base.every(s=>s.items.length===1)).toBe(true);
  });
  it('settings links keep their own shell selection and reach real feature pages', () => {
    expect(productPage('ai-settings').path).toBe('/settings');
    expect(productPage('ai-settings-settings').path).toBe('/settings');
    expect(productPage('ai-models-settings').path).toBe('/models');
    expect(Object.values(enginePages).every(page=>Boolean(productPage(page)))).toBe(true);
  });
});
