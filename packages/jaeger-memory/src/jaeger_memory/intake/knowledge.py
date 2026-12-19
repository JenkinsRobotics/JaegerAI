"""Knowledge merge: sourced wiki facts plus people identity across sources.

Every fact written to the wiki carries its source link, so an answer can cite the
original item.  Writes go through ``LocalWikiStore.write_page`` and therefore
keep its path/symlink guards and its 2 MiB page cap — when a page would exceed
the cap the fact moves to a ``-2`` part page instead of being dropped.
"""

from __future__ import annotations

import hashlib
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from jaeger_memory.wiki import LocalWikiStore, WIKI_SECTIONS, WikiStoreError

from .redact import scrub_item_text
from .store import IntakeStore

WIKI_SECTIONS_SET = set(WIKI_SECTIONS)
MAX_PAGE_BYTES = 2 * 1024 * 1024
_FACT_RE = re.compile(r"\s+")


class PeopleRegistryView(Protocol):
    """Read-only view of the people registry (``jaeger_droid.people.PeopleRegistry`` fits)."""

    def list_people(self) -> list[dict[str, Any]]: ...


@dataclass
class WikiWrite:
    item_id: str
    wiki_path: str
    fact: str
    fact_hash: str
    skipped: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "item_id": self.item_id,
            "wiki_path": self.wiki_path,
            "fact": self.fact,
            "fact_hash": self.fact_hash,
            "skipped": self.skipped,
        }


@dataclass
class KnowledgeResult:
    writes: list[WikiWrite] = field(default_factory=list)
    identities: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {"writes": [w.as_dict() for w in self.writes], "identities": self.identities}


def fact_hash(fact: str) -> str:
    return hashlib.sha256(_FACT_RE.sub(" ", str(fact or "").strip()).encode("utf-8")).hexdigest()[:32]


def _date_stamp(ts: float) -> str:
    try:
        return time.strftime("%Y-%m-%d", time.gmtime(float(ts)))
    except (OverflowError, OSError, ValueError):  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
        return ""


