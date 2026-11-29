"""The NexusUI app's native macOS parts (PyObjC, already there with pywebview): the menu-bar item with the Swift
shell's menus (StatusItemController, DroidMenuController, MacControlMenuController) and the global hotkey.

Runs inside pywebview's Cocoa app; install() is called on the main thread. The menu is rebuilt each time it opens,
from the same shell.Actions the screen's Shell tab uses.
"""
from __future__ import annotations

from pathlib import Path
import threading

import AppKit
import Foundation
import objc
from PyObjCTools import AppHelper

from . import shell

_REPO_ROOT = Path(__file__).resolve().parents[3]


def _load_asset_image(*rel_paths: str, size: tuple[float, float] | None = None):
    for rel in rel_paths:
        p = _REPO_ROOT / rel
        if p.is_file():
            img = AppKit.NSImage.alloc().initWithContentsOfFile_(str(p))
            if img is not None:
                if size is not None:
                    img.setSize_(size)
                return img
    return None


def apply_app_identity() -> None:
    """Set the macOS Dock icon and app name to Jaeger AI instead of generic python3.12."""
    try:
        info = Foundation.NSBundle.mainBundle().infoDictionary()
        if info is not None:
            info['CFBundleName'] = 'Jaeger AI'
            info['CFBundleDisplayName'] = 'Jaeger AI'
    except Exception:  # noqa: BLE001
        pass
    try:
        icon = _load_asset_image(
            'jaeger_ai/interfaces/macos-shell/Resources/AppIcon.icns',
            'packages/jaeger-ui-kit/assets/icons/jaeger_app_icon_128.png',
            'jaeger_ai/interfaces/ui/public/jaeger-icon-512.png',
        )
        if icon is not None:
            AppKit.NSApp.setApplicationIconImage_(icon)
    except Exception:  # noqa: BLE001
        pass

KEYS = {'space': 49, 'j': 38, 'k': 40, 'return': 36}
MODS = {'ctrl': AppKit.NSEventModifierFlagControl, 'opt': AppKit.NSEventModifierFlagOption,
        'cmd': AppKit.NSEventModifierFlagCommand, 'shift': AppKit.NSEventModifierFlagShift}
DEVICE_MODS = MODS['ctrl'] | MODS['opt'] | MODS['cmd'] | MODS['shift']


def parse_hotkey(spec: str) -> tuple[int, int]:
    """'ctrl-opt-j' -> (keyCode, modifier mask). Same spelling as the Swift app's JaegerHotkey plist key."""
    *mods, key = spec.lower().split('-')
    mask = 0
    for m in mods:
        mask |= MODS[m]
    return KEYS[key], mask


def alert(title: str, text: str, buttons=('OK',)) -> int:
    a = AppKit.NSAlert.alloc().init()
    a.setMessageText_(title); a.setInformativeText_(text)
    for b in buttons:
        a.addButtonWithTitle_(b)
    AppKit.NSApp.activateIgnoringOtherApps_(True)
    return int(a.runModal()) - AppKit.NSAlertFirstButtonReturn


class JaegerAppDelegate(AppKit.NSObject):
    """Proper macOS Dock reopen + clean Cmd+Q / Dock Quit delegate so Dock and Menu Bar never fight."""

    def initWithActions_quit_prev_(self, actions, quit_app, prev_delegate):
        self = objc.super(JaegerAppDelegate, self).init()
        self.actions = actions
        self.quit_app = quit_app
        self.prev_delegate = prev_delegate
        return self

    def applicationShouldHandleReopen_hasVisibleWindows_(self, sender, has_visible):
        # Clicking the Dock icon always restores, un-minimizes, and focuses the Jaeger AI window.
        self.actions._show(True)
        return True

    def applicationShouldTerminate_(self, sender):
        try:
            self.quit_app()
        except Exception:  # noqa: BLE001
            pass
        return AppKit.NSTerminateNow

    def applicationSupportsSecureRestorableState_(self, sender):
        return True


