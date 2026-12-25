"""Persistent 80ms-grace LSP Manager with baseline diffing, rapid-edit superseding, and deferred delivery.

Design:
- Keeps one warm language server per `(server_id, root_dir)` on a dedicated daemon event loop.
- Never blocks file writes: callers wait up to `inline_budget_s` (default 80ms).
- Warm LSP servers answer within the 80ms budget and return newly introduced diagnostics inline.
- Slower checks (e.g., cold server startup) return immediately (`deferred=True`) and deliver
  their newly introduced diagnostics into the per-owner deferred queue for the next tool turn.
- Rapid successive edits to the same file by the same owner supersede the in-flight check and
  inherit the oldest pre-edit baseline so no introduced error is masked or duplicated.
"""

from __future__ import annotations

import asyncio
import atexit
import concurrent.futures
import contextlib
import hashlib
import logging
import shutil
import sys
import threading
import time
from collections import OrderedDict
from collections.abc import Iterator, Mapping, Sequence
from contextvars import ContextVar
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .client import PersistentLSPClient
from .diagnostics import Diagnostic
from .protocol import LSPProtocolError, LSPRequestError, diff_introduced_diagnostics

logger = logging.getLogger(__name__)

WRITE_BUDGET_S = 0.08
_VERDICT_CAP = 256
_MAX_DEFERRED_OWNERS = 64
_MAX_DEFERRED_PER_OWNER = 32
_SEVERITY_MAP = {1: "error", 2: "warning", 3: "info", 4: "hint"}
_LSP_OWNER: ContextVar[str | None] = ContextVar("jaeger_lsp_owner", default=None)


@contextlib.contextmanager
def bind_lsp_owner(owner: str | None) -> Iterator[None]:
    """Bind the active session/worker owner ID for deferred LSP diagnostic isolation."""
    token = _LSP_OWNER.set(str(owner).strip() if owner else None)
    try:
        yield
    finally:
        _LSP_OWNER.reset(token)


def current_lsp_owner() -> str | None:
    """Return the currently bound session/worker owner ID, if any."""
    return _LSP_OWNER.get()


@dataclass(frozen=True)
class ServerSpec:
    """Configuration for a stdio language server."""

    server_id: str
    command: tuple[str, ...]
    extensions: tuple[str, ...]
    language_ids: Mapping[str, str]


@dataclass(frozen=True)
class EditCheckOutcome:
    """Result returned by `LSPManager.check_edit()` within its 80ms inline budget."""

    available: bool
    inline: bool
    deferred: bool
    server_id: str = ""
    diagnostics: tuple[Diagnostic, ...] = ()
    elapsed_ms: float = 0.0


@dataclass(frozen=True)
class DeferredNote:
    """Queued LSP diagnostic batch ready to attach to the next tool or turn result."""

    path: str
    server_id: str
    diagnostics: tuple[Diagnostic, ...]
    baseline_text: str | None


@dataclass
class _InflightCheck:
    task: asyncio.Task[tuple[list[dict[str, Any]] | None, str | None, str]]
    baseline_text: str | None
    superseded: bool = False


def _find_executable(binary: str) -> str | None:
    """Resolve binary from PATH or the active Python venv's bin directory."""
    direct = shutil.which(binary)
    if direct:
        return direct
    for base in (Path(sys.executable).parent, Path(sys.prefix) / "bin"):
        cand = base / binary
        if cand.is_file():
            return str(cand)
    return None


