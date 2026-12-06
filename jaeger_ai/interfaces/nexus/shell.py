"""What the Swift Mac shell does natively, for the NexusUI app (INVENTORY.md maps each Swift element here).

Everything is a plain function or a small monitor thread; the screen calls them through serve.py's /shell routes and
the native menu-bar item (native.py) calls the same ones, so the window, a browser tab and the menu stay in step.
"""
from __future__ import annotations

import json
import os
import plistlib
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from .gateway import Gateway

WEBUI = (os.environ.get('JAEGER_SHELL_WEBUI_URL') or 'http://127.0.0.1:8798').rstrip('/')
STATE = Path(os.environ.get('JAEGER_STATE_DIR') or Path.home() / '.jaeger').expanduser()
SETTINGS = STATE / 'nexus-ui.json'   # pause, hotkey, history consent, headless (Swift keeps these in UserDefaults)
LOGIN_PLIST = Path.home() / 'Library/LaunchAgents/com.jenkinsrobotics.nexus-webui.plist'
APP_BUNDLE = Path.home() / 'Applications/Jaeger AI.app'
APP_EXECUTABLE = APP_BUNDLE / 'Contents/MacOS/Jaeger AI'
CLIP_MAX = 100_000   # ClipboardPreview.maxBytes
PANES = {   # ComputerSettingsTarget + DroidMenuController's permission items
    'microphone': 'Privacy_Microphone', 'camera': 'Privacy_Camera',
    'accessibility': 'Privacy_Accessibility', 'screen_recording': 'Privacy_ScreenCapture',
}


# ── settings (Shell Pause, hotkey, history consent) ────────────────────────────

def load() -> dict:
    s = {
        'paused': False,
        'hotkey': 'ctrl-opt-j',
        'history_app_names': False,
        'headless': False,
        'show_dock_icon': False,
        'tailnet_enabled': True,
        'voice_engine': 'chatterbox_turbo',
        'voice_id': 'default',
        'voice_instruct': 'Warm, calm, natural conversational companion tone',
    }
    try:
        s.update(json.loads(SETTINGS.read_text()))
    except (OSError, ValueError):
        pass
    return s


def save(**changes) -> dict:
    s = {**load(), **changes}
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2))
    return s


# ── deep links (JaegerShellCore/JaegerDeepLink.swift, same rules) ─────────────

_ID = re.compile(r'[A-Za-z0-9._:-]{1,256}')


def deep_link(url: str) -> dict | None:
    """jaeger://notifications -> inbox; jaeger://conversation/<id> -> that chat. Anything else is refused."""
    from urllib.parse import unquote, urlsplit
    try:
        p = urlsplit(url or '')
        port = p.port
    except ValueError:
        return None
    if p.scheme.lower() != 'jaeger' or p.username or p.password or port or p.query or p.fragment or '?' in url or '#' in url:
        return None
    host = (p.hostname or '').lower()
    if host == 'notifications':
        return {'target': 'notifications'} if p.path in ('', '/') else None
    if host == 'conversation':
        parts = p.path.split('/')
        sid = unquote(parts[1]) if len(parts) == 2 and not parts[0] else ''
        if sid not in ('.', '..') and _ID.fullmatch(sid):
            return {'target': 'conversation', 'session_id': sid}
    return None


# ── probes and monitors ───────────────────────────────────────────────────────

def webui_up(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + '/', timeout=2) as r:  # noqa: S310 (loopback)
            return r.status < 400
    except OSError:
        return False


