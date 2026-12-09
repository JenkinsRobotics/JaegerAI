"""macOS native titlebar & WindowServer drag/tiling support for Jaeger AI desktop windows.

Replaces pywebview's manual ``setFrameOrigin_`` drag loop with native AppKit
``NSWindow.performWindowDragWithEvent_`` so macOS Window Tiling (drag to left/right
edge to auto-size, drag to top edge to fill, corner quarter-tiling, and Split View)
works identically to native macOS apps like Codex and Safari.
"""
from __future__ import annotations

import threading

MIN_WINDOW_SIZE = (380, 480)
_MOUSEUP_CLEANUP_JS = "window.dispatchEvent(new MouseEvent('mouseup', {bubbles:true}));"


def _left_mouse_held(appkit) -> bool:
    return bool(appkit.NSEvent.pressedMouseButtons() & 1)


def _is_drag_event(appkit, event, ns_window) -> bool:
    if event is None:
        return False
    drag_types = (
        getattr(appkit, "NSEventTypeLeftMouseDown", 1),
        getattr(appkit, "NSEventTypeLeftMouseDragged", 6),
    )
    if event.type() not in drag_types:
        return False
    ev_win = event.window() if hasattr(event, "window") else None
    return ev_win is None or ev_win == ns_window


def _find_wkwebview(ns_window):
    """Locate the WKWebView inside ns_window without touching pywebview semaphores."""
    content = ns_window.contentView() if hasattr(ns_window, "contentView") else None
    if content is None:
        return None
    if hasattr(content, "evaluateJavaScript_completionHandler_"):
        return content
    subviews = content.subviews() if hasattr(content, "subviews") else ()
    for view in subviews or ():
        if hasattr(view, "evaluateJavaScript_completionHandler_"):
            return view
    return None


def _dispatch_mouseup_cleanup(window, ns_window) -> None:
    """Detach pywebview's JS mousemove drag listener without blocking the Cocoa main thread.

    pywebview's ``window.evaluate_js`` blocks on a semaphore waiting for the Cocoa main
    thread, so calling it synchronously from a WKScriptMessageHandler deadlocks. Prefer
    fire-and-forget ``WKWebView.evaluateJavaScript_completionHandler_`` directly, and
    fall back to a daemon thread otherwise.
    """
    wk = _find_wkwebview(ns_window)
    if wk is not None:
        try:
            wk.evaluateJavaScript_completionHandler_(_MOUSEUP_CLEANUP_JS, None)
            return
        except Exception:
            pass
    eval_fn = getattr(window, "evaluate_js", None)
    if callable(eval_fn):
        def _run():
            try:
                eval_fn(_MOUSEUP_CLEANUP_JS)
            except Exception:
                pass
        threading.Thread(target=_run, name="jaeger-drag-cleanup", daemon=True).start()


def apply_native_titlebar_tiling(window) -> None:
    """Configure an NSWindow for inset chrome + native macOS edge-snap tiling."""
    import AppKit

    ns = window.native
    style_flags = (
        getattr(AppKit, "NSWindowStyleMaskTitled", 1)
        | getattr(AppKit, "NSWindowStyleMaskClosable", 2)
        | getattr(AppKit, "NSWindowStyleMaskMiniaturizable", 4)
        | getattr(AppKit, "NSWindowStyleMaskResizable", 8)
        | getattr(AppKit, "NSWindowStyleMaskFullSizeContentView", 32768)
    )
    ns.setStyleMask_(ns.styleMask() | style_flags)

    full_screen_primary = getattr(AppKit, "NSWindowCollectionBehaviorFullScreenPrimary", 1 << 7)
    ns.setCollectionBehavior_(ns.collectionBehavior() | full_screen_primary)
    ns.setMinSize_(MIN_WINDOW_SIZE)
    ns.setTitlebarAppearsTransparent_(True)
    ns.setTitleVisibility_(AppKit.NSWindowTitleHidden)
    if hasattr(ns, "setMovableByWindowBackground_"):
        ns.setMovableByWindowBackground_(False)

    toolbar = AppKit.NSToolbar.alloc().initWithIdentifier_("jaeger-agent-header")
    toolbar.setShowsBaselineSeparator_(False)
    ns.setToolbar_(toolbar)
    ns.setToolbarStyle_(AppKit.NSWindowToolbarStyleUnifiedCompact)

    content_view = ns.contentView()
    superview = content_view.superview() if content_view is not None else None
    bar = superview.subviews().lastObject() if superview is not None else None
    if bar is not None and bar.respondsToSelector_("setBackgroundColor:"):
        bar.setBackgroundColor_(AppKit.NSColor.clearColor())

    last_event = [None]
    dragging = [False]

    mask = (
        getattr(AppKit, "NSEventMaskLeftMouseDown", 1 << 1)
        | getattr(AppKit, "NSEventMaskLeftMouseDragged", 1 << 6)
    )

    def _capture_mouse_event(event):
        if _is_drag_event(AppKit, event, ns):
            last_event[0] = event
        return event

    # Retain monitor on the window object so GC does not uninstall it.
    window._jaeger_drag_monitor = AppKit.NSEvent.addLocalMonitorForEventsMatchingMask_handler_(
        mask, _capture_mouse_event
    )

    def drag(x=0, y=0):
        del x, y
        if dragging[0] or not _left_mouse_held(AppKit):
            return
        event = last_event[0]
        if not _is_drag_event(AppKit, event, ns):
            current = AppKit.NSApp.currentEvent() if getattr(AppKit, "NSApp", None) is not None else None
            event = current if _is_drag_event(AppKit, current, ns) else None
        if event is None:
            return
        dragging[0] = True
        try:
            ns.performWindowDragWithEvent_(event)
        finally:
            dragging[0] = False
            last_event[0] = None
            _dispatch_mouseup_cleanup(window, ns)

    window.move = drag