def discover_default_servers() -> list[ServerSpec]:
    """Detect installed language servers without requiring external config."""
    specs: list[ServerSpec] = []
    py_exts = (".py", ".pyi")
    py_langs = {".py": "python", ".pyi": "python"}
    for sid, binary, args in (
        ("basedpyright", "basedpyright-langserver", ("--stdio",)),
        ("pyright", "pyright-langserver", ("--stdio",)),
        ("ruff-lsp", "ruff", ("server",)),
    ):
        exe = _find_executable(binary)
        if exe:
            specs.append(ServerSpec(sid, (exe, *args), py_exts, py_langs))
            break

    ts_exe = _find_executable("typescript-language-server")
    if ts_exe:
        specs.append(
            ServerSpec(
                "tsserver",
                (ts_exe, "--stdio"),
                (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"),
                {
                    ".ts": "typescript",
                    ".tsx": "typescriptreact",
                    ".js": "javascript",
                    ".jsx": "javascriptreact",
                    ".mjs": "javascript",
                    ".cjs": "javascript",
                },
            )
        )

    swift_exe = _find_executable("sourcekit-lsp")
    if swift_exe:
        specs.append(ServerSpec("sourcekit-lsp", (swift_exe,), (".swift",), {".swift": "swift"}))

    rust_exe = _find_executable("rust-analyzer")
    if rust_exe:
        specs.append(ServerSpec("rust-analyzer", (rust_exe,), (".rs",), {".rs": "rust"}))

    go_exe = _find_executable("gopls")
    if go_exe:
        specs.append(ServerSpec("gopls", (go_exe,), (".go",), {".go": "go"}))

    return specs


def _text_digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "surrogateescape")).hexdigest()


def _lsp_dict_to_diagnostic(abs_path: str, raw: Mapping[str, Any], server_id: str) -> Diagnostic:
    rng = raw.get("range") if isinstance(raw.get("range"), Mapping) else {}
    start = rng.get("start") if isinstance(rng.get("start"), Mapping) else {}
    sev_num = int(raw.get("severity") or 1)
    severity = _SEVERITY_MAP.get(sev_num, "error")
    code = str(raw.get("code") or "")
    msg = (str(raw.get("message") or "").splitlines() or [""])[0].strip()
    if code and not msg.startswith(code):
        msg = f"{code}: {msg}"
    return Diagnostic(
        file=abs_path,
        line=int(start.get("line") or 0) + 1,
        col=int(start.get("character") or 0) + 1,
        severity=severity,
        message=msg,
        source=str(raw.get("source") or server_id),
    )


