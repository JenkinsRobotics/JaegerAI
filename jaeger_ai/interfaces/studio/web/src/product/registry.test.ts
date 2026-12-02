import {describe, it, expect} from 'vitest';
import {extendSections, productPage, enginePages} from './registry';
describe('JaegerAI composition', () => {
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
