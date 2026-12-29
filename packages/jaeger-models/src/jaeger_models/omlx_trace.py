"""Bounded request journal. Never serialize arguments, responses or error messages."""
import json
import logging
import os
import sys
import threading
import time
import uuid
from contextlib import contextmanager
from pathlib import Path

_LOCK = threading.Lock()
_LIMIT = 2 * 1024 * 1024


def _callers():
    frame = sys._getframe(1)
    names = []
    for _ in range(40):
        if frame is None:
            break
        module = frame.f_globals.get('__name__', '')
        if module.startswith('jaeger_') and module not in (__name__, 'jaeger_models.omlx'):
            names.append(f'{module}.{frame.f_code.co_name}'[:140])
        frame = frame.f_back
    return names[:10]


def _write(**event):
    try:
        root = os.environ.get('JAEGER_STATE_DIR', '').strip()
        folder = (Path(root).expanduser() if root else Path.home() / '.jaeger') / 'logs'
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / 'omlx-requests.jsonl'
        line = json.dumps(dict(ts_ns=time.time_ns(), pid=os.getpid(), **event)) + '\n'
        with _LOCK:
            if path.exists() and path.stat().st_size >= _LIMIT:
                path.replace(path.with_suffix('.jsonl.1'))
            fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'a') as out:
                out.write(line)
    except (OSError, ValueError, TypeError, RuntimeError) as exc:
        # A full disk or inaccessible log must not interrupt inference.
        logging.getLogger(__name__).warning('Request journal unavailable: %s', type(exc).__name__)


@contextmanager
def trace_completion(model):
    request = uuid.uuid4().hex
    start = time.monotonic()
    _write(event='start', request=request, model=model[:160], callers=_callers())
    error = None
    try:
        yield
    except BaseException as exc:
        error = type(exc).__name__
        raise
    finally:
        _write(event='error' if error else 'returned', request=request, error=error,
               duration_ms=round((time.monotonic() - start) * 1000))
