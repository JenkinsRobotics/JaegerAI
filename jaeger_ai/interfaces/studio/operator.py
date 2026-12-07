"""Product composition around the released Operator, not a copied Agent engine."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote
import base64
import binascii
import time
import uuid

from jaeger_agent.ui.service import Operator
from jaeger_agent.ui import settings as operator_settings
from jaeger_ai import __version__

from .runtime import GatewayRuntime, SessionMap
from .history import GatewayHistory, turns
from .gateway import GatewayError
from .model_state import ModelState

MAIN_CHAT_SID = "sess_jaeger_chat"
MAIN_CHAT_KEY = "gateway-" + MAIN_CHAT_SID


class AIOperator(Operator):
    def __init__(self, root, gateway, *, project=None, background=False):
        # Process-local composition: both hot preferences and full settings use
        # the product's existing login item, never Jaeger Agent.app's item.
        from jaeger_agent.ui import login_item
        from .preferences import configure_login
        login_item.configure = configure_login
        self.gateway = gateway
        self.chat_images = {}
        self.model_state = ModelState(gateway)
        self.gateway_history = GatewayHistory(gateway)
        self.session_map = SessionMap(Path(root) / "gateway-sessions.json", gateway)
        self._last_gateway_sync = 0.0
        super().__init__(root, runtime_factory=self._gateway_runtime, background=background)
        self.project = project
        self._install_nonblocking_avatar_guard()

    def _install_nonblocking_avatar_guard(self):
        """Prevent avatar.control(), avatar.tools(), and avatar.catalog() from stalling Studio.

        - When Droid is asleep the WebGPU avatar iframe is intentionally unmounted, so a live
          PackBody has not reported its offered emotions yet. Calling body.control() or
          body.offers blocks for 20s inside _offered_at.wait(20).
        - avatar.catalog() parses every installed avatar.yaml from disk (~335ms for 66 packs)
          on every /api/avatar poll while holding avatar.lock; caching by (library_dir, mtime)
          with a 30s TTL drops /api/avatar to <2ms.
        """
        import time as _time

        avatar = getattr(self, "avatar", None)
        if avatar is None or getattr(avatar, "_jaeger_nonblocking_guard", False):
            return
        orig_control = avatar.control
        orig_tools = getattr(avatar, "tools", None)
        orig_catalog = getattr(avatar, "catalog", None)

        def _live_body_unready(body) -> bool:
            if body is None or not getattr(body, "live", False):
                return False
            offered = getattr(body, "_offered_at", None)
            return offered is not None and not offered.is_set()

        def safe_control(op, value=None, ttl_ms=5000):
            body = getattr(avatar, "body", None)
            if body is None:
                return {"ok": False, "error": "No avatar attached"}
            if _live_body_unready(body):
                return {"ok": True, "deferred": "renderer_not_ready"}
            return orig_control(op, value, ttl_ms)

        avatar.control = safe_control

        if callable(orig_tools):
            def safe_tools():
                body = getattr(avatar, "body", None)
                if body is None or _live_body_unready(body):
                    return {"view": None, "offers": {}}
                return orig_tools()

            avatar.tools = safe_tools

        if callable(orig_catalog):
            cache_state = {"key": None, "ts": 0.0, "data": []}

            def cached_catalog():
                lib = getattr(getattr(avatar, "settings", None), "library_dir", "") or ""
                mtime = 0.0
                if lib:
                    try:
                        mtime = Path(lib).expanduser().stat().st_mtime
                    except OSError:
                        mtime = 0.0
                now = _time.monotonic()
                key = (lib, mtime)
                if cache_state["key"] == key and (now - cache_state["ts"]) < 30.0:
                    return list(cache_state["data"])
                rows = orig_catalog()
                cache_state["key"] = key
                cache_state["ts"] = now
                cache_state["data"] = list(rows) if isinstance(rows, list) else []
                return list(cache_state["data"])

            avatar.catalog = cached_catalog

        avatar._jaeger_nonblocking_guard = True

    def _gateway_runtime(self, *, config):
        return GatewayRuntime(config=config, gateway=self.gateway, sessions=self.session_map,
                              store=self.store, operator=self)

    def submit_with_images(self, body):
        from jaeger_agent.ui import operator_jobs
        images = body.get('images')
        if not isinstance(images, list) or not 1 <= len(images) <= 6:
            raise ValueError('Attach one to six JPEG or PNG images')
        for image in images:
            if not isinstance(image, str) or len(image) > 5_592_408:
                raise ValueError('Each image must be 4 MiB or smaller')
            try:
                raw = base64.b64decode(image, validate=True)
            except binascii.Error as exc:
                raise ValueError('Invalid image encoding') from exc
            if len(raw) > 4 * 1024 * 1024 or not raw.startswith((b'\xff\xd8\xff', b'\x89PNG\r\n\x1a\n')):
                raise ValueError('Attach JPEG or PNG images of at most 4 MiB')
        text = body.get('text')
        if not isinstance(text, str) or not body.get('session'):
            raise ValueError('Expected a message and its conversation')
        rid = uuid.uuid4().hex
        with self.lock:
            if self.status != 'ready' or self.requests:
                raise ValueError('Wait for the active turn to finish before sending images')
            self.chat_images.clear()
            self.chat_images[rid] = images
            try:
                return operator_jobs.submit(self, text.strip() or 'Please inspect the attached images.',
                                            session=body['session'], request_id=rid)
            except Exception:
                self.chat_images.pop(rid, None)
                raise

    @staticmethod
    def _is_internal_gateway_session(sid: str) -> bool:
        return (
            sid in {"sess_jaeger_agents", "sess_jaeger_test"}
            or sid.startswith(("sess_bot_", "sess_job_", "sess_subagent_", "sess_auto_", "sess_agent_"))
        )

    def _prune_stale_gateway_conversations(self, seen_ids: set[str]) -> bool:
        """Remove orphaned or internal gateway-* conversations deleted from Gateway."""
        changed = False
        try:
            existing = list(self.store.conversations())
        except Exception:  # noqa: BLE001
            return False
        existing_ids = {str(c.get("id") or "") for c in existing if isinstance(c, dict)}
        active_session = getattr(self, "session", "")
        is_busy = bool(getattr(self, "requests", None))
        with self.session_map.lock:
            candidates = set(existing_ids) | set(self.session_map.mapping.keys())
            for cid in sorted(candidates):
                if not cid or cid == MAIN_CHAT_KEY or cid.startswith("gateway-sess_bot_"):
                    continue
                sid = self.session_map.mapping.get(cid)
                if not sid and cid.startswith("gateway-"):
                    sid = cid[len("gateway-"):]
                if not sid:
                    continue
                is_internal = (
                    sid in {"sess_jaeger_agents", "sess_jaeger_test"}
                    or sid.startswith(("sess_job_", "sess_subagent_", "sess_auto_", "sess_agent_"))
                )
                is_orphaned = (sid != MAIN_CHAT_SID and not sid.startswith("sess_bot_") and sid not in seen_ids)
                if not (is_internal or is_orphaned):
                    continue
                if cid == active_session and is_busy:
                    continue
                if cid == active_session and MAIN_CHAT_KEY in existing_ids:
                    try:
                        self.select_conversation(MAIN_CHAT_KEY)
                        active_session = MAIN_CHAT_KEY
                    except Exception:  # noqa: BLE001
                        pass
                if cid in existing_ids:
                    try:
                        self.store.delete_conversation(cid)
                        changed = True
                    except Exception:  # noqa: BLE001
                        pass
                if cid in self.session_map.mapping:
                    self.session_map.mapping.pop(cid, None)
                    changed = True
            if changed:
                self.session_map.save()
        return changed

    def sync_gateway_sessions(self, *, min_interval: float = 0.0, select_main: bool = False) -> bool:
        """Reconcile Studio's conversation list with live Gateway sessions (import new + prune deleted)."""
        now = time.monotonic()
        last = float(getattr(self, "_last_gateway_sync", 0.0))
        if min_interval > 0.0 and (now - last) < min_interval:
            return False
        self._last_gateway_sync = now
        try:
            sessions = self.gateway.call("GET", "/v1/sessions?limit=1000").get("sessions", [])
        except Exception:  # noqa: BLE001
            return False
        seen_ids = {s["session_id"] for s in sessions if isinstance(s, dict) and s.get("session_id")}
        if MAIN_CHAT_SID not in seen_ids:
            try:
                self.gateway.call("GET", "/v1/chat/session")
                sessions = [{"session_id": MAIN_CHAT_SID, "title": "Jaeger (Main)"}, *sessions]
                seen_ids.add(MAIN_CHAT_SID)
            except GatewayError:
                pass
        changed = self._prune_stale_gateway_conversations(seen_ids)
        main_label = self._main_chat_display_name()
        with self.session_map.lock:
            known = set(self.session_map.mapping.values())
            for session in sessions:
                sid = session["session_id"]
                if self._is_internal_gateway_session(sid):
                    continue  # Internal specialist/bot/diagnostic sessions stay out of the focus-chat list.
                key = "gateway-" + sid
                if sid == MAIN_CHAT_SID:
                    if sid not in known:
                        self.store.add_conversation(key)
                        self.store.update_conversation(key, name=main_label, pinned=True)
                        self.session_map.mapping[key] = sid
                        known.add(sid)
                        changed = True
                    else:
                        self.store.update_conversation(key, name=main_label, pinned=True)
                    continue
                if sid in known:
                    continue
                self.store.add_conversation(key)
                self.store.update_conversation(key, name=session.get("title") or "Gateway conversation")
                self.session_map.mapping[key] = sid
                known.add(sid)
                changed = True
            if changed:
                self.session_map.save()
        if select_main and MAIN_CHAT_KEY in self.session_map.mapping:
            try:
                self.select_conversation(MAIN_CHAT_KEY)
            except Exception:  # noqa: BLE001
                pass
        return changed

    def import_sessions(self):
        """Adopt existing Gateway conversations and prune deleted orphans without resetting context."""
        self.sync_gateway_sessions(min_interval=0.0, select_main=True)

    def _main_chat_display_name(self) -> str:
        """Resolve Main Dispatch Chat tab title from live Gateway identity (unit_id + ai_name)."""
        try:
            data = self.gateway.call("GET", "/v1/identity")
            ident = data.get("identity") if isinstance(data, dict) else None
            if isinstance(ident, dict):
                ai = str(ident.get("ai_name") or "").strip()
                unit = str(ident.get("unit_id") or "").strip()
                if ai and unit:
                    return ai if unit.lower() in ai.lower() else f"{unit} {ai}"
                if ai:
                    return ai
                if unit:
                    return unit
        except Exception:  # noqa: BLE001
            pass
        return "Jaeger (Main)"

    def open_main_conversation(self):
        """Pin and select the single continuous Main Chat thread (sess_jaeger_chat)."""
        self.gateway.call("GET", "/v1/chat/session")
        main_label = self._main_chat_display_name()
        with self.session_map.lock:
            if MAIN_CHAT_KEY not in self.session_map.mapping:
                self.store.add_conversation(MAIN_CHAT_KEY)
                self.store.update_conversation(MAIN_CHAT_KEY, name=main_label, pinned=True)
                self.session_map.mapping[MAIN_CHAT_KEY] = MAIN_CHAT_SID
                self.session_map.save()
            else:
                self.store.update_conversation(MAIN_CHAT_KEY, name=main_label, pinned=True)
        return self.select_conversation(MAIN_CHAT_KEY)

    def open_bot_dm(self, bot_id: str):
        """Open a direct 1-on-1 DM thread (sess_bot_<bot_id>) for a specialist agent."""
        clean = str(bot_id or "").strip().lower()
        if not clean:
            raise ValueError("A specialist bot_id is required")
        data = self.gateway.call("GET", "/v1/bots/" + quote(clean, safe="") + "/messages?limit=80")
        if not data.get("ok"):
            raise ValueError(str(data.get("error") or f"Unknown agent '{clean}'"))
        sid = str(data.get("session_id") or f"sess_bot_{clean}")
        bot_info = data.get("bot") if isinstance(data.get("bot"), dict) else {}
        bot_name = str(bot_info.get("name") or clean.capitalize()).strip()
        key = "gateway-" + sid
        with self.session_map.lock:
            self.store.add_conversation(key)
            self.store.update_conversation(key, name=f"{bot_name} · Direct")
            self.session_map.mapping[key] = sid
            self.session_map.save()
        return self.select_conversation(key)

    def fresh_topic(self, session_key: str | None = None) -> dict:
        """Roll the model's working context window inside the same continuous thread (preserving scrollback)."""
        key = session_key or self.session
        sid = self.session_map.mapping.get(key) or MAIN_CHAT_SID
        return self.gateway.call("POST", "/v1/sessions/" + quote(sid, safe="") + "/reset", {})

    def delete_conversation(self, cid):
        if cid == MAIN_CHAT_KEY or str(cid or "").startswith("gateway-sess_bot_"):
            raise ValueError("Main Chat and Agent DMs stay pinned and cannot be deleted.")
        return super().delete_conversation(cid)

    def _delete_conversation(self, session):
        sid = None
        with self.session_map.lock:
            sid = self.session_map.mapping.pop(session, None)
            if sid is not None:
                self.session_map.save()
        if not sid and str(session or "").startswith("gateway-"):
            sid = str(session)[len("gateway-"):]
        if sid and sid != MAIN_CHAT_SID and not sid.startswith("sess_bot_"):
            try:
                self.gateway.call("DELETE", "/v1/sessions/" + quote(sid, safe=""))
            except GatewayError:
                pass
        return super()._delete_conversation(session)

    def conversation(self):
        if getattr(self, "gateway", None) is not None and getattr(self, "store", None) is not None:
            self.sync_gateway_sessions(min_interval=3.0, select_main=False)
        return self._with_gateway_history(super().conversation())

    def _with_gateway_history(self, result):
        # The selected session may change while Gateway history is in flight.
        # Project the session captured alongside the other snapshot fields.
        session = result['state']['session']
        sid = self.session_map.mapping.get(session)
        if not sid:
            return result
        try:
            result['history'] = turns(self.gateway_history.read(sid), session)
        except GatewayError as exc:
            result['state']['error'] = str(exc)
            cached = self.gateway_history.cache.get(sid)
            if cached:
                result['history'] = turns(cached, session)
        return result

    def export_conversation(self, session):
        with self.lock:
            if not session or session != self.session:
                raise ValueError("The conversation changed in another window. Review it before exporting.")
            sid = self.session_map.mapping.get(session)
            if not sid:
                from jaeger_agent.ui.operator_conversations import export_conversation
                return export_conversation(self, session)
            result = super().conversation()
        result['history'] = turns(self.gateway_history.read_all(sid), session)
        return result

    def open_gateway_conversation(self, sid):
        # Verify existence before admitting an externally supplied deep link.
        self.gateway.call('GET', '/v1/sessions/' + quote(sid, safe='') + '/messages?page=latest')
        with self.session_map.lock:
            key = next((key for key, value in self.session_map.mapping.items() if value == sid), 'gateway-' + sid)
            self.store.add_conversation(key)
            self.session_map.mapping[key] = sid
            self.session_map.save()
        return self.select_conversation(key)

    def update_conversation(self, values):
        sid = self.session_map.mapping.get(values.get('id'))
        if sid and values.get('name') is not None:
            self.gateway.call('PATCH', '/v1/sessions/' + quote(sid, safe=''), {'title': values['name']})
        return super().update_conversation(values)

    def models(self, remote=False):
        response = self.gateway.call("GET", "/v1/models")
        return [{**row, "source": row.get("provider", "Gateway")} for row in response.get("models", [])]

    def tools(self):
        from jaeger_agent.ui.tool_catalog import display_category
        response = self.gateway.call("GET", "/v1/tools")
        rows = response.get("tools", [])
        return [{"name": row["name"], "description": row.get("description", ""),
                 "category": row.get("source", "Gateway"),
                 "display_category": display_category(row["name"], row.get("source", "Gateway")),
                 "side_effect": "read" if row.get("read_only") else "write",
                 "permission": row.get("tier", "write_local"), "available": row.get("available", True),
                 "enabled": row["name"] not in self.settings.agent.disabled_tools and self.settings.agent.tools_enabled
                 and (not self.settings.agent.read_only_tools or row.get("read_only", False))}
                for row in rows]

    def skills(self):
        return self.gateway.call("GET", "/v1/skills").get("skills", [])

    def apply(self, values):
        candidate = operator_settings.Settings.model_validate(values)
        self._idle()
        if candidate.agent.model and candidate.agent.model != self.settings.agent.model:
            response = self.gateway.call("POST", "/v1/models/select", {"model": candidate.agent.model})
            self.model_state.selected(response, candidate.agent.model)
        return super().apply(values)

    def configure_chat(self, values):
        # An explicit selection can equal the UI's saved default even after a
        # different model was selected in Gateway settings or another client.
        model = values.get('agent', {}).get('model')
        if model and model == self.settings.agent.model:
            self._idle()
            response = self.gateway.call('POST', '/v1/models/select', {'model': model})
            self.model_state.selected(response, model)
        return super().configure_chat(values)

    def snapshot(self):
        result = super().snapshot()
        result['model'] = self.model_state.read(result['model'])
        result.update(provider="Gateway", product="jaeger-ai", product_version=__version__, foundation_version="1.6.1")
        return result