class Menu(AppKit.NSObject):
    """The status item and its menu; every item calls Actions.run(name, arg) off the main thread."""

    def initWithActions_quit_pill_(self, actions, quit_app, pill):
        self = objc.super(Menu, self).init()
        self.actions, self.quit_app, self.pill = actions, quit_app, pill
        self.item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(AppKit.NSVariableStatusItemLength)
        self.menu = AppKit.NSMenu.alloc().init(); self.menu.setDelegate_(self); self.menu.setAutoenablesItems_(False)
        # Native macOS menu-bar UX: clicking the menu bar icon opens the status/iStat menu cleanly
        # without stealing or toggling focus away from the Dock desktop window.
        self.item.setMenu_(self.menu)
        self.handlers = {}
        self.refresh()
        return self

    # ── icon (StatusItemController: running/off icon, live CPU/GPU/Thinking telemetry, tooltip) ──
    @objc.python_method
    def refresh(self):
        st = self.actions.status()
        running = len(st['tasks']['running'])
        sysmon = st.get('sysmon') or {}
        cur = sysmon.get('current') or {}
        act = sysmon.get('agent_activity') or {}
        thinking = bool(act.get('thinking')) or running > 0
        pressure = str(cur.get('pressure_level') or 'nominal')
        cpu = float(cur.get('cpu_pct') or 0)
        gpu = float(cur.get('gpu_utilization_pct') or 0)
        ram = float(cur.get('ram_used_pct') or 0)
        swap = float(cur.get('swap_used_gb') or 0)

        if thinking:
            img = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_('arrow.triangle.2.circlepath', 'Jaeger')
            if img is not None:
                img.setTemplate_(True)
        else:
            icon_rel = (
                'jaeger_ai/interfaces/macos-shell/Resources/jaeger_icon_22.png'
                if st['gateway_up']
                else 'jaeger_ai/interfaces/macos-shell/Resources/jaeger_icon_off_22.png'
            )
            img = _load_asset_image(icon_rel, 'packages/jaeger-ui-kit/assets/icons/jaeger_icon_22.png', size=(18.0, 18.0))
            if img is None:
                sym = 'circle.hexagongrid.fill' if st['gateway_up'] else 'circle.hexagongrid'
                img = AppKit.NSImage.imageWithSystemSymbolName_accessibilityDescription_(sym, 'Jaeger')
                if img is not None:
                    img.setTemplate_(True)
        btn = self.item.button()
        if img is not None:
            btn.setImage_(img)
            btn.setImagePosition_(AppKit.NSImageLeft)

        # Compact iStat-style Menu Bar readout beside the Jaeger icon
        if not st['gateway_up']:
            bar_title = '' if img is not None else 'J'
        elif pressure == 'critical':
            bar_title = f' ⚠ RAM {ram:.0f}% · Swap {swap:.0f}G'
        elif pressure == 'high':
            bar_title = f' ⚠ {cpu:.0f}% · Swap {swap:.1f}G'
        elif thinking:
            bar_title = f' Thinking · {cpu:.0f}%/{gpu:.0f}%' if cur else ' Thinking'
        elif cur:
            bar_title = f' {cpu:.0f}% · G {gpu:.0f}%'
        else:
            bar_title = '' if img is not None else 'J'

        try:
            font = AppKit.NSFont.monospacedDigitSystemFontOfSize_weight_(11.0, AppKit.NSFontWeightMedium)
            attrs = {AppKit.NSFontAttributeName: font}
            btn.setAttributedTitle_(Foundation.NSAttributedString.alloc().initWithString_attributes_(bar_title, attrs))
        except Exception:  # noqa: BLE001
            btn.setTitle_(bar_title)

        tip_parts = ['Jaeger AI']
        if st['paused']:
            tip_parts.append('Paused')
        if not st['gateway_up']:
            tip_parts.append('Offline')
        else:
            if thinking:
                tip_parts.append(str(act.get('status_label') or f'{running} tasks running'))
            if cur:
                tip_parts.append(
                    f"CPU {cpu:.0f}% · GPU {gpu:.0f}% ({float(cur.get('gpu_in_use_gb') or 0):.1f}G)"
                    f" · RAM {float(cur.get('ram_used_gb') or 0):.1f}/{float(cur.get('ram_total_gb') or 32):.0f}G"
                    f" · Swap {swap:.1f}G · {pressure.title()}"
                )
        btn.setToolTip_(' — '.join(tip_parts))

    # ── the menu, rebuilt when it opens ──
    def menuNeedsUpdate_(self, menu):
        st = self.actions.status()
        menu.removeAllItems(); self.handlers = {}
        add, sep = self._add, lambda: menu.addItem_(AppKit.NSMenuItem.separatorItem())
        visible = self.actions.is_window_visible()
        add('Open Jaeger Window', 'window.show')
        if visible:
            add('Hide Jaeger Window', 'window.hide')
        add('Quick Ask…', lambda: self.pill())
        t = st['tasks']
        if t['state'] == 'unsupported':
            add('Tasks: not available (Gateway has no /v1/live/tasks)', None)
        else:
            add(f"Tasks running ({len(t['running'])})" if t['running'] else 'Tasks: none running', None)
            for x in t['running']:
                add(f"⟳ {x.get('title', 'task')} — {x.get('step', '')} ({int(x.get('elapsed_s') or 0)} s)", 'window.show')
            for x in t['recent']:
                add(f"{'✕' if x.get('status') == 'failed' else '✓'} {x.get('title', 'task')}", 'window.show')
        sysmon = st.get('sysmon') or {}
        cur = sysmon.get('current') or {}
        act = sysmon.get('agent_activity') or {}
        if cur:
            sep()
            pressure = str(cur.get('pressure_level') or 'nominal').title()
            vrm_fps = int(cur.get('vrm_recommended_fps') or 30)
            load = cur.get('load_avg') or [0, 0, 0]
            add(f"System Monitor · Pressure: {pressure} (VRM {vrm_fps} fps)", None)
            add(f"CPU: {float(cur.get('cpu_pct') or 0):.0f}% · Load {load[0]:.1f} / {load[1]:.1f} · {cur.get('cpu_cores', '?')} cores", None)
            add(f"GPU: {float(cur.get('gpu_utilization_pct') or 0):.0f}% (R {float(cur.get('gpu_renderer_pct') or 0):.0f}% · T {float(cur.get('gpu_tiler_pct') or 0):.0f}%) · Metal {float(cur.get('gpu_in_use_gb') or 0):.1f} GB", None)
            add(f"RAM: {float(cur.get('ram_used_gb') or 0):.1f} / {float(cur.get('ram_total_gb') or 32):.0f} GB ({float(cur.get('ram_used_pct') or 0):.0f}%) · Swap: {float(cur.get('swap_used_gb') or 0):.1f} GB", None)
            add(f"Thermal: {str(cur.get('thermal_state') or 'nominal').title()} · Agent: {act.get('status_label') or 'Idle'}", None)
            add('Free Memory Now (Unload Local Model & Pause Idle)', 'system.relieve', enabled=st['gateway_up'])
        sep()
        add(st['webui'], None); add(st['gateway'], None); add(st['shell'], None)
        add('Resume Jaeger Shell' if st['paused'] else 'Pause Jaeger Shell', 'shell.pause')
        add('Start Jaeger stack…', ('stack.start', 'Start the Jaeger stack?'))
        add('Restart Jaeger stack…', ('stack.restart', 'Restart the Jaeger stack?'))
        add('Stop Jaeger stack…', ('stack.stop', 'Stop the Jaeger stack?'))
        add('Launch at Login', 'login.toggle', checked=st['login'])
        sep()
        d = st['droid_raw']
        for line in st['droid']:
            add(line, None)
        up, estop = st['gateway_up'], bool(d.get('estop_latched'))
        awake = bool(d.get('awake'))
        if awake:
            add('Turn Off Droid Mode (Sleep & Park)', 'droid.sleep', enabled=up)
        else:
            add('Turn On Droid Mode (Wake)', 'droid.wake', enabled=up and not estop)
        add('Park Camera Now (Privacy)', 'droid.park', enabled=up)
        add('Center Camera', 'droid.center', enabled=up and awake and not estop)
        add('Open Droid View', 'open.droid')
        perm = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_('Permissions', None, '')
        sub = AppKit.NSMenu.alloc().init(); sub.setAutoenablesItems_(False)
        for k, v in st['permissions'].items():
            sub.addItem_(self._item(f'{k.title()}: {v}', ('settings.open', k)))
        perm.setSubmenu_(sub); menu.addItem_(perm)
        add('Refresh Droid Peripherals', 'droid.refresh', enabled=up)
        sep()
        add('Mac', None)
        add('Lock Mac', 'mac.lock'); add('Turn Display Off', 'mac.display_off')
        add('Mac Status…', lambda: self._mac_status())
        sep()
        add('Reload', lambda: self.actions.window and self.actions.window.evaluate_js('location.reload()'))
        add('Open in Browser', 'open.browser')
        add('Quit Jaeger (NexusUI)', lambda: self.quit_app())

    @objc.python_method
    def _item(self, title, what, enabled=True, checked=False):
        it = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, 'picked:' if what else None, '')
        it.setTarget_(self); it.setEnabled_(bool(what) and enabled)
        if checked: it.setState_(AppKit.NSControlStateValueOn)
        it.setTag_(len(self.handlers)); self.handlers[len(self.handlers)] = what
        return it

    @objc.python_method
    def _add(self, title, what, enabled=True, checked=False):
        self.menu.addItem_(self._item(title, what, enabled, checked))

    def picked_(self, sender):
        what = self.handlers.get(sender.tag())
        if isinstance(what, tuple) and what[0].startswith('stack.'):
            if alert(what[1], 'The Gateway and Main screen go with it.', (what[0].split('.')[1].title(), 'Cancel')) != 0:
                return
            what = what[0]
        self.run(what)

    @objc.python_method
    def run(self, what):
        def go():
            try:
                if callable(what): what()
                elif isinstance(what, tuple): self.actions.run(*what)
                else: self.actions.run(what)
            except Exception as e:  # noqa: BLE001 — a menu click must never kill the app
                AppHelper.callAfter(alert, 'Jaeger', str(e))
            AppHelper.callAfter(self.refresh)
        threading.Thread(target=go, daemon=True).start()

    @objc.python_method
    def _mac_status(self):
        s = shell.mac_status()
        AppHelper.callAfter(alert, 'Mac Status', f"Uptime: {s['uptime']}\nDisk free: {s['disk_free']}\nBattery: {s['battery']}")