class LSPManager:
    """Thread-safe persistent LSP lifecycle, 80ms inline grace check, and deferred queue."""

    def __init__(
        self,
        *,
        servers: Sequence[ServerSpec] | None = None,
        wait_budget_s: float = 2.0,
        start_timeout_s: float = 15.0,
    ) -> None:
        self._servers = list(servers) if servers is not None else discover_default_servers()
        self._wait_budget_s = max(0.05, float(wait_budget_s))
        self._start_timeout_s = max(1.0, float(start_timeout_s))
        self._loop_lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._clients: dict[tuple[str, str], PersistentLSPClient] = {}
        self._broken: dict[tuple[str, str], float] = {}
        self._verdicts: OrderedDict[str, tuple[str, list[dict[str, Any]]]] = OrderedDict()
        self._tail: dict[str, _InflightCheck] = {}
        self._inflight: dict[tuple[str, str], _InflightCheck] = {}
        self._deferred_lock = threading.Lock()
        self._deferred_cond = threading.Condition(self._deferred_lock)
        self._deferred: OrderedDict[str, OrderedDict[str, DeferredNote]] = OrderedDict()
        self._pending_owners: dict[str, set[object]] = {}
        self._closed = False

    def available_servers(self) -> list[dict[str, Any]]:
        return [
            {
                "server_id": s.server_id,
                "command": list(s.command),
                "extensions": list(s.extensions),
            }
            for s in self._servers
        ]

    def _spec_for_path(self, path: Path) -> ServerSpec | None:
        suffix = path.suffix.lower()
        for spec in self._servers:
            if suffix in spec.extensions:
                return spec
        return None

    def _ensure_loop(self) -> asyncio.AbstractEventLoop:
        with self._loop_lock:
            if self._loop is not None and self._loop.is_running():
                return self._loop
            ready = threading.Event()
            created: list[asyncio.AbstractEventLoop] = []

            def _runner() -> None:
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                created.append(loop)
                ready.set()
                try:
                    loop.run_forever()
                finally:
                    loop.close()

            self._thread = threading.Thread(target=_runner, name="jaeger-lsp-loop", daemon=True)
            self._thread.start()
            ready.wait(timeout=5.0)
            self._loop = created[0]
            return self._loop

    def _remember_verdict(self, abs_path: str, text: str, diags: list[dict[str, Any]]) -> None:
        self._verdicts.pop(abs_path, None)
        self._verdicts[abs_path] = (_text_digest(text), list(diags))
        while len(self._verdicts) > _VERDICT_CAP:
            self._verdicts.popitem(last=False)

    def _recall_verdict(self, abs_path: str, text: str) -> list[dict[str, Any]] | None:
        hit = self._verdicts.get(abs_path)
        if hit is not None and hit[0] == _text_digest(text):
            return list(hit[1])
        return None

    def _post_deferred(
        self,
        owner: str,
        abs_path: str,
        server_id: str,
        diagnostics: tuple[Diagnostic, ...],
        baseline_text: str | None,
    ) -> None:
        if not owner or not diagnostics:
            return
        with self._deferred_lock:
            notes = self._deferred.pop(owner, None) or OrderedDict()
            notes[abs_path] = DeferredNote(
                path=abs_path,
                server_id=server_id,
                diagnostics=diagnostics,
                baseline_text=baseline_text,
            )
            while len(notes) > _MAX_DEFERRED_PER_OWNER:
                notes.popitem(last=False)
            self._deferred[owner] = notes
            while len(self._deferred) > _MAX_DEFERRED_OWNERS:
                self._deferred.popitem(last=False)

    def _take_deferred(self, owner: str | None, abs_path: str) -> DeferredNote | None:
        if not owner:
            return None
        with self._deferred_lock:
            notes = self._deferred.get(owner)
            return notes.pop(abs_path, None) if notes else None

    def drain_deferred(self, owner: str) -> list[DeferredNote]:
        """Pop all queued deferred diagnostics for ``owner`` (oldest first)."""
        if not owner:
            return []
        with self._deferred_lock:
            notes = self._deferred.pop(owner, None)
            return list(notes.values()) if notes else []

    def wait_deferred(self, owner: str, *, timeout_s: float = 3.0) -> list[DeferredNote]:
        """Wait boundedly for ``owner``'s in-flight checks to settle, then drain queued notes."""
        if not owner:
            return []
        with self._deferred_cond:
            self._deferred_cond.wait_for(lambda: not self._pending_owners.get(owner), timeout=max(0.0, timeout_s))
            notes = self._deferred.pop(owner, None)
            return list(notes.values()) if notes else []

    async def _get_or_spawn(self, spec: ServerSpec, root_dir: Path) -> PersistentLSPClient | None:
        key = (spec.server_id, str(root_dir))
        spawn_locks = getattr(self, "_spawn_locks", None)
        if spawn_locks is None:
            spawn_locks = {}
            self._spawn_locks = spawn_locks
        lock = spawn_locks.setdefault(key, asyncio.Lock())
        async with lock:
            broken_until = self._broken.get(key, 0.0)
            if broken_until > time.monotonic():
                return None
            client = self._clients.get(key)
            if client is not None and client.alive:
                return client
            if client is not None:
                await client.close()
            client = PersistentLSPClient(spec.command, root_dir=root_dir, server_id=spec.server_id)
            try:
                await client.start(timeout_s=self._start_timeout_s)
            except (LSPProtocolError, LSPRequestError, OSError, TimeoutError, RuntimeError) as exc:
                logger.debug("LSP server %s failed to start for %s: %s", spec.server_id, root_dir, exc)
                await client.close()
                self._broken[key] = time.monotonic() + 30.0
                return None
            self._clients[key] = client
            self._broken.pop(key, None)
            return client

    async def _run_serialized_check(
        self,
        spec: ServerSpec,
        root_dir: Path,
        abs_path: str,
        pre_text: str | None,
        post_text: str,
        owner: str | None,
    ) -> tuple[list[dict[str, Any]] | None, str | None, str]:
        baseline_text = pre_text
        tail = self._tail.get(abs_path)
        tail = tail if tail is not None and not tail.task.done() else None
        prev = self._inflight.get((owner, abs_path)) if owner else None
        if prev is not None and not prev.task.done():
            prev.superseded = True
            baseline_text = prev.baseline_text
        else:
            prev = None

        current = asyncio.current_task()
        assert current is not None
        me = _InflightCheck(task=current, baseline_text=baseline_text)
        self._tail[abs_path] = me
        if owner:
            self._inflight[(owner, abs_path)] = me

        try:
            waits = {t.task for t in (prev, tail) if t is not None}
            if waits:
                await asyncio.wait(waits)
            if me.superseded:
                return None, baseline_text, spec.server_id

            client = await self._get_or_spawn(spec, root_dir)
            if client is None:
                return None, baseline_text, spec.server_id

            lang_id = spec.language_ids.get(Path(abs_path).suffix.lower(), "plaintext")
            uri, _ver, seq_before = await client.sync_document(abs_path, post_text, language_id=lang_id)
            post_diags = await client.diagnose_synced(uri, seq_before=seq_before, wait_budget_s=self._wait_budget_s)
            if me.superseded:
                return None, baseline_text, spec.server_id
            if post_diags is None:
                return None, baseline_text, spec.server_id

            introduced = list(post_diags)
            if post_diags and baseline_text is not None:
                baseline = self._recall_verdict(abs_path, baseline_text)
                if baseline is None:
                    b_uri, _b_ver, b_seq = await client.sync_document(abs_path, baseline_text, language_id=lang_id)
                    baseline = await client.diagnose_synced(b_uri, seq_before=b_seq, wait_budget_s=self._wait_budget_s) or []
                    # Restore server document state back to post_text after baseline check.
                    await client.sync_document(abs_path, post_text, language_id=lang_id)
                if me.superseded:
                    return None, baseline_text, spec.server_id
                introduced = diff_introduced_diagnostics(
                    baseline,
                    post_diags,
                    pre_text=baseline_text,
                    post_text=post_text,
                )
            self._remember_verdict(abs_path, post_text, post_diags)
            if owner and not introduced:
                self._take_deferred(owner, abs_path)
            return introduced, baseline_text, spec.server_id
        finally:
            if self._tail.get(abs_path) is me:
                self._tail.pop(abs_path, None)
            if owner and self._inflight.get((owner, abs_path)) is me:
                self._inflight.pop((owner, abs_path), None)

    def check_edit(
        self,
        path: Path | str,
        *,
        pre_text: str | None,
        post_text: str,
        workspace: Path | str | None = None,
        owner: str | None = None,
        inline_budget_s: float = WRITE_BUDGET_S,
    ) -> EditCheckOutcome:
        """Schedule persistent LSP diagnostics for an edit, waiting at most ``inline_budget_s`` (default 80ms)."""
        if self._closed:
            return EditCheckOutcome(available=False, inline=False, deferred=False)
        target = Path(path).expanduser().resolve()
        spec = self._spec_for_path(target)
        if spec is None:
            return EditCheckOutcome(available=False, inline=False, deferred=False)

        root_dir = Path(workspace).expanduser().resolve() if workspace else target.parent
        abs_path = str(target)
        older_note = self._take_deferred(owner, abs_path)
        effective_baseline = older_note.baseline_text if older_note is not None else pre_text

        t0 = time.perf_counter()
        loop = self._ensure_loop()
        token = object()
        if owner:
            with self._deferred_lock:
                self._pending_owners.setdefault(owner, set()).add(token)

        fut = asyncio.run_coroutine_threadsafe(
            self._run_serialized_check(spec, root_dir, abs_path, effective_baseline, post_text, owner),
            loop,
        )

        def _mark_settled() -> None:
            if not owner:
                return
            with self._deferred_cond:
                toks = self._pending_owners.get(owner)
                if toks is not None:
                    toks.discard(token)
                    if not toks:
                        self._pending_owners.pop(owner, None)
                self._deferred_cond.notify_all()

        try:
            raw_diags, _base, server_id = fut.result(timeout=max(0.0, float(inline_budget_s)))
            _mark_settled()
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            converted = tuple(_lsp_dict_to_diagnostic(abs_path, d, server_id) for d in (raw_diags or ()))
            return EditCheckOutcome(
                available=True,
                inline=True,
                deferred=False,
                server_id=server_id,
                diagnostics=converted,
                elapsed_ms=elapsed,
            )
        except concurrent.futures.TimeoutError:
            def _on_deferred_done(done_fut: concurrent.futures.Future[Any]) -> None:
                try:
                    raw_diags, base_txt, srv_id = done_fut.result()
                    if raw_diags and owner:
                        converted = tuple(_lsp_dict_to_diagnostic(abs_path, d, srv_id) for d in raw_diags)
                        self._post_deferred(owner, abs_path, srv_id, converted, base_txt)
                except Exception:
                    logger.debug("Deferred LSP check failed for %s", abs_path, exc_info=True)
                finally:
                    _mark_settled()

            fut.add_done_callback(_on_deferred_done)
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return EditCheckOutcome(
                available=True,
                inline=False,
                deferred=True,
                server_id=spec.server_id,
                diagnostics=(),
                elapsed_ms=elapsed,
            )
        except Exception:
            _mark_settled()
            logger.debug("Inline LSP edit check failed for %s", abs_path, exc_info=True)
            elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
            return EditCheckOutcome(available=True, inline=False, deferred=False, server_id=spec.server_id, elapsed_ms=elapsed)

    def shutdown(self) -> None:
        """Cleanly terminate all warm language servers and stop the background event loop."""
        self._closed = True
        with self._loop_lock:
            loop = self._loop
            thread = self._thread
            self._loop = None
            self._thread = None
        if loop is None or not loop.is_running():
            return

        async def _close_all() -> None:
            for client in list(self._clients.values()):
                with contextlib.suppress(Exception):
                    await client.close()
            self._clients.clear()
            current = asyncio.current_task()
            pending = [t for t in asyncio.all_tasks() if t is not current and not t.done()]
            for task in pending:
                task.cancel()
            if pending:
                with contextlib.suppress(Exception):
                    await asyncio.gather(*pending, return_exceptions=True)

        with contextlib.suppress(Exception):
            asyncio.run_coroutine_threadsafe(_close_all(), loop).result(timeout=4.0)
        loop.call_soon_threadsafe(loop.stop)
        if thread is not None:
            thread.join(timeout=2.0)


_MANAGER_LOCK = threading.Lock()
_SHARED_MANAGER: LSPManager | None = None


def get_lsp_manager() -> LSPManager:
    global _SHARED_MANAGER
    with _MANAGER_LOCK:
        if _SHARED_MANAGER is None:
            _SHARED_MANAGER = LSPManager()
        return _SHARED_MANAGER


def shutdown_lsp_manager() -> None:
    global _SHARED_MANAGER
    with _MANAGER_LOCK:
        mgr, _SHARED_MANAGER = _SHARED_MANAGER, None
    if mgr is not None:
        mgr.shutdown()


atexit.register(shutdown_lsp_manager)

__all__ = [
    "WRITE_BUDGET_S",
    "DeferredNote",
    "EditCheckOutcome",
    "LSPManager",
    "ServerSpec",
    "bind_lsp_owner",
    "current_lsp_owner",
    "discover_default_servers",
    "get_lsp_manager",
    "shutdown_lsp_manager",
]
