"""AgentRuntime adapter: submit to the existing JaegerAI loop, never load a model.

Operator IDs are mapped to Gateway sessions durably. Operator's transcript is a
display cache; it is never sent back as model history. Cancellation and steering
go to the same coordinator that handles Office, CLI and the previous screen.
"""
from __future__ import annotations

import json
from pathlib import Path
import threading
import time
from urllib.parse import quote
import uuid

from jaeger_agent.core.contracts import TurnResult
from jaeger_agent.core.runtime_store import TASK_CONTEXT
from .checkpoints import GatewayCheckpoint, continuation_evidence

from .gateway import Gateway, GatewayError


class SessionMap:
    def __init__(self, path: Path, gateway: Gateway, workspace=None):
        self.path, self.gateway, self.lock = path, gateway, threading.RLock()
        self.workspace = str(workspace or path.parent / "workspace")
        self.mapping = json.loads(path.read_text()) if path.exists() else {}

    def resolve(self, key):
        with self.lock:
            if key not in self.mapping:
                result = self.gateway.call("POST", "/v1/sessions", {
                    "title": "New chat", "workspace": self.workspace, "metadata": {"source": "jaeger-ai-studio", "operator_id": key},
                })
                self.mapping[key] = result["session"]["session_id"]
                self.save()
            return self.mapping[key]

    def save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self.mapping, indent=2) + "\n")
        temporary.replace(self.path)