class Monitors:
    """StatusItemController's 10 s health timer, LiveTaskMonitor's 1.5 s poll and its notifications."""

    def __init__(self, gw: Gateway, on_change=None):
        self.gw, self.on_change = gw, on_change or (lambda: None)
        self.health: dict = {}
        self.webui_url = WEBUI
        self.webui = False
        self.tasks: dict = {'state': 'unknown', 'running': [], 'recent': []}
        self.droid: dict = {}
        self.sysmon: dict = {}
        self._told: dict[str, float] = {}
        self._last_pressure_notify: float = 0.0
        self._last_pressure_level: str = 'nominal'
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def start(self):
        threading.Thread(target=self._health_loop, daemon=True).start()
        threading.Thread(target=self._task_loop, daemon=True).start()
        threading.Thread(target=self._sysmon_loop, daemon=True).start()
        return self

    def _health_loop(self):
        while not self._stop.is_set():
            st, h = self.gw.call('GET', '/health', timeout=3)
            self.health = h if st == 200 else {}
            self.webui = webui_up(self.webui_url)
            if self.health:
                st, d = self.gw.call('GET', '/v1/droid/status', timeout=2.5)
                self.droid = d if st == 200 else {'error': d.get('error') or f'HTTP {st}'}
            else:
                self.droid = {}
            self.on_change()
            self._stop.wait(10)

    def _task_loop(self):
        while not self._stop.is_set():
            st, j = self.gw.call('GET', '/v1/live/tasks', timeout=3)
            if st in (404, 405, 410, 501):   # Swift stops polling for good on an unsupported route
                self.tasks = {'state': 'unsupported', 'running': [], 'recent': []}
                self.on_change()
                return
            if st == 200:
                self.tasks = {'state': 'ok', 'running': j.get('running') or [], 'recent': (j.get('recent') or [])[:3]}
                self._notify(self.tasks)
                self.on_change()
            self._stop.wait(1.5)

    def _sysmon_loop(self):
        while not self._stop.is_set():
            st, j = self.gw.call('GET', '/v1/system/monitor', timeout=3)
            if st == 200 and isinstance(j, dict) and j.get('current'):
                self.sysmon = j
                self._notify_pressure(j)
                self.on_change()
                self._stop.wait(3.0)
            else:
                if st in (404, 405, 501):
                    self._stop.wait(15.0)
                else:
                    self._stop.wait(5.0)

    def _notify_pressure(self, data: dict):
        cur = data.get('current') or {}
        level = str(cur.get('pressure_level') or 'nominal')
        now = time.time()
        escalated = level == 'critical' and self._last_pressure_level != 'critical'
        if level in ('high', 'critical') and (escalated or (now - self._last_pressure_notify >= 90.0)):
            self._last_pressure_notify = now
            ram = float(cur.get('ram_used_pct') or 0)
            swap = float(cur.get('swap_used_gb') or 0)
            gpu = float(cur.get('gpu_utilization_pct') or 0)
            title = 'Critical Mac Pressure — Auto-Protected' if level == 'critical' else 'High Mac Pressure — Throttled'
            body = f'RAM {ram:.0f}% · Swap {swap:.1f} GB · GPU {gpu:.0f}%. Jaeger throttled VRM & background work to protect macOS.'
            notify(title, body, sound=(level == 'critical'))
        self._last_pressure_level = level

    def _notify(self, t: dict):
        now = time.time()
        for task in t['running']:
            rid = task.get('request_id', '')
            if task.get('background') or task.get('goal_id') or (task.get('elapsed_s') or 0) < 6 or now - self._told.get(rid, 0) < 3:
                continue
            self._told[rid] = now
            notify(f"Thinking: {task.get('title', 'Jaeger task')}", task.get('step', ''))
        for task in t['recent']:
            rid = task.get('request_id', '')
            if rid in self._told and self._told[rid] > 0:
                ok = task.get('status') != 'failed'
                notify(f"{'Done' if ok else 'Failed'}: {task.get('title', 'Jaeger task')}", task.get('result', '')[:200], sound=True)
                self._told[rid] = -1

    def gateway_text(self) -> str:
        h = self.health
        if not h:
            return 'Gateway: offline (127.0.0.1:33418)'
        return f"Gateway: {h.get('status', 'ok')} · up {int(h.get('uptime_s') or 0)} s (127.0.0.1:33418)"

    def droid_lines(self) -> list[str]:
        d = self.droid
        if not self.health:
            return ['Droid: Gateway offline']
        if 'error' in d:
            return [f"Droid: unavailable ({d['error']})"]
        awake = bool(d.get('awake'))
        cam = {'streaming': 'Streaming', 'parked': 'Camera Parked', 'ready': 'Camera Ready'}.get(str(d.get('camera')), str(d.get('camera') or 'camera unknown'))
        line = f"Droid: {'Awake' if awake else 'Asleep'} ({cam})" + (' · E-Stop ON' if d.get('estop_latched') else '')
        pose, cams = d.get('pose') or {}, ((d.get('devices') or {}).get('cameras') or [])
        gimbal = next((c['name'] for c in cams if c.get('gimbal_capable')), None)
        sense = f"{gimbal} · pan {pose.get('pan_deg', 0):g}° · tilt {pose.get('tilt_deg', 0):g}°" if gimbal else ''
        return [line] + ([sense] if sense else [])


