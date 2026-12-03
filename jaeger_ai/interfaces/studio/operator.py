"""Product composition around the released Operator, not a copied Agent engine."""
from __future__ import annotations

from pathlib import Path
from urllib.parse import quote
import base64
import binascii
import uuid

from jaeger_agent.ui.service import Operator
from jaeger_agent.ui import settings as operator_settings
from jaeger_ai import __version__

from .runtime import GatewayRuntime, SessionMap
from .history import GatewayHistory, turns
from .gateway import GatewayError
from .model_state import ModelState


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
        super().__init__(root, runtime_factory=self._gateway_runtime, background=background)
        self.project = project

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

    def import_sessions(self):
        """Adopt existing Gateway conversations without resetting or copying context."""
        sessions = self.gateway.call("GET", "/v1/sessions?limit=1000").get("sessions", [])
        known = set(self.session_map.mapping.values())
        for session in sessions:
            sid = session["session_id"]
            if (
                sid in {"sess_jaeger_agents", "sess_jaeger_test"}
                or sid.startswith(("sess_bot_", "sess_job_", "sess_subagent_", "sess_auto_", "sess_agent_"))
            ):
                continue  # Internal specialist/bot/diagnostic sessions stay out of the main chat list.
            if sid in known:
                continue
            key = "gateway-" + sid
            self.store.add_conversation(key)
            self.store.update_conversation(key, name=session.get("title") or "Gateway conversation")
            self.session_map.mapping[key] = sid
        self.session_map.save()

    def conversation(self):
        result = super().conversation()
        sid = self.session_map.mapping.get(self.session)
        if not sid:
            return result
        try:
            result['history'] = turns(self.gateway_history.read(sid), self.session)
        except GatewayError as exc:
            result['state']['error'] = str(exc)
            cached = self.gateway_history.cache.get(sid)
            if cached:
                result['history'] = turns(cached, self.session)
        return result

    def export_conversation(self, session):
        with self.lock:
            if not session or session != self.session:
                raise ValueError("The conversation changed in another window. Review it before exporting.")
            return self.conversation()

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