class GatewayRuntime:
    helpers = None  # JaegerAI's persistent/default workers are exposed in Office.

    def __init__(self, *, config, gateway, sessions, store, operator=None):
        self.config, self.gateway, self.sessions, self.store = config, gateway, sessions, store
        self.operator = operator
        self.last_usage = {}
        self.events = None
        self.active = {}
        self.cancellations = {}
        self.receipts = {}
        self.lock = threading.RLock()
        self.closed = threading.Event()

    def start(self, *, events=None, **_):
        self.events = events or self.events

    def warmup(self, **_):
        deadline = time.monotonic() + 20
        while True:
            try:
                state = self.gateway.call("GET", "/health", timeout=3)
                break
            except GatewayError:
                if self.closed.is_set() or time.monotonic() >= deadline:
                    raise
                self.closed.wait(.5)
        if state.get('studio_contract') != 1:
            raise GatewayError('This Gateway predates the Studio contract. Restart the Gateway from the same Jaeger AI build as Studio.')
        if self.operator:
            self.operator.import_sessions()

    def health(self):
        return {"provider": "JaegerAI Gateway", "model": self.config.get("model", "")}

    def run_turn(self, text, *, session_key, on_delta=None, images=None, system_prompt=None):
        cancelled = threading.Event()
        with self.lock:
            self.cancellations[session_key] = cancelled
        request_id = (TASK_CONTEXT.get() or {}).get('id') or uuid.uuid4().hex
        if self.operator and hasattr(self.operator, 'chat_images'):
            with self.operator.lock:
                images = images or self.operator.chat_images.pop(request_id, None)
        result = TurnResult(outcome="failed", error="Gateway stream ended before a result")
        try:
            checkpoint = GatewayCheckpoint(self.store, request_id, text)
            session = self.sessions.resolve(session_key)
            if session.startswith("sess_bot_"):
                bot_id = session.removeprefix("sess_bot_")
                before_id = 0
                try:
                    snap = self.gateway.call("GET", "/v1/bots/" + quote(bot_id, safe="") + "/messages?limit=10")
                    before_id = max(
                        (int(m.get("id") or 0) for m in (snap.get("messages") or []) if isinstance(m, dict)),
                        default=0,
                    )
                except (GatewayError, OSError, ValueError):
                    before_id = 0
                resp = self.gateway.call(
                    "POST",
                    "/v1/bots/" + quote(bot_id, safe="") + "/chat",
                    {"message": text},
                )
                if not resp.get("ok"):
                    return TurnResult(outcome="failed", error=str(resp.get("error") or f"Could not reach @{bot_id}"))
                user_msg_id = int(resp.get("message_id") or 0)
                floor_id = max(before_id, user_msg_id)
                deadline = time.monotonic() + 120.0
                while time.monotonic() < deadline and not self.closed.is_set() and not cancelled.is_set():
                    try:
                        poll = self.gateway.call("GET", "/v1/bots/" + quote(bot_id, safe="") + "/messages?limit=15")
                        msgs = poll.get("messages") or []
                        replies = [
                            m for m in msgs
                            if isinstance(m, dict)
                            and int(m.get("id") or 0) > floor_id
                            and m.get("role") == "assistant"
                            and (m.get("metadata") or {}).get("status") != "running"
                            and str(m.get("content") or "").strip()
                        ]
                        if replies:
                            reply_text = str(replies[-1]["content"]).strip()
                            if on_delta is not None:
                                on_delta(reply_text)
                            return TurnResult(outcome="completed", text=reply_text)
                    except (GatewayError, OSError, ValueError):
                        pass
                    time.sleep(0.35)
                if self.closed.is_set() or cancelled.is_set():
                    return TurnResult(outcome="interrupted")
                fallback = f"@{bot_id} is still working in the background — the reply will appear here once finished."
                if on_delta is not None:
                    on_delta(fallback)
                return TurnResult(outcome="completed", text=fallback)
            path = "/v1/sessions/" + quote(session, safe="")
            payload = {"prompt": text, "request_id": request_id, "multitask_strategy": "enqueue",
                       "client_controls": {key: self.config[key] for key in ("tools_enabled", "read_only_tools", "disabled_tools", "system_prompt", "max_iterations", "max_tool_calls", "helpers_enabled") if key in self.config}}
            controls = payload['client_controls']
            if self.operator and self.config.get('model') != self.operator.settings.agent.model:
                controls['model'] = self.config.get('model', '')
            if system_prompt:
                controls['system_prompt'] = '\n\n'.join(filter(None, [controls.get('system_prompt'), system_prompt]))
            evidence = continuation_evidence(self.store, session_key)
            if evidence:
                controls['system_prompt'] = controls.get('system_prompt', '')[:24000] + evidence
            if controls.get('max_iterations') == 100:
                controls.pop('max_iterations')
            if controls.get('max_tool_calls') == 256:
                controls.pop('max_tool_calls')
            if images:
                payload["images"] = images
            with self.lock:
                if self.closed.is_set() or cancelled.is_set():
                    result = TurnResult(outcome="interrupted")
                    return result
                self.active[session_key] = (session, request_id)
            # Never hold self.lock across network I/O so stop(), steer(), and status polling stay non-blocking.
            self.gateway.call("POST", path + "/runs", payload)
            if self.closed.is_set() or cancelled.is_set():
                try:
                    self.gateway.call("POST", f"/v1/sessions/{quote(session, safe='')}/cancel",
                                      {"reason": "Stopped by owner in Jaeger AI"}, timeout=3)
                except (GatewayError, OSError):
                    pass
                result = TurnResult(outcome="interrupted")
                return result
            cursor, failures, checked = 0, 0, time.monotonic()
            while not self.closed.is_set():
                try:
                    for seq, event, envelope in self.gateway.events(session, cursor):
                        if self.closed.is_set():
                            result = TurnResult(outcome="interrupted")
                            return result
                        cursor = max(cursor, seq)
                        data = envelope.get("payload", envelope)
                        if event == "heartbeat" and time.monotonic() - checked > 10:
                            checked = time.monotonic()
                            durable = self.gateway.call("GET", path + "/runs/" + request_id)
                            if durable.get("status") in {"completed", "failed", "cancelled"}:
                                data = durable.get("result") or {}
                                data["request_id"] = request_id
                                event = "run." + durable["status"]
                        rid = data.get("request_id") or envelope.get("request_id")
                        # Ignore replayed history and other clients' work in the same session.
                        if rid != request_id:
                            continue
                        checkpoint.event(event, data)
                        failures = 0
                        if event == "text.delta" and on_delta:
                            on_delta(data.get("delta", ""))
                        elif event == "thinking.delta" and self.events:
                            self.events.activity("thinking", data.get("delta", ""))
                        elif event == "steer.applied":
                            with self.lock:
                                callback = self.receipts.pop(data.get("receipt_id"), None)
                            if callback:
                                callback()
                        elif event == 'browser.open' and self.operator:
                            self.operator.emit('browser', data.get('url', ''), {**data, 'session': session_key})
                        elif event == 'route.selected' and self.events:
                            target = str(data.get('target') or 'local')
                            model = str(data.get('model') or '').strip()
                            label = f"Using {target} · {model}" if model else f"Using {target} model"
                            self.events.activity('model_step', label)
                        elif event == 'step.thinking' and self.events:
                            step = int(data.get('step') or 1)
                            self.events.activity('model_step' if step > 1 else 'thinking', f'Reviewing results (step {step})…' if step > 1 else 'Thinking…')
                        elif event == 'avatar.action' and self.operator:
                            # The Gateway remains authoritative for model-requested avatar
                            # actions. Studio owns only the selected presentation body, so
                            # translate the durable event into that body's public controls.
                            # Presentation failures must never fail the agent's actual turn.
                            try:
                                emotion = str(data.get('emotion') or '').strip()
                                move = str(data.get('move') or '').strip()
                                gesture = str(data.get('gesture') or '').strip()
                                clip = str(data.get('clip') or '').strip()
                                if emotion:
                                    self.operator.avatar.control('emotion', emotion)
                                for action in dict.fromkeys(filter(None, (move, gesture))):
                                    self.operator.avatar.control('act', action)
                                if clip:
                                    self.operator.avatar.control('clip', clip)
                            except Exception:  # noqa: BLE001
                                pass
                        elif event.startswith("tool."):
                            self._tool(event, data)
                        elif event == "run.completed":
                            result = TurnResult(text=data.get("content") or data.get("final_text") or "",
                                                error=data.get("error") or ("Gateway stopped before completion: " + data["verdict"] if data.get("verdict") in {"error", "budget_exhausted"} else None),
                                                outcome={"failed": "failed", "aborted": "interrupted", "cancelled": "interrupted", "interrupted": "interrupted", "loop_halted": "interrupted", "budget_exhausted": "failed", "error": "failed"}.get(data.get("verdict"), "completed"), usage=data.get("usage") or {})
                            return result
                        elif event in {"run.failed", "run.cancelled"}:
                            result = TurnResult(error=data.get("error") if event == "run.failed" else None,
                                                outcome="failed" if event == "run.failed" else "interrupted")
                            return result
                    failures += 1
                except (OSError, ValueError):
                    failures += 1
                if failures >= 3:
                    raise GatewayError("Lost the Gateway event stream. The work may still be running; inspect Office before retrying.")
                self.closed.wait(min(failures, 3))
            result = TurnResult(outcome="interrupted")
            return result
        except Exception as exc:
            result = TurnResult(outcome="failed", error=str(exc))
            raise
        finally:
            with self.lock:
                self.active.pop(session_key, None)
                self.cancellations.pop(session_key, None)
                self.receipts.clear()
            self.last_usage = result.usage
            self.store.record(session_key, text, result.text, result.outcome, result.error)

    def _tool(self, event, data):
        if not self.events:
            return
        record = {"phase": "start" if event == "tool.started" else "result",
                  "call_id": data.get("call_id"), "arguments": data.get("arguments"),
                  "result": data.get("output"), "ok": event != "tool.failed",
                  "detail": data.get("error", ""), "elapsed_s": (data.get("duration_ms") or 0) / 1000}
        if data.get("file_change"):
            record["files"] = [data["file_change"]]
        self.events.tool_record(data.get("tool") or "tool", record)

    def run_multimodal_turn(self, content, *, text, session_key, on_delta=None, system_prompt=None, **_):
        images = []
        for part in content if isinstance(content, list) else []:
            if part.get("type") == "image_url":
                image = part.get("image_url", {})
                url = image.get("url", "") if isinstance(image, dict) else image
                if url.startswith("data:") and "," in url:
                    images.append(url.split(",", 1)[1])
        return self.run_turn(text, session_key=session_key, on_delta=on_delta, images=images, system_prompt=system_prompt)

    def steer_with_receipt(self, text, *, session_key, on_applied=None):
        with self.lock:
            active = self.active.get(session_key)
        if not active:
            return False
        result = self.gateway.call("POST", f"/v1/sessions/{quote(active[0], safe='')}/steer",
                                   {"prompt": text, "existing_only": True}, timeout=5)
        receipt = result.get("receipt_id")
        if result.get("steered") and receipt:
            with self.lock:
                self.receipts[receipt] = on_applied
            return True
        return False

    def interrupt(self, *, session_key):
        with self.lock:
            cancelled = self.cancellations.get(session_key)
            if cancelled:
                cancelled.set()
            active = self.active.get(session_key)
        if self.operator is not None and hasattr(self.operator, "interrupt_full_duplex_voice"):
            self.operator.interrupt_full_duplex_voice()
        if active:
            try:
                self.gateway.call("POST", f"/v1/sessions/{quote(active[0], safe='')}/cancel",
                                  {"reason": "Stopped by owner in Jaeger AI"}, timeout=3)
            except (GatewayError, OSError):
                pass

    def clear_session(self, session):
        with self.sessions.lock:
            target = self.sessions.mapping.get(session)
            if target:
                self.gateway.call("DELETE", "/v1/sessions/" + quote(target, safe=""))
                del self.sessions.mapping[session]
                self.sessions.save()

    def context_detail(self, session):
        return {"provider": "JaegerAI Gateway", "session": self.sessions.resolve(session), "usage": self.last_usage}

    def close(self):
        self.closed.set()
