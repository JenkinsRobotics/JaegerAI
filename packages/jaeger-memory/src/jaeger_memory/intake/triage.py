"""Local-only triage: junk rules first, then a free local Ollama model.

Hard rules baked in (spec 4.3):

* the model must be a **local** Ollama model on loopback — any ``:cloud`` tag or
  any non-loopback host is refused before a single byte is sent;
* junk rules run *before* the model, so newsletters never cost a token;
* duplicates are linked by ``content_hash`` and triaged once;
* old history (backfill lane, or anything older than ``action_cutoff_days``) is
  triaged for knowledge/index only — years of old mail must not flood the board;
* if the local model is unreachable the item stays ``pending``; there is **no**
  cloud fallback anywhere in this module.
"""

from __future__ import annotations

import ipaddress
import json
import re
import socket
import time
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol

from .redact import scrub_for_triage, scrub_item_text
from .store import (
    TRIAGE_ACTION,
    TRIAGE_ERROR,
    TRIAGE_JUNK,
    TRIAGE_KNOWLEDGE,
    TRIAGE_PENDING,
    IntakeStore,
)

DEFAULT_MODEL = "qwen3.5:9b"
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 11434
ACTION_KINDS = ("reply", "deadline", "bill", "meeting", "followup", "promise")
#: Upper bound for a model-suggested reply kept as a draft card.
MAX_DRAFT_CHARS = 4000

#: Model-id prefixes of hosted/paid providers.  Anything starting with one of these
#: is refused before any text leaves the machine (see ``assert_local_model``).
HOSTED_PROVIDER_PREFIXES = ("cloud-", "openai/", "anthropic/", "gpt-", "claude-", "gemini-", "grok-")

TRIAGE_PROMPT = """You are Jaeger's local intake triage. Read one redacted item and answer with JSON only.

Item: {item}

Rules:
- label must be exactly one of: action, knowledge, junk.
- "action" only when the owner must do something (reply, deadline, bill, meeting, followup, a promise someone made).
- for "reply", "action.draft" may hold a short suggested reply in the owner's voice; it becomes a draft card for review, so keep it polite and brief.
- "knowledge" for facts about people, projects, decisions or topics.
- "junk" for automated mail, marketing, receipts with no due date.
- Reply with a JSON object, no markdown, no prose:
{{"label": "action|knowledge|junk", "confidence": 0.0,
  "action": {{"kind": "reply|deadline|bill|meeting|followup|promise", "due": null, "summary": "", "draft": ""}},
  "knowledge": [{{"subject": "", "section": "entities|concepts|notes", "fact": ""}}],
  "people": []}}"""


class CloudModelRefused(ValueError):
    """A hosted/cloud model was requested.  Intake never falls back to one."""


class ModelUnavailable(RuntimeError):
    """The local model could not be reached; the item stays pending."""


class LocalModelClient(Protocol):
    """Transport contract for the local model (injectable, so tests never need Ollama)."""

    def generate(self, *, model: str, prompt: str) -> str: ...


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(str(host)).is_loopback
    except ValueError:
        return str(host).strip().lower() in ("localhost", "localhost.localdomain", "::1", "0.0.0.0")


def assert_local_model(model: str, *, host: str = DEFAULT_HOST) -> str:
    """Refuse cloud/hosted models and non-loopback endpoints.  Returns the model id."""
    name = str(model or "").strip()
    if not name:
        raise CloudModelRefused("triage model id is empty")
    lowered = name.lower()
    if lowered.endswith(":cloud") or lowered.endswith("-cloud") or ":cloud-" in lowered:
        raise CloudModelRefused(f"cloud model refused: {name!r}")
    if lowered.startswith(HOSTED_PROVIDER_PREFIXES):
        raise CloudModelRefused(f"hosted model refused: {name!r}")
    if not _is_loopback(host):
        raise CloudModelRefused(f"non-loopback model host refused: {host!r}")
    return name


