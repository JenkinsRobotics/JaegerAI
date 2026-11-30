"""The NexusUI app's native macOS parts (PyObjC, already there with pywebview):
- Dynamic Retina vector Pill-Bot menu bar icon (`draw_pillbot_status_icon`)
- Modern frosted-glass Control Center `NSPopover` on left-click + compact quick `NSMenu` on right-click
- Proper Dock reopen delegate, global hotkey, and Edit copy/paste shortcuts for WKWebView.
"""
from __future__ import annotations

from pathlib import Path
import threading

import AppKit
import Foundation
import WebKit
import objc
from PyObjCTools import AppHelper

from . import menubar_popover, shell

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


def apply_dock_policy(show_dock: bool) -> None:
    """Switch live between Menu-Bar-only (Accessory) and Dock+Menu-Bar (Regular) mode."""
    def _apply() -> None:
        try:
            target = (
                AppKit.NSApplicationActivationPolicyRegular
                if show_dock
                else AppKit.NSApplicationActivationPolicyAccessory
            )
            if AppKit.NSApp.activationPolicy() != target:
                AppKit.NSApp.setActivationPolicy_(target)
            if show_dock:
                apply_app_identity()
        except Exception:  # noqa: BLE001
            pass

    AppHelper.callAfter(_apply)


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


class _PopoverBridge(AppKit.NSObject):
    """WKScriptMessageHandler bridging popover button clicks & dynamic auto-resize into native Menu."""

    def initWithOwner_(self, owner):
        self = objc.super(_PopoverBridge, self).init()
        self._owner = owner
        return self

    def userContentController_didReceiveScriptMessage_(self, _controller, message):
        try:
            body = dict(message.body())
        except Exception:  # noqa: BLE001
            return
        mtype = str(body.get('type') or '')
        if mtype == 'resize':
            try:
                h = max(240.0, min(float(body.get('height') or 380.0), 640.0))
                self._owner._resize_popover(h)
            except Exception:  # noqa: BLE001
                pass
        elif mtype == 'action':
            action = str(body.get('action') or '').strip()
            arg = body.get('arg')
            self._owner._handle_popover_action(action, arg)


