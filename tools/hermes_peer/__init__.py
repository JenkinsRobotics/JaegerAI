"""Gateway-scoped listener; no network server, scheduler or tool overrides."""

import fcntl
import json
import os
import threading
from pathlib import Path


def register(ctx):
    root = Path(ctx._manager.home_path) / "jaeger-peer"
    if not (root / "settings.json").is_file():
        return
    from . import intake
    from .panel import register_panel

    register_panel(ctx, root)
    # Documented plugin event only: passive intake of explicit opt-in durable
    # task requests. Observer shape, never consumes the message, never dispatches.
    try:
        ctx.register_hook("post_gateway_admission", intake.make_handler(root))
    except Exception:
        pass
    stop = threading.Event()
    wake = threading.Event()

    def unload():
        stop.set()
        wake.set()

    ctx.on_unload(unload)
    threading.Thread(
        target=worker, args=(ctx, root, stop, wake), name="jaeger-peer", daemon=True
    ).start()


def worker(ctx, root, stop, wake):
    from .link import Gateway, sweep
    from .peer import Board

    for _ in range(120):
        if stop.wait(0.5):
            return
        if ctx._manager.has_gateway_message_injector and ctx._manager._cli_ref is None:
            break
    else:
        return
    with (root / "listener.lock").open("a") as lock:
        while not stop.is_set():
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                stop.wait(2)
        if stop.is_set():
            return
        g = Gateway(json.loads((root / "settings.json").read_text()))
        b = Board(root)
        online = threading.Event()
        threading.Thread(
            target=g.listen,
            args=(stop, wake, online),
            name="jaeger-events",
            daemon=True,
        ).start()

        def send(msg, session_key):
            if stop.is_set() or ctx._manager._cli_ref is not None:
                return False
            return ctx.inject_message(msg, session_key=session_key)

        try:
            b.health("pid", str(os.getpid()))
            while not stop.is_set():
                trigger = wake.wait(45)
                wake.clear()
                if stop.wait(0.5):
                    break
                b.health("stream", "connected" if online.is_set() else "reconnecting")
                b.health("last_trigger", "event" if trigger else "recovery")
                try:
                    sweep(b, g, send)
                except Exception as exc:  # noqa: BLE001 - isolate failed sweeps from the gateway
                    b.health("last_exception", type(exc).__name__)
        finally:
            stop.set()
            b.health("stream", "stopped")
            b.db.close()