class OllamaClient:
    """Minimal local Ollama client (``/api/chat``, non-streaming).  Loopback only."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        *,
        timeout: float = 120.0,
        api_key: str = "",
    ) -> None:
        if api_key:
            raise CloudModelRefused("intake never uses API keys")
        assert_local_model("local", host=host)  # validates the endpoint before use
        self.host = host
        self.port = int(port)
        self.timeout = float(timeout)

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    def generate(self, *, model: str, prompt: str) -> str:
        assert_local_model(model, host=self.host)
        payload = {
            "model": model,
            "stream": False,
            "messages": [{"role": "user", "content": prompt}],
            "options": {"temperature": 0, "num_predict": 500},
        }
        body = json.dumps(payload).encode("utf-8")
        try:
            import urllib.request

            req = urllib.request.Request(
                f"{self.base_url}/api/chat",
                data=body,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:  # noqa: S310 - loopback only
                raw = resp.read()
        except Exception as exc:  # noqa: BLE001 - connection refused / timeout / HTTP error
            raise ModelUnavailable(f"local model unreachable: {type(exc).__name__}") from exc
        try:
            data = json.loads(raw.decode("utf-8"))
        except ValueError as exc:
            raise ModelUnavailable("local model returned non-JSON") from exc
        message = data.get("message") or {}
        content = message.get("content") if isinstance(message, Mapping) else ""
        return str(content or data.get("response") or "")


@dataclass
class TriageResult:
    state: str
    model: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    rule: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {"state": self.state, "model": self.model, "rule": self.rule, "payload": self.payload}


@dataclass(frozen=True)
class JunkRule:
    name: str
    predicate: Any


def _norm(item: Mapping[str, Any]) -> str:
    people = " ".join(str(p.get("handle") or "") for p in item.get("people") or [])
    return " ".join(
        str(part or "").lower()
        for part in (item.get("title"), item.get("text"), people)
    )


def _has_due_date(item: Mapping[str, Any]) -> bool:
    return bool(re.search(r"\b(due|deadline|pay by|expires?|overdue)\b", _norm(item)))


JUNK_RULES: tuple[JunkRule, ...] = (
    JunkRule("no_reply_sender", lambda item: bool(re.search(
        r"(no-?reply|donotreply|do-not-reply|mailer-?daemon|notifications@|noreply@|automated@|sysadmin@)",
        " ".join(str(p.get("handle") or "") for p in item.get("people") or []),
        re.I,
    ))),
    JunkRule("newsletter", lambda item: bool(re.search(
        r"(newsletter|unsubscribe|manage (your )?subscriptions?|weekly digest|daily digest|you are receiving this because)",
        _norm(item),
    ))),
    JunkRule("social_notification", lambda item: bool(re.search(
        r"(mentioned you|liked your (post|photo|comment)|started following you|sent you a friend request|tagged you)",
        _norm(item),
    ))),
    JunkRule("automated_receipt", lambda item: bool(re.search(
        r"(receipt|invoice|order confirmation|payment received|statement available|your bill is ready)",
        _norm(item),
    )) and not _has_due_date(item)),
    JunkRule("promo", lambda item: bool(re.search(
        r"(\d{1,2}% off|coupon code|limited time|clearance|free shipping|shop now)",
        _norm(item),
    ))),
)


class TriageEngine:
    """Junk rules → dedupe → local model → triage state.  Never a cloud model."""

    def __init__(
        self,
        store: IntakeStore,
        *,
        model: str = DEFAULT_MODEL,
        client: LocalModelClient | None = None,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        action_cutoff_days: float = 14.0,
        clock: Any = time.time,
    ) -> None:
        self._store = store
        self._model = assert_local_model(model, host=host)
        self._host = host
        self._port = port
        self._client = client
        self._cutoff_days = float(action_cutoff_days)
        self._clock = clock

    # ------------------------------------------------------------------ helpers
    @property
    def model(self) -> str:
        return self._model

    @property
    def action_cutoff_days(self) -> float:
        return self._cutoff_days

    def _client_or_default(self) -> LocalModelClient:
        if self._client is None:
            self._client = OllamaClient(self._host, self._port)
        return self._client

    def junk_rule(self, item: Mapping[str, Any]) -> str:
        for rule in JUNK_RULES:
            try:
                if rule.predicate(item):
                    return rule.name
            except Exception:  # noqa: BLE001 - a rule must never break triage  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
                continue
        return ""

    def _is_old(self, item: Mapping[str, Any]) -> bool:
        ts = float(item.get("ts") or 0)
        if item.get("lane") == "backfill":
            return True
        if ts <= 0:
            return True
        return (float(self._clock()) - ts) / 86_400.0 > self._cutoff_days

    def _duplicate_of(self, item: Mapping[str, Any]) -> dict[str, Any] | None:
        peers = [
            p
            for p in self._store.items_by_hash(str(item.get("content_hash") or ""))
            if p["item_id"] != item["item_id"] and p.get("triage_state") in (TRIAGE_ACTION, TRIAGE_KNOWLEDGE, TRIAGE_JUNK)
        ]
        return peers[0] if peers else None

    # ------------------------------------------------------------------ triage
    def triage_item(self, item: Mapping[str, Any]) -> TriageResult:
        """Triage one item.  Junk and duplicates never reach the model."""
        dup = self._duplicate_of(item)
        if dup is not None:
            result = TriageResult(
                state=str(dup["triage_state"]),
                model=str(dup.get("triage_model") or ""),
                payload={"duplicate_of": dup["item_id"], "dedupe": "content_hash"},
                rule="content_hash_dedupe",
            )
            self._store.mark_triage(item["item_id"], result.state, model=result.model, payload=result.payload)
            return result

        rule = self.junk_rule(item)
        if rule:
            result = TriageResult(state=TRIAGE_JUNK, rule=rule, payload={"rule": rule})
            self._store.mark_triage(item["item_id"], TRIAGE_JUNK, model="rules", payload=result.payload)
            return result

        old = self._is_old(item)
        prompt = TRIAGE_PROMPT.format(item=json.dumps(scrub_for_triage(item), ensure_ascii=False))
        try:
            raw = self._client_or_default().generate(model=self._model, prompt=prompt)
        except CloudModelRefused:
            raise
        except ModelUnavailable as exc:
            return TriageResult(state=TRIAGE_PENDING, payload={"waiting_for": "local_model", "note": str(exc)})

        parsed = _parse_verdict(raw)
        if parsed is None:
            self._store.mark_triage(
                item["item_id"], TRIAGE_ERROR, model=self._model,
                payload={"error": "unparseable_model_output", "raw_len": len(raw)},
            )
            return TriageResult(state=TRIAGE_ERROR, payload={"error": "unparseable_model_output"})

        label = str(parsed.get("label") or TRIAGE_KNOWLEDGE).strip().lower()
        if label not in (TRIAGE_ACTION, TRIAGE_KNOWLEDGE, TRIAGE_JUNK):
            label = TRIAGE_KNOWLEDGE
        payload: dict[str, Any] = {
            "confidence": _confidence(parsed.get("confidence")),
            "knowledge": [k for k in (parsed.get("knowledge") or []) if isinstance(k, Mapping)][:20],
            "people": [p for p in (parsed.get("people") or []) if isinstance(p, (Mapping, str))][:20],
        }
        action = parsed.get("action") if isinstance(parsed.get("action"), Mapping) else {}
        kind = str(action.get("kind") or "").strip().lower()
        if kind in ACTION_KINDS:
            action_payload: dict[str, Any] = {
                "kind": kind,
                "due": action.get("due"),
                "summary": str(action.get("summary") or "")[:400],
            }
            # A suggested reply is kept as draft text only; nothing in intake can send it.
            draft = str(action.get("draft") or action.get("reply") or "").strip()
            if kind == "reply" and draft:
                action_payload["draft"] = scrub_item_text(draft, limit=MAX_DRAFT_CHARS)
            payload["action"] = action_payload
        rule_name = "local_model"
        if label == TRIAGE_ACTION and old:
            payload["suppressed_action"] = payload.pop("action", None)
            payload["reason"] = "history_knowledge_only"
            label = TRIAGE_KNOWLEDGE
            rule_name = "history_cutoff"
        result = TriageResult(state=label, model=self._model, payload=payload, rule=rule_name)
        self._store.mark_triage(item["item_id"], label, model=self._model, payload=payload)
        return result

    def triage_pending(self, limit: int = 50, *, lane: str | None = None) -> list[TriageResult]:
        out: list[TriageResult] = []
        for item in self._store.pending_items(limit, lane=lane):
            out.append(self.triage_item(item))
        return out

    def retry_errors(self, limit: int = 50) -> int:
        """Put ``error`` items back to ``pending`` so the next pass retries them."""
        with self._store._session() as conn:  # noqa: SLF001 - same-package store
            cur = conn.execute(
                "UPDATE items SET triage_state=?, updated_at=? WHERE item_id IN (SELECT item_id FROM items WHERE triage_state=? LIMIT ?)",
                (TRIAGE_PENDING, time.time(), TRIAGE_ERROR, int(limit)),
            )
        return int(cur.rowcount)


def _confidence(value: Any) -> float:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return 0.0


def _parse_verdict(raw: str) -> dict[str, Any] | None:
    text = str(raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except ValueError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        return json.loads(text[start : end + 1])
    except ValueError:  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return None


__all__ = [
    "ACTION_KINDS",
    "HOSTED_PROVIDER_PREFIXES",
    "MAX_DRAFT_CHARS",
    "CloudModelRefused",
    "DEFAULT_HOST",
    "DEFAULT_MODEL",
    "DEFAULT_PORT",
    "JUNK_RULES",
    "LocalModelClient",
    "ModelUnavailable",
    "OllamaClient",
    "TRIAGE_PROMPT",
    "TriageEngine",
    "TriageResult",
    "assert_local_model",
]