class Menu(AppKit.NSObject):
    """Dynamic Pill-Bot status item + frosted-glass Control Center popover (left-click) + compact menu (right-click)."""

    def initWithActions_quit_pill_(self, actions, quit_app, pill):
        self = objc.super(Menu, self).init()
        self.actions, self.quit_app, self.pill = actions, quit_app, pill
        self.item = AppKit.NSStatusBar.systemStatusBar().statusItemWithLength_(AppKit.NSVariableStatusItemLength)
        self.handlers = {}
        self._icon_cache = {}
        self._webview_loaded = False
        self._outside_monitor = None

        # Configure status bar button for left-click Control Center popover + right-click quick menu
        btn = self.item.button()
        btn.setTarget_(self)
        btn.setAction_('statusButtonClicked:')
        btn.sendActionOn_(AppKit.NSEventMaskLeftMouseUp | AppKit.NSEventMaskRightMouseUp)

        # Build compact right-click menu
        self.menu = AppKit.NSMenu.alloc().init()
        self.menu.setDelegate_(self)
        self.menu.setAutoenablesItems_(False)

        # Build native frosted-glass NSPopover backed by transparent WKWebView
        self._build_popover()
        self.refresh()
        return self

    @objc.python_method
    def _build_popover(self):
        width, height = 336.0, 380.0
        popover = AppKit.NSPopover.alloc().init()
        popover.setBehavior_(AppKit.NSPopoverBehaviorTransient)
        popover.setAnimates_(True)
        popover.setContentSize_(Foundation.NSMakeSize(width, height))
        popover.setDelegate_(self)

        vc = AppKit.NSViewController.alloc().init()
        effect = AppKit.NSVisualEffectView.alloc().initWithFrame_(Foundation.NSMakeRect(0, 0, width, height))
        effect.setMaterial_(AppKit.NSVisualEffectMaterialPopover)
        effect.setBlendingMode_(AppKit.NSVisualEffectBlendingModeBehindWindow)
        effect.setState_(AppKit.NSVisualEffectStateActive)
        effect.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)

        cfg = WebKit.WKWebViewConfiguration.alloc().init()
        ucc = WebKit.WKUserContentController.alloc().init()
        self._bridge = _PopoverBridge.alloc().initWithOwner_(self)
        ucc.addScriptMessageHandler_name_(self._bridge, 'jaeger')
        cfg.setUserContentController_(ucc)

        wv = WebKit.WKWebView.alloc().initWithFrame_configuration_(
            Foundation.NSMakeRect(0, 0, width, height), cfg
        )
        wv.setAutoresizingMask_(AppKit.NSViewWidthSizable | AppKit.NSViewHeightSizable)
        try:
            wv.setValue_forKey_(False, 'drawsBackground')
        except Exception:  # noqa: BLE001
            pass
        wv.setNavigationDelegate_(self)
        wv.loadHTMLString_baseURL_(menubar_popover.POPOVER_HTML, None)

        effect.addSubview_(wv)
        vc.setView_(effect)
        popover.setContentViewController_(vc)

        self.popover = popover
        self._popover_vc = vc
        self._popover_wv = wv

    def webView_didFinishNavigation_(self, _wv, _nav):
        self._webview_loaded = True
        self._push_popover_state()

    def popoverDidClose_(self, _note):
        if self._outside_monitor is not None:
            try:
                AppKit.NSEvent.removeMonitor_(self._outside_monitor)
            except Exception:  # noqa: BLE001
                pass
            self._outside_monitor = None

    @objc.python_method
    def _resize_popover(self, height: float):
        if self.popover is not None:
            self.popover.setContentSize_(Foundation.NSMakeSize(336.0, height))

    @objc.python_method
    def _push_popover_state(self):
        if not self._webview_loaded or self._popover_wv is None:
            return
        try:
            payload = menubar_popover.build_popover_payload(self.actions)
            js = f'window.__update && window.__update({menubar_popover.serialize_popover_payload(payload)});'
            self._popover_wv.evaluateJavaScript_completionHandler_(js, None)
        except Exception:  # noqa: BLE001
            pass

    def statusButtonClicked_(self, sender):
        ev = AppKit.NSApp.currentEvent()
        is_right = ev is not None and (
            ev.type() == AppKit.NSEventTypeRightMouseUp
            or bool(ev.modifierFlags() & AppKit.NSEventModifierFlagControl)
        )
        if is_right:
            if self.popover.isShown():
                self.popover.performClose_(sender)
            self.item.popUpStatusItemMenu_(self.menu)
            return

        if self.popover.isShown():
            self.popover.performClose_(sender)
            return

        self._push_popover_state()
        btn = self.item.button()
        self.popover.showRelativeToRect_ofView_preferredEdge_(btn.bounds(), btn, AppKit.NSRectEdgeMinY)
        try:
            # Close popover cleanly if the user clicks outside in another app (Accessory-mode safety)
            def _dismiss(_e):
                if self.popover.isShown():
                    self.popover.performClose_(None)
            if self._outside_monitor is None:
                self._outside_monitor = AppKit.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
                    AppKit.NSEventMaskLeftMouseDown | AppKit.NSEventMaskRightMouseDown,
                    _dismiss,
                )
        except Exception:  # noqa: BLE001
            pass

    @objc.python_method
    def _handle_popover_action(self, action: str, arg=None):
        close_after = action in (
            'window.toggle', 'window.show', 'window.hide', 'quick_ask',
            'open.browser', 'open.droid', 'mac.lock', 'mac.display_off',
            'quit', 'settings.open', 'stack.start_confirm', 'stack.restart_confirm', 'stack.stop_confirm',
        )
        if close_after and self.popover.isShown():
            self.popover.performClose_(None)

        if action == 'quick_ask':
            self.run(lambda: self.pill())
        elif action == 'quit':
            self.run(lambda: self.quit_app())
        elif action == 'reload':
            self.run(lambda: self.actions.window and self.actions.window.evaluate_js('location.reload()'))
        elif action == 'mac_status':
            self.run(lambda: self._mac_status())
        elif action == 'settings.open' and arg:
            self.run(('settings.open', str(arg)))
        elif action in ('stack.start_confirm', 'stack.restart_confirm', 'stack.stop_confirm'):
            verb = action.split('.')[1].split('_')[0]
            if alert(f'{verb.title()} the Jaeger stack?', 'The Gateway and Main screen go with it.', (verb.title(), 'Cancel')) == 0:
                self.run(f'stack.{verb}')
        elif action:
            self.run(action)

    # ── Dynamic Retina Pill-Bot Menu Bar Icon + Minimal Telemetry Readout ──
    @objc.python_method
    def _pillbot_icon(self, state: str):
        cached = self._icon_cache.get(state)
        if cached is not None:
            return cached
        try:
            img = menubar_popover.draw_pillbot_status_icon(state)
            self._icon_cache[state] = img
            return img
        except Exception:  # noqa: BLE001
            return None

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
        ram = float(cur.get('ram_used_pct') or 0)
        swap = float(cur.get('swap_used_gb') or 0)

        if not st['gateway_up']:
            icon_state = 'offline'
        elif st['paused']:
            icon_state = 'paused'
        elif pressure in ('high', 'critical'):
            icon_state = 'alert'
        elif thinking:
            icon_state = 'thinking'
        else:
            icon_state = 'ready'

        img = self._pillbot_icon(icon_state)
        btn = self.item.button()
        if img is not None:
            btn.setImage_(img)
            btn.setImagePosition_(AppKit.NSImageLeft)

        # Clean, minimal menu bar readout beside the Pill-Bot icon (no clutter!)
        if not st['gateway_up']:
            bar_title = ' Off'
        elif pressure == 'critical':
            bar_title = f' ⚠ {ram:.0f}%'
        elif pressure == 'high':
            bar_title = f' ⚠ {ram:.0f}%'
        elif thinking:
            bar_title = ' Thinking'
        elif st['paused']:
            bar_title = ''
        elif cur:
            bar_title = f' {cpu:.0f}%'
        else:
            bar_title = ''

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
                tip_parts.append(str(act.get('status_label') or f'{running} active'))
            if cur:
                tip_parts.append(
                    f"CPU {cpu:.0f}% · RAM {float(cur.get('ram_used_gb') or 0):.1f}/{float(cur.get('ram_total_gb') or 32):.0f}G"
                    f" · Swap {swap:.1f}G"
                )
        btn.setToolTip_(' — '.join(tip_parts))

        if self.popover is not None and self.popover.isShown():
            self._push_popover_state()

    # ── Compact Right-Click Quick Menu ──
    def menuNeedsUpdate_(self, menu):
        st = self.actions.status()
        menu.removeAllItems(); self.handlers = {}
        add, sep = self._add, lambda: menu.addItem_(AppKit.NSMenuItem.separatorItem())
        visible = self.actions.is_window_visible()
        add('Hide Jaeger Window' if visible else 'Open Jaeger Window', 'window.toggle')
        add('Quick Ask…', lambda: self.pill())
        sep()
        add('Resume Shell' if st['paused'] else 'Pause Shell', 'shell.pause')
        add('Restart Jaeger Stack…', ('stack.restart', 'Restart the Jaeger stack?'))
        add('Open in Browser', 'open.browser')
        sep()
        add('Quit Jaeger AI', lambda: self.quit_app())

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
    """Global hotkey (Swift: Hotkey.swift)."""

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


