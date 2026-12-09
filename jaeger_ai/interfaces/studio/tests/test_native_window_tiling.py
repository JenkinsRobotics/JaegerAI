"""Regression tests for native macOS window dragging, tiling, and auto-snap support."""
from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

from jaeger_ai.interfaces.studio import native_tiling as studio_native


class _FakeToolbar:
    def __init__(self):
        self.identifier = None
        self.baseline_separator = True

    def initWithIdentifier_(self, ident):
        self.identifier = ident
        return self

    def setShowsBaselineSeparator_(self, flag):
        self.baseline_separator = flag


class _FakeBar:
    def __init__(self):
        self.bg = None

    def respondsToSelector_(self, _sel):
        return True

    def setBackgroundColor_(self, color):
        self.bg = color


class _FakeSubviews:
    def __init__(self, bar):
        self._bar = bar

    def lastObject(self):
        return self._bar


class _FakeSuperview:
    def __init__(self, bar):
        self._bar = bar

    def subviews(self):
        return _FakeSubviews(self._bar)


class _FakeContentView:
    def __init__(self, bar):
        self._super = _FakeSuperview(bar)
        self.wk_js_calls = []

    def superview(self):
        return self._super

    def evaluateJavaScript_completionHandler_(self, script, handler):
        self.wk_js_calls.append((script, handler))


class _FakeNSWindow:
    def __init__(self):
        self._style_mask = 1 | 2 | 4 | 8  # titled | closable | miniaturizable | resizable
        self._collection_behavior = 0
        self._min_size = (680, 500)
        self._content_view = _FakeContentView(_FakeBar())
        self.perform_drag_events = []
        self.frame_origins = []
        self.toolbar = None
        self.toolbar_style = None
        self.transparent = False
        self.title_visibility = None
        self.movable_by_bg = None

    def styleMask(self):
        return self._style_mask

    def setStyleMask_(self, mask):
        self._style_mask = mask

    def collectionBehavior(self):
        return self._collection_behavior

    def setCollectionBehavior_(self, behavior):
        self._collection_behavior = behavior

    def setMinSize_(self, size):
        self._min_size = tuple(size)

    def setTitlebarAppearsTransparent_(self, flag):
        self.transparent = flag

    def setTitleVisibility_(self, vis):
        self.title_visibility = vis

    def setToolbar_(self, toolbar):
        self.toolbar = toolbar

    def setToolbarStyle_(self, style):
        self.toolbar_style = style

    def setMovableByWindowBackground_(self, flag):
        self.movable_by_bg = flag

    def contentView(self):
        return self._content_view

    def performWindowDragWithEvent_(self, event):
        self.perform_drag_events.append(event)

    def setFrameOrigin_(self, point):
        self.frame_origins.append(point)


class _FakeEvent:
    def __init__(self, ev_type, window):
        self._type = ev_type
        self._window = window

    def type(self):
        return self._type

    def window(self):
        return self._window


class _FakeWindow:
    def __init__(self, ns_window):
        self.native = ns_window
        self.move = None
        self.evaluated_js = []

    def evaluate_js(self, code):
        self.evaluated_js.append(code)


class NativeWindowTilingTest(unittest.TestCase):
    def _make_fake_appkit(self, ns_window, *, pressed_mask=1, current_event=None):
        appkit = types.ModuleType("AppKit")
        appkit.NSWindowStyleMaskTitled = 1
        appkit.NSWindowStyleMaskClosable = 2
        appkit.NSWindowStyleMaskMiniaturizable = 4
        appkit.NSWindowStyleMaskResizable = 8
        appkit.NSWindowStyleMaskFullSizeContentView = 32768
        appkit.NSWindowTitleHidden = 1
        appkit.NSWindowToolbarStyleUnifiedCompact = 4
        appkit.NSWindowCollectionBehaviorFullScreenPrimary = 128
        appkit.NSEventTypeLeftMouseDown = 1
        appkit.NSEventTypeLeftMouseDragged = 6
        appkit.NSEventMaskLeftMouseDown = 1 << 1
        appkit.NSEventMaskLeftMouseDragged = 1 << 6

        monitor_callbacks = []

        class _FakeNSEvent:
            @staticmethod
            def pressedMouseButtons():
                return pressed_mask

            @staticmethod
            def addLocalMonitorForEventsMatchingMask_handler_(mask, handler):
                monitor_callbacks.append((mask, handler))
                return ("monitor", mask)

            @staticmethod
            def mouseLocation():
                return types.SimpleNamespace(x=200, y=200)

        class _FakeNSToolbar:
            @staticmethod
            def alloc():
                return _FakeToolbar()

        class _FakeNSColor:
            @staticmethod
            def clearColor():
                return "clear"

        appkit.NSEvent = _FakeNSEvent
        appkit.NSToolbar = _FakeNSToolbar
        appkit.NSColor = _FakeNSColor
        appkit.NSApp = types.SimpleNamespace(currentEvent=lambda: current_event)
        return appkit, monitor_callbacks

    def test_draw_under_enables_macos_tiling_and_uses_native_perform_window_drag(self):
        ns = _FakeNSWindow()
        win = _FakeWindow(ns)
        drag_ev = _FakeEvent(1, ns)  # NSEventTypeLeftMouseDown
        appkit, monitors = self._make_fake_appkit(ns, pressed_mask=1, current_event=None)

        with mock.patch.dict(sys.modules, {"AppKit": appkit}):
            studio_native.apply_native_titlebar_tiling(win)

            self.assertTrue(ns._style_mask & appkit.NSWindowStyleMaskFullSizeContentView)
            self.assertTrue(ns._style_mask & appkit.NSWindowStyleMaskResizable)
            self.assertTrue(ns._collection_behavior & appkit.NSWindowCollectionBehaviorFullScreenPrimary)
            self.assertLessEqual(ns._min_size[0], 420)
            self.assertLessEqual(ns._min_size[1], 500)
            self.assertTrue(monitors, "Expected a local NSEvent monitor to capture WindowServer drag events")

            # Simulate real mouseDown captured by AppKit monitor before WKWebView sends pywebviewMoveWindow.
            _, handler = monitors[0]
            self.assertIs(handler(drag_ev), drag_ev)

            win.move(120, 80)

        self.assertEqual(ns.perform_drag_events, [drag_ev])
        self.assertEqual(ns.frame_origins, [])
        self.assertTrue(
            any("mouseup" in js for js, _ in ns._content_view.wk_js_calls),
            "Expected non-blocking WKWebView mouseup dispatch after native drag",
        )
        self.assertEqual(
            win.evaluated_js,
            [],
            "Must not call blocking pywebview evaluate_js on the AppKit main thread when WKWebView is available",
        )

    def test_drag_ignored_when_mouse_button_not_held(self):
        ns = _FakeNSWindow()
        win = _FakeWindow(ns)
        drag_ev = _FakeEvent(1, ns)
        appkit, monitors = self._make_fake_appkit(ns, pressed_mask=0, current_event=drag_ev)

        with mock.patch.dict(sys.modules, {"AppKit": appkit}):
            studio_native.apply_native_titlebar_tiling(win)
            win.move(10, 10)

        self.assertEqual(ns.perform_drag_events, [])
        self.assertEqual(ns.frame_origins, [])


if __name__ == "__main__":
    unittest.main()