class Hotkey:
    """Global hotkey (Swift: Hotkey.swift). ponytail: NSEvent monitors, so other apps' keys need Accessibility
    permission; a Carbon RegisterEventHotKey shim would need none."""

    def __init__(self, on_press):
        self.on_press, self.monitors, self.spec = on_press, [], None

    def set(self, spec: str | None):
        for m in self.monitors:
            AppKit.NSEvent.removeMonitor_(m)
        self.monitors, self.spec = [], spec
        if not spec:
            return
        code, mask = parse_hotkey(spec)
        hit = lambda e: e.keyCode() == code and (e.modifierFlags() & DEVICE_MODS) == mask
        def glob(e):
            if hit(e): self.on_press()
        def local(e):
            if hit(e): self.on_press(); return None
            return e
        self.monitors = [AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(AppKit.NSEventMaskKeyDown, glob),
                         AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(AppKit.NSEventMaskKeyDown, local)]


def install(actions: shell.Actions, quit_app, pill):
    """Menu-bar item + Dock reopen delegate + hotkey; call on the main thread. Returns (menu, hot, delegate)."""
    prev_delegate = AppKit.NSApp.delegate()
    delegate = JaegerAppDelegate.alloc().initWithActions_quit_prev_(actions, quit_app, prev_delegate)
    AppKit.NSApp.setDelegate_(delegate)
    menu = Menu.alloc().initWithActions_quit_pill_(actions, quit_app, pill)
    hot = Hotkey(lambda: menu.run('window.toggle'))
    s = shell.load()
    hot.set(None if s['paused'] else s['hotkey'])
    actions.on_pause = lambda paused: AppHelper.callAfter(hot.set, None if paused else shell.load()['hotkey'])
    actions.mon.on_change = lambda: AppHelper.callAfter(menu.refresh)
    return menu, hot, delegate


if __name__ == '__main__':
    assert parse_hotkey('ctrl-opt-space') == (49, MODS['ctrl'] | MODS['opt'])
    assert parse_hotkey('opt-space') == (49, MODS['opt'])
    assert parse_hotkey('ctrl-opt-j') == (38, MODS['ctrl'] | MODS['opt'])
    print('native self-check ok')