def _install_edit_menu_and_shortcuts() -> object | None:
    """Install standard macOS Edit menu + local Cmd+C/V/X/A/Z monitor so copy/paste ALWAYS works in WKWebView,
    even when Jaeger AI runs in Menu-Bar-only (NSApplicationActivationPolicyAccessory) mode."""
    try:
        main_menu = AppKit.NSApp.mainMenu()
        if main_menu is None:
            main_menu = AppKit.NSMenu.alloc().init()
            AppKit.NSApp.setMainMenu_(main_menu)
        has_edit = any(
            (item.submenu() is not None and item.submenu().title() == 'Edit') or item.title() == 'Edit'
            for item in main_menu.itemArray()
        )
        if not has_edit:
            edit_item = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_('Edit', None, '')
            edit_menu = AppKit.NSMenu.alloc().initWithTitle_('Edit')
            for title, sel, key, shift in (
                ('Undo', 'undo:', 'z', False),
                ('Redo', 'redo:', 'z', True),
                ('Cut', 'cut:', 'x', False),
                ('Copy', 'copy:', 'c', False),
                ('Paste', 'paste:', 'v', False),
                ('Select All', 'selectAll:', 'a', False),
            ):
                mi = AppKit.NSMenuItem.alloc().initWithTitle_action_keyEquivalent_(title, sel, key)
                if shift:
                    mi.setKeyEquivalentModifierMask_(AppKit.NSEventModifierFlagCommand | AppKit.NSEventModifierFlagShift)
                edit_menu.addItem_(mi)
            edit_item.setSubmenu_(edit_menu)
            main_menu.addItem_(edit_item)
    except Exception:  # noqa: BLE001
        pass

    try:
        cmd_only = AppKit.NSEventModifierFlagCommand
        cmd_shift = AppKit.NSEventModifierFlagCommand | AppKit.NSEventModifierFlagShift
        relevant_mods = (
            AppKit.NSEventModifierFlagCommand
            | AppKit.NSEventModifierFlagShift
            | AppKit.NSEventModifierFlagOption
            | AppKit.NSEventModifierFlagControl
        )
        key_actions = {
            ('c', cmd_only): 'copy:',
            ('v', cmd_only): 'paste:',
            ('x', cmd_only): 'cut:',
            ('a', cmd_only): 'selectAll:',
            ('z', cmd_only): 'undo:',
            ('z', cmd_shift): 'redo:',
        }

        def _handle_edit_key(event):
            try:
                mods = int(event.modifierFlags()) & relevant_mods
                chars = (event.charactersIgnoringModifiers() or '').lower()
                action = key_actions.get((chars, mods))
                if action and AppKit.NSApp.sendAction_to_from_(action, None, None):
                    return None
            except Exception:  # noqa: BLE001
                pass
            return event

        return AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
            AppKit.NSEventMaskKeyDown,
            _handle_edit_key,
        )
    except Exception:  # noqa: BLE001
        return None