class KnowledgeWriter:
    """Merges triage knowledge facts into the local wiki, with citations."""

    def __init__(
        self,
        store: IntakeStore,
        wiki: LocalWikiStore,
        *,
        registry: PeopleRegistryView | None = None,
        max_page_bytes: int = MAX_PAGE_BYTES,
    ) -> None:
        self._store = store
        self._wiki = wiki
        self._registry = registry
        self._max_page_bytes = int(max_page_bytes)

    # ------------------------------------------------------------------ identities
    def record_identities(self, item: Mapping[str, Any], triage: Mapping[str, Any] | None = None) -> list[dict[str, Any]]:
        """One row per (handle, kind); the same person keeps one ``person_key`` across sources."""
        out: list[dict[str, Any]] = []
        for person in item.get("people") or []:
            if not isinstance(person, Mapping):
                continue
            handle = str(person.get("handle") or "").strip()
            display = str(person.get("display") or "").strip()
            if not handle or handle in ("me", "owner") or display == "owner":
                continue
            kind = _handle_kind(handle)
            person_key = self._store.upsert_identity(
                handle, kind, display, person_key=(display or handle).lower()
            )
            out.append({"handle": handle.lower(), "kind": kind, "person_key": person_key})
        self._link_registry(out)
        return out

    def _link_registry(self, identities: Sequence[Mapping[str, Any]]) -> None:
        if self._registry is None or not identities:
            return
        try:
            people = self._registry.list_people()
        except Exception:  # noqa: BLE001 - registry is optional enrichment  # health: allow JH001 -- read-only best-effort intake/probe fallback; skip malformed or unavailable local source
            return
        by_name: dict[str, str] = {}
        for person in people:
            if not isinstance(person, Mapping):
                continue
            name = str(person.get("name") or person.get("display") or "").strip().lower()
            pid = str(person.get("person_id") or person.get("id") or "")
            if name and pid:
                by_name[name] = pid
        for identity in identities:
            pid = by_name.get(str(identity["person_key"]).lower())
            if pid:
                self._store.link_registry_person(str(identity["person_key"]), pid)

    # ------------------------------------------------------------------ wiki merge
    def apply(self, item: Mapping[str, Any], triage: Mapping[str, Any]) -> KnowledgeResult:
        result = KnowledgeResult()
        result.identities = self.record_identities(item, triage)
        facts = triage.get("knowledge") if isinstance(triage, Mapping) else None
        if not isinstance(facts, Sequence) or isinstance(facts, (str, bytes)):
            return result
        link = str(item.get("link") or "")
        source = str(item.get("source") or "")
        stamp = _date_stamp(float(item.get("ts") or 0))
        for entry in facts:
            if not isinstance(entry, Mapping):
                continue
            fact = scrub_item_text(str(entry.get("fact") or ""), limit=1000)
            if not fact:
                continue
            subject = scrub_item_text(str(entry.get("subject") or ""), limit=120)
            section = str(entry.get("section") or "notes").strip().lower()
            if section not in WIKI_SECTIONS_SET:
                section = "notes"
            if not subject:
                subject = _first_person_key(item) or source or "intake"
            line = f"- {fact}"
            if link:
                line += f" [{source}]({link})"
            if stamp:
                line += f" ({stamp})"
            result.writes.append(self._write_fact(item, section, subject, line, fact))
        return result

    def _write_fact(self, item: Mapping[str, Any], section: str, subject: str, line: str, fact: str) -> WikiWrite:
        item_id = str(item["item_id"])
        slug = _slug(subject)
        fh = fact_hash(fact)
        path = f"{section}/{slug}.md"
        if self._store.knowledge_written(path, fh):
            return WikiWrite(item_id, path, line, fh, skipped=True)
        page_path, moved = self._append(section, slug, line)
        if page_path != path and self._store.knowledge_written(page_path, fh):
            return WikiWrite(item_id, page_path, line, fh, skipped=True)
        self._store.record_knowledge_write(item_id, page_path, fh)
        return WikiWrite(item_id, page_path, line, fh, skipped=False)

    def _append(self, section: str, slug: str, line: str) -> tuple[str, bool]:
        """Append one fact line, moving to a part page when the page cap would be exceeded."""
        for part in range(1, 40):
            name = slug if part == 1 else f"{slug}-{part}"
            rel = f"{section}/{name}.md"
            try:
                existing = self._wiki.read_page(rel)["content"]
            except WikiStoreError:
                existing = ""
            except FileNotFoundError:
                existing = ""
            except OSError:
                existing = ""
            header = "" if existing else f"# {name}\n"
            candidate = existing + header + line + "\n"
            if len(candidate.encode("utf-8")) <= min(self._max_page_bytes, MAX_PAGE_BYTES - 1024):
                self._wiki.write_page(section=section, name=name, content=candidate)
                return rel, part != 1
            if not existing:
                # A single fact bigger than the page cap is truncated to fit.
                trimmed = line[: max(200, (self._max_page_bytes // 4))]
                self._wiki.write_page(section=section, name=name, content=f"# {name}\n{trimmed}\n")
                return rel, part != 1
        return f"{section}/{slug}.md", False  # pragma: no cover - 40 part pages is the hard stop


def _slug(subject: str) -> str:
    out = re.sub(r"[^a-z0-9]+", "-", str(subject or "").lower()).strip("-")
    return out[:64] or "untitled"


def _handle_kind(handle: str) -> str:
    if "@" in handle:
        return "email"
    if re.fullmatch(r"\+?[\d\s().-]{5,}", handle):
        return "phone"
    return "handle"


def _first_person_key(item: Mapping[str, Any]) -> str:
    for person in item.get("people") or []:
        if isinstance(person, Mapping):
            display = str(person.get("display") or "").strip()
            if display and str(person.get("handle") or "") != "me":
                return display
    return ""


__all__ = [
    "KnowledgeResult",
    "KnowledgeWriter",
    "MAX_PAGE_BYTES",
    "WikiWrite",
    "fact_hash",
]
