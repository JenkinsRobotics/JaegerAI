import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import { resolveViewState } from './viewStateModel.ts';
import { isEditableTarget, matchNavigationShortcut } from './keyboardShortcuts.ts';
import { describeResponsiveRegion, resolveDeviceRegion } from '../shell/responsiveRegion.ts';
import { applyViewportSizeClass } from '../shell/sizeClass.ts';

describe('ViewState precedence', () => {
  it('resolves loading > error > empty > ready deterministically', () => {
    assert.equal(resolveViewState({ loading: true, error: 'boom', empty: true }), 'loading');
    assert.equal(resolveViewState({ loading: false, error: 'boom', empty: true }), 'error');
    assert.equal(resolveViewState({ loading: false, error: '   ', empty: true }), 'empty');
    assert.equal(resolveViewState({ loading: false, error: null, empty: false }), 'ready');
  });
});

describe('keyboardShortcuts', () => {
  it('suppresses shortcuts when focus is inside editable inputs', () => {
    assert.equal(isEditableTarget({ tagName: 'INPUT' }), true);
    assert.equal(isEditableTarget({ tagName: 'TEXTAREA' }), true);
    assert.equal(isEditableTarget({ tagName: 'DIV', isContentEditable: true }), true);
    assert.equal(isEditableTarget({ tagName: 'DIV', getAttribute: () => 'textbox' }), true);
    assert.equal(isEditableTarget({ tagName: 'BUTTON', getAttribute: () => null }), false);

    assert.equal(
      matchNavigationShortcut({ key: '?', shiftKey: true, target: { tagName: 'INPUT' } }),
      null,
    );
    assert.equal(
      matchNavigationShortcut({ key: '1', code: 'Digit1', altKey: true, target: { tagName: 'TEXTAREA' } }),
      null,
    );
  });

  it('matches help overlay, Escape dismiss, and Alt+1..5 navigation without conflicting with Cmd+K', () => {
    assert.equal(matchNavigationShortcut({ key: '?', shiftKey: true }), 'help.toggleShortcuts');
    assert.equal(matchNavigationShortcut({ key: 'Escape' }, { helpOpen: true }), 'help.closeShortcuts');
    assert.equal(matchNavigationShortcut({ key: 'Escape' }, { helpOpen: false }), null);
    assert.equal(matchNavigationShortcut({ key: 'k', metaKey: true }), null);
    assert.equal(matchNavigationShortcut({ key: '1', code: 'Digit1', altKey: true }), 'nav.chat');
    assert.equal(matchNavigationShortcut({ key: '3', code: 'Digit3', altKey: true }), 'nav.liveWork');
    assert.equal(matchNavigationShortcut({ key: '5', code: 'Digit5', altKey: true }), 'nav.settings');
  });
});

describe('responsiveRegion breakpoints', () => {
  it('classifies iPhone, iPad portrait/landscape, and Mac regions and syncs dataset.region', () => {
    assert.equal(resolveDeviceRegion(390, 844), 'iphone');
    assert.equal(resolveDeviceRegion(844, 390), 'iphone'); // short-height phone landscape
    assert.equal(resolveDeviceRegion(768, 1024), 'ipad-portrait');
    assert.equal(resolveDeviceRegion(1024, 768), 'ipad-landscape');
    assert.equal(resolveDeviceRegion(1440, 900), 'mac');

    assert.equal(describeResponsiveRegion(390, 844).hasBottomBar, true);
    assert.equal(describeResponsiveRegion(768, 1024).columns, 2);
    assert.equal(describeResponsiveRegion(1440, 900).columns, 3);

    const fakeRoot = { dataset: {} as Record<string, string> } as unknown as HTMLElement;
    applyViewportSizeClass(fakeRoot, 390, 844);
    assert.equal(fakeRoot.dataset.region, 'iphone');
    assert.equal(fakeRoot.dataset.sizeClass, 'compact');

    applyViewportSizeClass(fakeRoot, 1440, 900);
    assert.equal(fakeRoot.dataset.region, 'mac');
    assert.equal(fakeRoot.dataset.sizeClass, 'expanded');
  });
});
