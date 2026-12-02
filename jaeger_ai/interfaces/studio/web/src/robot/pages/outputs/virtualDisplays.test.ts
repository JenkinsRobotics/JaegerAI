import { expect, test } from 'vitest';
import { added, load, save, type VirtualDisplay } from './virtualDisplays.ts';

test('virtual displays are numbered, saved and read back, and bad saved data is dropped', () => {
  localStorage.clear();
  const two = added(added([], 512), 256);
  expect(two.map(d => d.name)).toEqual(['Display 1', 'Display 2']);
  expect(added([two[1]], 512)[1].name).toBe('Display 3');
  save(two);
  expect(load()).toEqual(two);
  localStorage.setItem('virtual-displays', '[{"id":"x","name":"n","size":7},"junk"]');
  expect(load()).toEqual([]);
  localStorage.setItem('virtual-displays', 'not json');
  expect(load()).toEqual([]);
});

test('new display identifiers stay unique and fit the native window contract', () => {
  const displays = Array.from({length: 20}).reduce<VirtualDisplay[]>((rows) => added(rows, 512), []);
  expect(new Set(displays.map(d => d.id)).size).toBe(20);
  expect(displays.every(d => /^[a-z0-9]{1,24}$/.test(d.id))).toBe(true);
});

test('browser display windows report their real open state, close, and report blocked popups', async () => {
  const { popOut, openWindows, closeWindow } = await import('./virtualDisplays.ts');
  const { vi } = await import('vitest');
  const popup = { closed: false, close() { this.closed = true; } };
  const spy = vi.spyOn(window, 'open').mockReturnValue(popup as Window);
  try {
    await popOut({id:'browser',name:'Browser',size:512});
    expect(await openWindows()).toContain('browser');
    await closeWindow('browser');
    expect(popup.closed).toBe(true);
    expect(await openWindows()).not.toContain('browser');
    spy.mockReturnValue(null);
    await expect(popOut({id:'blocked',name:'Blocked',size:512})).rejects.toThrow('Allow pop-up');
  } finally { spy.mockRestore(); }
});
