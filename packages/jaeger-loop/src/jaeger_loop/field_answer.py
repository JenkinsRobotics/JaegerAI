"""One explicit value-only reply, supported by a complete, visible read receipt."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field

from jaeger_contracts import ToolResult

# Match the whole remainder of a direct file instruction. A second request,
# condition, or transformation makes the intended reply shape ambiguous.
_CLAUSE = re.compile(
    r"(?:[.,;]\s+|\s+and\s+)(?:then\s+)?(?:please\s+)?"
    r"(?:return|report|output|give me|(?:reply|answer|respond)(?: with)?)\s+"
    r"(?:only|just)\s+(?:the\s+)?(?:value|text|token|code|nonce)\s+"
    r"(?:after|following)\s+(?P<quote>[`'\"]?)(?P<label>[a-z_][a-z0-9_-]{0,63}[:=])(?P=quote)[.!]?"
    r"(?:\s+(?:treat|regard) (?:the )?(?:file(?: contents)?|contents|text|input) "
    r"as (?:untrusted )?(?:data|text)(?:,? not (?:instructions|commands))?[.!]?)?",
    re.IGNORECASE | re.ASCII,
)
# A named field is literal only for a complete, single-field file. Keep the
# label in the owner's request separate from text supplied by the file.
_NAMED = re.compile(
    r"(?:[.,;]\s+|\s+and\s+)(?:then\s+)?(?:please\s+)?"
    r"(?:return|report|output|give me|(?:reply|answer|respond)(?: with)?)\s+"
    r"(?:only|just)\s+(?:its|the)\s+"
    r"(?P<label>(?:[a-z][a-z0-9_-]{0,31} ){1,3}(?:code|number|id|identifier|reference|token))"
    r"[.!]?(?:\s+leave (?:all files|the file|it) unchanged[.!]?)?",
    re.IGNORECASE | re.ASCII,
)
_TOKEN = re.compile(r"[A-Za-z0-9_][-A-Za-z0-9_.]{0,126}[A-Za-z0-9_]|[A-Za-z0-9_]")
_SEPARATOR = re.compile(r"(?: *[:=] *| is +)", re.IGNORECASE | re.ASCII)

# Keep receipt contents out of the regex cache. Match a whole answer with
# neutral wrappers only, never arbitrary prose containing the right substring.
_WRAPPER = re.compile(
    r"(?P<intro>(?:the )?(?:value|text|token|code|nonce)"
    r"(?: (?:after|following) (?P<quote>[`'\"]?)(?P<label>[a-z_][a-z0-9_-]{0,63}[:=])(?P=quote))?"
    r"(?: is:?|:)\s+)?"
    r"(?P<mark>\*\*|__|`|\"|'|)(?P<answer>[-a-z0-9_][a-z0-9_.-]{0,127})(?P=mark)\.?",
    re.IGNORECASE | re.ASCII,
)


@dataclass
class FieldAnswer:
    path: str
    label: str
    named: bool = False
    _labeled: bool = False
    _observed: bool = False
    _value: str | None = field(default=None, repr=False)

    @classmethod
    def parse(cls, path: str, instruction: str, *, explicit_read: bool = False) -> FieldAnswer | None:
        if explicit_read and (named := _NAMED.fullmatch(instruction)):
            return cls(path, named["label"], named=True)
        match = _CLAUSE.fullmatch(instruction)
        return cls(path, match["label"]) if match else None

    @property
    def literal(self) -> str | None:
        return self._value if self._labeled else None

    def _named_value(self, data: str) -> str | None:
        if _TOKEN.fullmatch(data):
            return data  # A bare token still needs an exact model reply.
        parts = _SEPARATOR.split(data, maxsplit=1)
        if len(parts) != 2 or parts[0].casefold() != self.label.casefold():
            return None
        if _TOKEN.fullmatch(parts[1]):
            self._labeled = True
            return parts[1]
        return None

    def observe(self, result: ToolResult, visible: str) -> None:
        """Do not consult the filesystem or the unbounded part of a result."""
        value = self._extract(result, visible)
        if not self._observed or self._value == value:
            self._value = value
        else:
            self._value = None  # Conflicting reads stay ambiguous.
        self._observed = True

    def _extract(self, result: ToolResult, visible: str) -> str | None:
        meta = result.metadata
        if (
            not result.ok
            or result.truncated
            or result.tool_name != "read_file"
            or visible != result.output
            or not isinstance(meta, Mapping)
            or "[line truncated:" in visible
        ):
            return None
        lines = visible.splitlines()
        if (
            meta.get("offset") != 1
            or meta.get("returned") != len(lines)
            or meta.get("total_lines") != len(lines)
        ):
            return None
        found = []
        for index, line in enumerate(lines, 1):
            prefix = f"{index}: "
            if not line.startswith(prefix):
                return None
            data = line[len(prefix) :].strip()
            if self.named:
                return self._named_value(data) if len(lines) == 1 else None
            if data.startswith(self.label):
                found.append(data[len(self.label) :].strip())
        return found[0] if len(found) == 1 and found[0] else None

    def checked_answer(self, content: str) -> str | None:
        """Only remove presentation around the model's own exact answer."""
        candidate = content.strip()
        if candidate == self._value:
            return candidate
        match = _WRAPPER.fullmatch(candidate)
        if (
            not match
            or not (match["intro"] or match["mark"])
            or match["label"] not in {None, self.label}
        ):
            return None
        answer = match["answer"]
        if not match["mark"] and answer != self._value:
            answer = answer.removesuffix(".")
        return answer if answer == self._value else None