def install(actions: shell.Actions, quit_app, pill):
    """Menu-bar item + Control Center popover + Dock reopen delegate + Edit shortcuts + hotkey."""
    prev_delegate = AppKit.NSApp.delegate()
    delegate = JaegerAppDelegate.alloc().initWithActions_quit_prev_(actions, quit_app, prev_delegate)
    AppKit.NSApp.setDelegate_(delegate)
    edit_monitor = _install_edit_menu_and_shortcuts()
    menu = Menu.alloc().initWithActions_quit_pill_(actions, quit_app, pill)
    hot = Hotkey(lambda: menu.run('window.toggle'))
    s = shell.load()
    hot.set(None if s['paused'] else s['hotkey'])
    actions.on_pause = lambda paused: AppHelper.callAfter(hot.set, None if paused else shell.load()['hotkey'])
    actions.mon.on_change = lambda: AppHelper.callAfter(menu.refresh)
    menu._edit_monitor = edit_monitor
    return menu, hot, delegate


if __name__ == '__main__':
    assert parse_hotkey('ctrl-opt-space') == (49, MODS['ctrl'] | MODS['opt'])
    assert parse_hotkey('opt-space') == (49, MODS['opt'])
    assert parse_hotkey('ctrl-opt-j') == (38, MODS['ctrl'] | MODS['opt'])
    for st_name in ('ready', 'thinking', 'paused', 'offline', 'alert'):
        im = menubar_popover.draw_pillbot_status_icon(st_name)
        assert im is not None and im.isTemplate()
    print('native self-check ok')