# ── actions (menu items) ──────────────────────────────────────────────────────

def notify(title: str, body: str = '', sound: bool = False):
    """A macOS notification. ponytail: osascript, so clicks open Script Editor's notice, not a chat; a bundle-signed
    UNUserNotificationCenter sender would route clicks like the Swift app does."""
    esc = lambda s: s.replace('\\', '\\\\').replace('"', '\\"')
    script = f'display notification "{esc(body)}" with title "Jaeger" subtitle "{esc(title)}"' + (' sound name "Glass"' if sound else '')
    subprocess.run(['osascript', '-e', script], check=False, capture_output=True)


def open_pane(which: str):
    pane = PANES[which]
    subprocess.run(['open', f'x-apple.systempreferences:com.apple.preference.security?{pane}'], check=False)


def _venv_python() -> str:
    venv = Path(os.environ.get('JAEGER_VENV') or Path.home() / '.jaeger/venv').expanduser()
    cand = venv / 'bin/python'
    return str(cand) if cand.is_file() else sys.executable


def stack(verb: str) -> dict:
    """Start / Restart / Stop the Jaeger stack: the same `jaeger stack <up|restart|down> --json` the Swift app runs."""
    r = subprocess.run([_venv_python(), '-B', '-m', 'jaeger_ai', 'stack', verb, '--json'],
                       capture_output=True, text=True, timeout=90)
    try:
        return json.loads(r.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return {'ok': r.returncode == 0, 'output': (r.stdout + r.stderr)[-400:]}


def login_item(on: bool | None = None) -> bool:
    """Launch at Login: a macOS LaunchAgent that starts the Jaeger AI Mac app (or headless WebUI if enabled)."""
    if on is None:
        return LOGIN_PLIST.exists()
    uid = os.getuid()
    if on:
        s = load()
        port = str(int(os.environ.get('JAEGER_NEXUS_PORT') or 8798))
        if not s.get('headless') and APP_BUNDLE.is_dir():
            args = ['/usr/bin/open', '-a', str(APP_BUNDLE)]
        elif not s.get('headless') and APP_EXECUTABLE.is_file():
            args = [str(APP_EXECUTABLE), '--port', port]
        else:
            args = [_venv_python(), '-B', '-u', '-m', 'jaeger_ai.interfaces.nexus', '--port', port]
            if s.get('headless'):
                args.append('--browser')
        log_dir = Path.home() / '.cache/jaeger/nexus-ui'
        log_dir.mkdir(parents=True, exist_ok=True)
        LOGIN_PLIST.parent.mkdir(parents=True, exist_ok=True)
        plist_data = {
            'Label': LOGIN_PLIST.stem,
            'AssociatedBundleIdentifiers': ['com.jenkinsrobotics.JaegerAI'],
            'RunAtLoad': True,
            'ProgramArguments': args,
            'WorkingDirectory': str(Path(__file__).resolve().parents[3]),
            'StandardOutPath': str(log_dir / 'nexus.log'),
            'StandardErrorPath': str(log_dir / 'nexus-error.log'),
            'EnvironmentVariables': {
                'PYTHONDONTWRITEBYTECODE': '1',
                **{k: v for k, v in os.environ.items() if k.startswith('JAEGER_')},
            },
        }
        if s.get('headless'):
            plist_data['KeepAlive'] = {'SuccessfulExit': False}
        else:
            plist_data['ProcessType'] = 'Interactive'
            plist_data['LimitLoadToSessionType'] = 'Aqua'
        LOGIN_PLIST.write_bytes(plistlib.dumps(plist_data))
    else:
        subprocess.run(['launchctl', 'bootout', f'gui/{uid}', str(LOGIN_PLIST)], check=False, capture_output=True)
        LOGIN_PLIST.unlink(missing_ok=True)
    return LOGIN_PLIST.exists()


def lock_mac():
    """MacControlMenuController: SACLockScreenImmediate, falling back to sleeping the display."""
    try:
        import ctypes
        lib = ctypes.CDLL('/System/Library/PrivateFrameworks/login.framework/Versions/Current/login')
        if lib.SACLockScreenImmediate() == 0:
            return
    except (OSError, AttributeError):
        pass
    display_off()


def display_off():
    subprocess.run(['pmset', 'displaysleepnow'], check=False)


def mac_status() -> dict:
    """Mac Status…: uptime, disk free and battery."""
    boot = subprocess.run(['sysctl', '-n', 'kern.boottime'], capture_output=True, text=True).stdout
    m = re.search(r'sec = (\d+)', boot)
    up = int(time.time() - int(m.group(1))) if m else 0
    du = shutil.disk_usage('/')
    batt = subprocess.run(['pmset', '-g', 'batt'], capture_output=True, text=True).stdout
    b = re.search(r'(\d+)%;\s*([^;]+)', batt)
    return {'uptime': f'{up // 86400}d {up % 86400 // 3600}h {up % 3600 // 60}m',
            'disk_free': f'{du.free / 1e9:.0f} GB of {du.total / 1e9:.0f} GB',
            'battery': f'{b.group(1)}% ({b.group(2).strip()})' if b else 'no battery'}


def clipboard_read() -> dict:
    """ClipboardPreview.project: text only after an explicit read, refused above 100 kB."""
    r = subprocess.run(['pbpaste'], capture_output=True)
    if r.returncode or not r.stdout:
        return {'state': 'no_text_or_access_unavailable', 'max_bytes': CLIP_MAX}
    if len(r.stdout) > CLIP_MAX:
        return {'state': 'over_limit', 'max_bytes': CLIP_MAX}
    return {'state': 'text_available', 'text': r.stdout.decode('utf-8', 'replace'), 'max_bytes': CLIP_MAX, 'content_type': 'text/plain'}


def clipboard_write(text: str):
    subprocess.run(['pbcopy'], input=text.encode(), check=True)


def permissions() -> dict:
    """Microphone / camera (the Droid menu's Permissions submenu), plus Accessibility and Screen Recording
    (computer.status) from jaeger_macos.probe_tcc_status. Reads only; never prompts."""
    names = {0: 'Not asked', 1: 'Restricted', 2: 'Denied', 3: 'Allowed'}
    out = {'microphone': 'unknown', 'camera': 'unknown'}
    try:   # AVFoundation loaded straight from the system: no pyobjc-framework-AVFoundation needed
        import objc
        objc.loadBundle('AVFoundation', {}, bundle_path='/System/Library/Frameworks/AVFoundation.framework')
        dev = objc.lookUpClass('AVCaptureDevice')
        out = {'microphone': names.get(dev.authorizationStatusForMediaType_('soun'), '?'),   # AVMediaTypeAudio
               'camera': names.get(dev.authorizationStatusForMediaType_('vide'), '?')}       # AVMediaTypeVideo
    except Exception:  # noqa: BLE001 — not macOS or no PyObjC: say unknown
        pass
    try:
        from jaeger_macos.tcc import probe_tcc_status
        for k, v in probe_tcc_status().items():
            out[k] = 'unknown' if v is None else ('Allowed' if v else 'Not allowed')
    except ImportError:
        pass
    return out


class Actions:
    """Every menu item of the Swift shell, by name. The window (pywebview) is passed in when there is one."""

    def __init__(self, gw: Gateway, mon: Monitors, bridge=None, supervisor=None):
        self.gw, self.mon, self.bridge, self.supervisor, self.window, self.shown = gw, mon, bridge, supervisor, None, True
        self.on_pause = lambda paused: None

    def _nswindow(self):
        if not self.window:
            return None
        native_win = getattr(self.window, 'native', None)
        if native_win is not None:
            return native_win
        try:
            import webview.platforms.cocoa as cocoa
            bv = cocoa.BrowserView.instances.get(getattr(self.window, 'uid', None))
            return getattr(bv, 'window', None) if bv is not None else None
        except Exception:  # noqa: BLE001
            return None

    def is_window_visible(self) -> bool:
        if not self.window:
            return False
        nswin = self._nswindow()
        if nswin is not None:
            try:
                return bool(nswin.isVisible()) and not bool(nswin.isMiniaturized())
            except Exception:  # noqa: BLE001
                pass
        return bool(self.shown)

    def _show(self, on: bool):
        if not self.window:
            return
        self.shown = bool(on)
        try:
            import AppKit
            from PyObjCTools import AppHelper

            def _apply():
                nswin = self._nswindow()
                if on:
                    try:
                        AppKit.NSApp.unhide_(None)
                    except Exception:  # noqa: BLE001
                        pass
                    if nswin is not None:
                        if nswin.isMiniaturized():
                            nswin.deminiaturize_(None)
                        nswin.makeKeyAndOrderFront_(None)
                    else:
                        self.window.show()
                    AppKit.NSApp.activateIgnoringOtherApps_(True)
                else:
                    if nswin is not None:
                        nswin.orderOut_(None)
                    else:
                        self.window.hide()

            AppHelper.callAfter(_apply)
            return
        except Exception:  # noqa: BLE001
            pass
        if on:
            self.window.show()
        else:
            self.window.hide()

    def _toggle_window(self):
        if not self.window:
            return False
        try:
            import AppKit
            from PyObjCTools import AppHelper

            def _toggle():
                nswin = self._nswindow()
                visible = bool(nswin.isVisible()) and not bool(nswin.isMiniaturized()) if nswin is not None else bool(self.shown)
                front = bool(AppKit.NSApp.isActive()) and not bool(AppKit.NSApp.isHidden())
                if visible and front:
                    self.shown = False
                    if nswin is not None:
                        nswin.orderOut_(None)
                    else:
                        self.window.hide()
                else:
                    self.shown = True
                    try:
                        AppKit.NSApp.unhide_(None)
                    except Exception:  # noqa: BLE001
                        pass
                    if nswin is not None:
                        if nswin.isMiniaturized():
                            nswin.deminiaturize_(None)
                        nswin.makeKeyAndOrderFront_(None)
                    else:
                        self.window.show()
                    AppKit.NSApp.activateIgnoringOtherApps_(True)

            AppHelper.callAfter(_toggle)
            return True
        except Exception:  # noqa: BLE001
            pass
        next_state = not bool(self.shown)
        self._show(next_state)
        return next_state

    def _toggle_headless(self, on: bool | None = None):
        next_val = (not bool(load().get('headless'))) if on is None else bool(on)
        save(headless=next_val)
        if login_item():
            login_item(True)
        return {'headless': next_val}

    def _toggle_dock(self, on: bool | None = None):
        next_val = (not bool(load().get('show_dock_icon', False))) if on is None else bool(on)
        save(show_dock_icon=next_val)
        try:
            from . import native
            native.apply_dock_policy(next_val)
        except Exception:  # noqa: BLE001
            pass
        return {'show_dock_icon': next_val}

    def _toggle_tailnet(self, on: bool | None = None):
        next_val = (not bool(load().get('tailnet_enabled', True))) if on is None else bool(on)
        save(tailnet_enabled=next_val)
        if self.supervisor is not None:
            if next_val:
                self.supervisor.start_tailnet()
            else:
                self.supervisor.stop_tailnet()
        return {'tailnet_enabled': next_val}

    def _stack_action(self, op: str):
        if self.supervisor is not None:
            if op == 'up':
                ok = self.supervisor.ensure_gateway()
                return {'ok': ok, 'output': 'Started supervised Gateway'}
            if op == 'restart':
                ok = self.supervisor.restart_gateway()
                return {'ok': ok, 'output': 'Restarted supervised Gateway'}
            if op == 'down':
                self.supervisor.stop_all(stop_adopted_gateway=True)
                return {'ok': True, 'output': 'Stopped supervised stack'}
        return stack(op)

    def _droid(self, method, path, body=None):
        st, j = self.gw.call(method, path, body, timeout=10)
        if st not in (200, 202):
            raise RuntimeError(j.get('error') or f'Gateway said HTTP {st}')
        return j

    def _system_relieve(self):
        st, j = self.gw.call('POST', '/v1/system/monitor/relieve', {}, timeout=15)
        if st not in (200, 202):
            raise RuntimeError(j.get('error') or f'Gateway said HTTP {st}')
        if isinstance(j, dict) and isinstance(j.get('monitor'), dict):
            self.mon.sysmon = j['monitor']
        return j

    def run(self, name: str, arg=None):
        a = {
            'window.toggle': self._toggle_window,
            'window.show': lambda: self._show(True),
            'window.hide': lambda: self._show(False),
            'window.pin': lambda: self.window and setattr(self.window, 'on_top', bool(arg)),
            'shell.pause': lambda: self._pause(not load()['paused']),
            'stack.start': lambda: self._stack_action('up'),
            'stack.restart': lambda: self._stack_action('restart'),
            'stack.stop': lambda: self._stack_action('down'),
            'login.toggle': lambda: login_item(not login_item()),
            'headless.toggle': lambda: self._toggle_headless(None if arg is None else bool(arg)),
            'dock.toggle': lambda: self._toggle_dock(None if arg is None else bool(arg)),
            'tailnet.toggle': lambda: self._toggle_tailnet(None if arg is None else bool(arg)),
            'open.browser': lambda: webbrowser.open(self.mon.webui_url + '/'),
            'open.droid': lambda: webbrowser.open(WEBUI + '/droid'),
            'droid.wake': lambda: self._droid('POST', '/v1/droid/wake', {'reason': 'nexusui_menubar'}),
            'droid.sleep': lambda: self._droid('POST', '/v1/droid/sleep', {'reason': 'nexusui_menubar'}),
            'droid.park': lambda: self._droid('POST', '/v1/droid/sleep', {'reason': 'nexusui_menubar_park'}),
            'droid.center': lambda: self._droid('POST', '/v1/embodiment/droid/act', {'action': 'center'}),
            'droid.refresh': lambda: self._droid('GET', '/v1/droid/devices?refresh=1'),
            'system.relieve': self._system_relieve,
            'mac.lock': lock_mac, 'mac.display_off': display_off, 'mac.status': mac_status,
            'settings.open': lambda: open_pane(str(arg)),
            'notify.test': lambda: notify('Test notification', 'Notifications from the NexusUI app work.'),
            'clipboard.read': clipboard_read, 'clipboard.write': lambda: clipboard_write(str(arg or '')),
            'history.consent': lambda: save(history_app_names=bool(arg)),
            'hotkey.set': lambda: save(hotkey=str(arg)),
        }.get(name)
        if a is None:
            raise ValueError(f'no such action: {name}')
        out = a()
        self.mon.on_change()
        return out if isinstance(out, (dict, list, str, bool)) else True

    def _pause(self, paused: bool):
        save(paused=paused)
        self.on_pause(paused)
        return {'paused': paused}

    def status(self) -> dict:
        """Everything the status-item menu shows, for the screen's Shell tab."""
        s = load()
        return {'gateway': self.mon.gateway_text(), 'gateway_up': bool(self.mon.health),
                'webui': f"Main screen: {'running' if self.mon.webui else 'not running'} ({self.mon.webui_url.split('//')[1]})",
                'shell': 'Shell: paused (hotkey off)' if s['paused'] else 'Shell: active',
                'paused': s['paused'], 'hotkey': s['hotkey'], 'history_app_names': s['history_app_names'],
                'headless': bool(s.get('headless', False)),
                'show_dock_icon': bool(s.get('show_dock_icon', False)),
                'tailnet_enabled': bool(s.get('tailnet_enabled', True)),
                'supervisor': self.supervisor.status() if self.supervisor is not None else {},
                'window_mode': self.window is not None,
                'login': login_item(), 'tasks': self.mon.tasks, 'droid': self.mon.droid_lines(),
                'droid_raw': self.mon.droid, 'permissions': permissions(), 'sysmon': self.mon.sysmon}


if __name__ == '__main__':   # self-check: deep-link rules match JaegerDeepLinkTests' cases
    assert deep_link('jaeger://conversation/agent-native%3Abuilder') == {'target': 'conversation', 'session_id': 'agent-native:builder'}
    assert deep_link('jaeger://notifications') == {'target': 'notifications'}
    for bad in ('https://example.com/conversation/owned', 'file:///owned', 'jaeger://conversation/owned?run=tool',
                'jaeger://conversation/owned#approve', 'jaeger://user:secret@conversation/owned', 'jaeger://conversation:80/owned',
                'jaeger://conversation/owned/extra', 'jaeger://conversation/..', 'jaeger://conversation/%2Fother',
                'jaeger://conversation/%252Fother', 'jaeger://conversation/owned%0Aother', 'jaeger://notifications/extra',
                'jaeger://run/owned', 'jaeger://conversation/', 'jaeger://conversation/' + 'x' * 257):
        assert deep_link(bad) is None, bad
    print('shell self-check ok')
