# health: allow JH009 -- Apple Mail subprocess transport with static AppleScript payload; split tracked in docs/ROADMAP.md
"""Bounded, data-passed Apple Mail subprocess transport owned by Jaeger.

Security & safety invariants:
1. ZERO string interpolation into AppleScript: `APPLE_MAIL_SCRIPT` is a static
   constant; all parameters arrive as UTF-8 JSON on subprocess stdin.
2. Exact same-account mailbox identity and unique RFC Message-ID operations.
3. Bounded timeout & ZERO automatic retry (any timeout propagates to UNKNOWN).
4. Honest VIP capability: `supports_vip_status` is True ONLY when a local
   `LocalVIPSource` is configured and freshly loads cleanly; otherwise False.
5. Privacy: reads `all headers of m` only — never message bodies.
6. NOT verified live against Mail.app until owner-approved live read-only check.
"""

from __future__ import annotations

import email.parser
import hashlib
import json
import re
import subprocess
from typing import Any, Callable, Dict, Mapping, Optional, Sequence, Tuple

from .adapter import (
    DuplicateMessageIdError as _CoreDuplicateMessageIdError,
    MailStoreError,
    TCCPermissionError as _CoreTCCPermissionError,
)
from .policy import FORBIDDEN_DELETE_NAMES
from .source_adapter import BackendCapabilities, apple_mid_to_rfc_message_id
from .vip import LocalVIPSource, VIPSnapshot, VIPSourceError, extract_sender_addresses

OSASCRIPT_BIN = "/usr/bin/osascript"
DEFAULT_TIMEOUT_SECONDS = 30.0
MIN_TIMEOUT_SECONDS = 1.0
MAX_TIMEOUT_SECONDS = 120.0
MAX_STDOUT_BYTES = 2 * 1024 * 1024
MAX_MAILBOX_NAME_LEN = 256

_CONTROL_OR_BIDI_RE = re.compile(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
_HEX64_RE = re.compile(r"^[a-f0-9]{64}$")
_TCC_ERR_RE = re.compile(
    r"(-1743|-10004|not authorized to send apple events|"
    r"not permitted to send apple events|privilege violation|"
    r"not allowed assistive access)",
    re.IGNORECASE,
)
_ERR_TOKEN_RE = re.compile(
    r"\b(mail_offline|account_scope|wrong_account|mailbox_not_found|"
    r"ambiguous_mailbox|message_not_found|duplicate_message_id_across_mailboxes|"
    r"duplicate_message_id|already_in_destination|message_flagged|"
    r"message_shifted|move_postcondition_failed|invalid_page_bounds|unsupported_operation)\b"
)


class MailBackendError(MailStoreError):
    """Base error for concrete Apple Mail transport failures."""


class MailBackendProtocolError(MailBackendError):
    """Raised when the subprocess returns malformed, unexpected, or mismatched data."""


class MailBackendTimeoutError(MailBackendError, TimeoutError):
    """Raised when the bounded osascript subprocess exceeds its timeout."""


class TCCPermissionError(_CoreTCCPermissionError, MailBackendError):
    """Raised when macOS TCC denies Automation permission for Mail.app (-1743/-10004)."""


class DuplicateMessageIdError(_CoreDuplicateMessageIdError, MailBackendError):
    """Raised when a unique RFC Message-ID lookup or move matches >1 message."""


class AmbiguousMailboxError(MailBackendError):
    """Raised when a mailbox name resolves to >1 mailbox on the same account."""


APPLE_MAIL_SCRIPT = r"""
use framework "Foundation"
use scripting additions

on appendUniqueBox(boxList, seenNames, cand, acID)
 tell application "Mail"
  try
   if (id of (account of cand) as text) is acID then
    set cName to (name of cand as text)
    set alreadySeen to false
    considering case
     repeat with sName in seenNames
      if (contents of sName) is cName then
       set alreadySeen to true
       exit repeat
      end if
     end repeat
    end considering
    if not alreadySeen then
     set end of boxList to cand
     set end of seenNames to cName
    end if
   end if
  end try
 end tell
 return {boxList, seenNames}
end appendUniqueBox

on getAccountRootBoxes(ac, acID)
 tell application "Mail"
  set rootBoxes to {}
  set seenNames to {}
  repeat with b in (get mailboxes of ac)
   set bRef to contents of b
   set end of rootBoxes to bRef
   set end of seenNames to (name of bRef as text)
  end repeat
  try
   set {rootBoxes, seenNames} to my appendUniqueBox(rootBoxes, seenNames, (inbox of ac), acID)
  end try
  try
   set {rootBoxes, seenNames} to my appendUniqueBox(rootBoxes, seenNames, (mailbox "INBOX" of ac), acID)
  end try
  try
   set {rootBoxes, seenNames} to my appendUniqueBox(rootBoxes, seenNames, (mailbox "Inbox" of ac), acID)
  end try
  return rootBoxes
 end tell
end getAccountRootBoxes

on collectBoxes(mbs, prefix, targetPath, depth, hits)
 if depth > 8 then return hits
 tell application "Mail"
  repeat with b in mbs
   set bRef to contents of b
   set bName to (name of bRef as text)
   if prefix is "" then
    set fullPath to bName
   else
    set fullPath to prefix & "/" & bName
   end if
   considering case
    if fullPath is targetPath then set end of hits to bRef
   end considering
   try
    set childBoxes to (get mailboxes of bRef)
    if (count of childBoxes) > 0 then
     set hits to my collectBoxes(childBoxes, fullPath, targetPath, depth + 1, hits)
    end if
   end try
  end repeat
 end tell
 return hits
end collectBoxes

on collectBoxPaths(mbs, prefix, depth, pathsArr)
 if depth > 8 then return pathsArr
 tell application "Mail"
  repeat with b in mbs
   set bRef to contents of b
   set bName to (name of bRef as text)
   if prefix is "" then
    set fullPath to bName
   else
    set fullPath to prefix & "/" & bName
   end if
   pathsArr's addObject:fullPath
   try
    set childBoxes to (get mailboxes of bRef)
    if (count of childBoxes) > 0 then
     set pathsArr to my collectBoxPaths(childBoxes, fullPath, depth + 1, pathsArr)
    end if
   end try
  end repeat
 end tell
 return pathsArr
end collectBoxPaths

on findBoxes(rootBoxes, boxName)
 return my collectBoxes(rootBoxes, "", boxName, 0, {})
end findBoxes

on getExactBox(rootBoxes, boxName)
 set hits to my findBoxes(rootBoxes, boxName)
 if (count of hits) is 0 then error "mailbox_not_found"
 if (count of hits) is not 1 then error "ambiguous_mailbox"
 return item 1 of hits
end getExactBox

on countOtherBoxes(mbs, skipBox, keyVal, depth, runningTotal)
 if depth > 8 then return runningTotal
 tell application "Mail"
  repeat with b in mbs
   set bRef to contents of b
   if bRef is not skipBox then
    try
     set runningTotal to runningTotal + (count of (get messages of bRef whose message id is keyVal))
    end try
   end if
   try
    set childBoxes to (get mailboxes of bRef)
    if (count of childBoxes) > 0 then
     set runningTotal to my countOtherBoxes(childBoxes, skipBox, keyVal, depth + 1, runningTotal)
    end if
   end try
  end repeat
 end tell
 return runningTotal
end countOtherBoxes

on encodeDict(vals, ks)
 set dictObj to current application's NSDictionary's dictionaryWithObjects:vals forKeys:ks
 set d to current application's NSJSONSerialization's dataWithJSONObject:dictObj options:0 |error|:(missing value)
 return (current application's NSString's alloc()'s initWithData:d encoding:4) as text
end encodeDict

on run
 set rawInput to current application's NSFileHandle's fileHandleWithStandardInput()'s readDataToEndOfFile()
 set vals to (current application's NSJSONSerialization's JSONObjectWithData:rawInput options:0 |error|:(missing value)) as list
 set {opName, acName, acID, srcName, dstName, keyVal, timeoutSec} to vals
 if application "Mail" is not running then error "mail_offline"
 with timeout of (timeoutSec as integer) seconds
  tell application "Mail"
   if opName is "discover_accounts" then
    set acctsArr to current application's NSMutableArray's array()
    repeat with ac in (get accounts)
     set acRef to contents of ac
     set acNameVal to (name of acRef as text)
     set acIDVal to (id of acRef as text)
     set acEnabled to (enabled of acRef) as boolean
     set rootBoxes to my getAccountRootBoxes(acRef, acIDVal)
     set pathsArr to current application's NSMutableArray's array()
     set pathsArr to my collectBoxPaths(rootBoxes, "", 0, pathsArr)
     set acObj to current application's NSDictionary's dictionaryWithObjects:{acNameVal, acIDVal, acEnabled, pathsArr} forKeys:{"name", "id", "enabled", "mailboxes"}
     acctsArr's addObject:acObj
    end repeat
    return my encodeDict({true, acctsArr}, {"ok", "accounts"})
   end if

   set foundAccounts to (get accounts whose name is acName)
   if (count of foundAccounts) is not 1 then error "account_scope"
   set ac to first item of foundAccounts
   considering case
    if not (enabled of ac) or (name of ac) is not acName then error "wrong_account"
    set resolvedAcID to (id of ac as text)
    if acID is not "" then
     if resolvedAcID is not acID then error "wrong_account"
    else if opName is not "list_mailbox_page" then
     error "wrong_account"
    end if
   end considering

   if opName is "sync_account" then
    synchronize with ac
    return my encodeDict({true, true}, {"ok", "synced"})
   end if

   set rootBoxes to my getAccountRootBoxes(ac, resolvedAcID)

   if opName is "verify_mailbox" then
    set hits to my findBoxes(rootBoxes, srcName)
    set hitCount to (count of hits)
    return my encodeDict({true, hitCount, (hitCount is 1)}, {"ok", "count", "verified"})
   end if

   set srcBox to my getExactBox(rootBoxes, srcName)

   if opName is "list_mailbox_page" then
    set pageOffset to (dstName as integer)
    set pageLimit to (keyVal as integer)
    if pageOffset < 0 or pageLimit < 1 or pageLimit > 100 then error "invalid_page_bounds"
    set allMsgs to (get messages of srcBox)
    set totalCount to (count of allMsgs)
    set startIdx to pageOffset + 1
    set endIdx to pageOffset + pageLimit
    if endIdx > totalCount then set endIdx to totalCount
    set rowsArr to current application's NSMutableArray's array()
    if startIdx <= totalCount then
     repeat with idx from startIdx to endIdx
      set m to item idx of allMsgs
      set k to id of m
      set msgKey to message id of m
      set addr to extract address from (sender of m)
      set subj to subject of m
      set rawHdrs to all headers of m as text
      set isRead to (read status of m) as boolean
      set isFlagged to (flagged status of m) as boolean
      set isJunk to (junk mail status of m) as boolean
      if msgKey is missing value then set msgKey to ""
      if addr is missing value then set addr to ""
      if subj is missing value then set subj to ""
      if rawHdrs is missing value then set rawHdrs to ""
      if id of m is not k then error "message_shifted"
      set rowObj to current application's NSDictionary's dictionaryWithObjects:{k, (msgKey as text), (addr as text), (subj as text), isRead, isFlagged, isJunk, rawHdrs} forKeys:{"id", "mid", "sender", "subject", "read", "flagged", "junk", "raw_headers"}
      rowsArr's addObject:rowObj
     end repeat
    end if
    set hasMore to (endIdx < totalCount)
    return my encodeDict({true, totalCount, pageOffset, pageLimit, hasMore, rowsArr}, {"ok", "total_count", "offset", "limit", "has_more", "rows"})
   end if

   if opName is "count_by_message_id" then
    set hits to (get messages of srcBox whose message id is keyVal)
    set boxCount to (count of hits)
    set otherCount to my countOtherBoxes(rootBoxes, srcBox, keyVal, 0, 0)
    return my encodeDict({true, boxCount, otherCount, (boxCount + otherCount)}, {"ok", "count", "other_count", "account_count"})
   end if

   if opName is "fetch_by_message_id" then
    set hits to (get messages of srcBox whose message id is keyVal)
    set hitCount to (count of hits)
    if hitCount is 0 then
     return my encodeDict({true, false, 0, false}, {"ok", "found", "count", "duplicate"})
    end if
    set otherCount to my countOtherBoxes(rootBoxes, srcBox, keyVal, 0, 0)
    if hitCount > 1 or otherCount > 0 then
     return my encodeDict({true, false, (hitCount + otherCount), true, (otherCount > 0)}, {"ok", "found", "count", "duplicate", "duplicate_across_mailboxes"})
    end if
    set m to first item of hits
    set k to id of m
    set msgKey to message id of m
    set addr to extract address from (sender of m)
    set subj to subject of m
    set rawHdrs to all headers of m as text
    set isRead to (read status of m) as boolean
    set isFlagged to (flagged status of m) as boolean
    set isJunk to (junk mail status of m) as boolean
    if msgKey is missing value then set msgKey to ""
    if addr is missing value then set addr to ""
    if subj is missing value then set subj to ""
    if rawHdrs is missing value then set rawHdrs to ""
    if id of m is not k then error "message_shifted"
    set rowObj to current application's NSDictionary's dictionaryWithObjects:{k, (msgKey as text), (addr as text), (subj as text), isRead, isFlagged, isJunk, rawHdrs} forKeys:{"id", "mid", "sender", "subject", "read", "flagged", "junk", "raw_headers"}
    return my encodeDict({true, true, 1, false, rowObj}, {"ok", "found", "count", "duplicate", "row"})
   end if

   if opName is "move_by_message_id" then
    set dstBox to my getExactBox(rootBoxes, dstName)
    set fromHits to (get messages of srcBox whose message id is keyVal)
    set toHits to (get messages of dstBox whose message id is keyVal)
    if (count of fromHits) is 0 then error "message_not_found"
    if (count of fromHits) > 1 then error "duplicate_message_id"
    if (count of toHits) > 0 then error "already_in_destination"
    set otherCount to my countOtherBoxes(rootBoxes, srcBox, keyVal, 0, 0)
    if otherCount > 0 then error "duplicate_message_id_across_mailboxes"
    set m to first item of fromHits
    set k to id of m
    set curMid to (message id of m as text)
    if curMid is not keyVal then error "message_shifted"
    if (flagged status of m) is true then error "message_flagged"
    if (id of m) is not k then error "message_shifted"
    move m to dstBox
    set postSrcCount to (count of (get messages of srcBox whose message id is keyVal))
    set postDstCount to (count of (get messages of dstBox whose message id is keyVal))
    if postSrcCount is not 0 or postDstCount is not 1 then error "move_postcondition_failed"
    return my encodeDict({true, true, postSrcCount, postDstCount}, {"ok", "moved", "source_count_after", "destination_count_after"})
   end if

   if opName is "set_flag_by_message_id" then
    set wantFlag to (dstName is "1")
    set fromHits to (get messages of srcBox whose message id is keyVal)
    if (count of fromHits) is 0 then error "message_not_found"
    if (count of fromHits) > 1 then error "duplicate_message_id"
    set otherCount to my countOtherBoxes(rootBoxes, srcBox, keyVal, 0, 0)
    if otherCount > 0 then error "duplicate_message_id_across_mailboxes"
    set m to first item of fromHits
    set k to id of m
    set curMid to (message id of m as text)
    if curMid is not keyVal then error "message_shifted"
    if (id of m) is not k then error "message_shifted"
    set flagged status of m to wantFlag
    set actualFlag to (flagged status of m) as boolean
    if actualFlag is not wantFlag then error "move_postcondition_failed"
    return my encodeDict({true, true, actualFlag}, {"ok", "tagged", "flagged"})
   end if

   error "unsupported_operation"
  end tell
 end timeout
end run
"""


def _sha256_hex(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def parse_rfc_headers(raw_headers: str) -> Dict[str, str]:
    """Parse a raw RFC 5322 header block into a case-preserving Dict[str, str]."""
    if not isinstance(raw_headers, str):
        raise MailBackendProtocolError("raw_headers must be a string")
    normalized = raw_headers.replace("\r\n", "\n").replace("\r", "\n")
    msg = email.parser.HeaderParser().parsestr(normalized)
    out: Dict[str, str] = {}
    canonical_keys: Dict[str, str] = {}
    for key, val in msg.items():
        if not isinstance(key, str) or not isinstance(val, str):
            continue
        clean_key = key.strip()
        if not clean_key:
            continue
        unfolded = re.sub(r"\n[ \t]+", " ", val).strip()
        low = clean_key.lower()
        if low in canonical_keys:
            existing_key = canonical_keys[low]
            sep = " " if low == "references" else ", "
            out[existing_key] = f"{out[existing_key]}{sep}{unfolded}" if unfolded else out[existing_key]
        else:
            canonical_keys[low] = clean_key
            out[clean_key] = unfolded
    return out


def _validate_mailbox_name(mailbox: Any, *, field_name: str = "mailbox") -> str:
    if not isinstance(mailbox, str):
        raise MailBackendError(f"{field_name} must be a string")
    if not mailbox or not mailbox.strip():
        raise MailBackendError(f"{field_name} must not be empty")
    if len(mailbox) > MAX_MAILBOX_NAME_LEN:
        raise MailBackendError(f"{field_name} exceeds maximum length")
    if _CONTROL_OR_BIDI_RE.search(mailbox):
        raise MailBackendError(f"{field_name} contains forbidden control or bidi characters")
    return mailbox


def _validate_bare_mid(bare_mid: Any) -> Tuple[str, str]:
    if not isinstance(bare_mid, str):
        raise MailBackendError("bare_mid must be a string")
    if not bare_mid or bare_mid != bare_mid.strip():
        raise MailBackendError("bare_mid must be non-empty without surrounding whitespace")
    if _CONTROL_OR_BIDI_RE.search(bare_mid):
        raise MailBackendError("bare_mid contains forbidden control or bidi characters")
    if bare_mid.startswith("<") or bare_mid.endswith(">"):
        raise MailBackendError("bare_mid must be bare local@domain without angle brackets")
    rfc_id = apple_mid_to_rfc_message_id(bare_mid)
    if rfc_id is None:
        raise MailBackendError(f"invalid bare_mid: {bare_mid!r}")
    return bare_mid, rfc_id


SubprocessRunner = Callable[..., subprocess.CompletedProcess[str]]


class AppleMailTransport:
    """Data-passed, bounded AppleScript subprocess transport implementing MailBackendTransport."""

    def __init__(
        self,
        routes: Mapping[str, Mapping[str, Any]],
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        runner: SubprocessRunner = subprocess.run,
        osascript_bin: str = OSASCRIPT_BIN,
        vip_source: Optional[LocalVIPSource] = None,
    ) -> None:
        if (
            type(timeout_seconds) not in (int, float)
            or timeout_seconds < MIN_TIMEOUT_SECONDS
            or timeout_seconds > MAX_TIMEOUT_SECONDS
        ):
            raise ValueError(
                f"timeout_seconds must be between {MIN_TIMEOUT_SECONDS} and {MAX_TIMEOUT_SECONDS}"
            )
        if not isinstance(routes, Mapping) or not routes:
            raise ValueError("routes must be a non-empty mapping")
        if vip_source is not None and not isinstance(vip_source, LocalVIPSource):
            raise TypeError("vip_source must be a LocalVIPSource or None")

        validated_accounts: Dict[str, str] = {}
        for acc_name, entry in routes.items():
            if not isinstance(acc_name, str) or not acc_name.strip() or _CONTROL_OR_BIDI_RE.search(acc_name):
                raise ValueError(f"invalid account name in routes: {acc_name!r}")
            if not isinstance(entry, Mapping):
                raise ValueError(f"route entry for {acc_name!r} must be a mapping")
            uid = entry.get("uid")
            identity = entry.get("identity")
            if not isinstance(uid, str) or not uid or _CONTROL_OR_BIDI_RE.search(uid):
                raise ValueError(f"invalid uid for account {acc_name!r}")
            if not isinstance(identity, str) or not _HEX64_RE.fullmatch(identity):
                raise ValueError(f"invalid identity hash for account {acc_name!r}")
            if _sha256_hex(uid) != identity:
                raise ValueError(f"uid does not match identity hash for account {acc_name!r}")
            validated_accounts[acc_name] = uid

        self._account_uids: Dict[str, str] = validated_accounts
        self._read_only_only: bool = False
        self._timeout_seconds: float = float(timeout_seconds)
        self._script_timeout_seconds: int = max(1, int(self._timeout_seconds) - 2)
        self._runner: SubprocessRunner = runner
        self._osascript_bin: str = osascript_bin
        self._vip_source: Optional[LocalVIPSource] = vip_source
        self._last_rechecked_senders: Dict[Tuple[str, str, str], Tuple[Tuple[str, ...], str]] = {}

    @classmethod
    def for_read_only_accounts(
        cls,
        account_names: Sequence[str],
        *,
        account_uids: Optional[Mapping[str, str]] = None,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        runner: SubprocessRunner = subprocess.run,
        osascript_bin: str = OSASCRIPT_BIN,
        vip_source: Optional[LocalVIPSource] = None,
    ) -> "AppleMailTransport":
        """Construct a strictly read-only transport scoped to explicit account names.

        Move and sync operations are hard-disabled on the returned instance.
        """
        if (
            type(timeout_seconds) not in (int, float)
            or timeout_seconds < MIN_TIMEOUT_SECONDS
            or timeout_seconds > MAX_TIMEOUT_SECONDS
        ):
            raise ValueError(
                f"timeout_seconds must be between {MIN_TIMEOUT_SECONDS} and {MAX_TIMEOUT_SECONDS}"
            )
        if vip_source is not None and not isinstance(vip_source, LocalVIPSource):
            raise TypeError("vip_source must be a LocalVIPSource or None")
        if not account_names:
            raise ValueError("account_names must be non-empty")

        validated: Dict[str, str] = {}
        for acc_name in account_names:
            if not isinstance(acc_name, str) or not acc_name.strip() or _CONTROL_OR_BIDI_RE.search(acc_name):
                raise ValueError(f"invalid account name: {acc_name!r}")
            uid_val = ""
            if account_uids is not None and acc_name in account_uids:
                raw_uid = account_uids[acc_name]
                if not isinstance(raw_uid, str) or _CONTROL_OR_BIDI_RE.search(raw_uid):
                    raise ValueError(f"invalid uid for account {acc_name!r}")
                uid_val = raw_uid.strip()
            validated[acc_name.strip()] = uid_val

        inst = cls.__new__(cls)
        inst._account_uids = validated
        inst._read_only_only = True
        inst._timeout_seconds = float(timeout_seconds)
        inst._script_timeout_seconds = max(1, int(inst._timeout_seconds) - 2)
        inst._runner = runner
        inst._osascript_bin = osascript_bin
        inst._vip_source = vip_source
        inst._last_rechecked_senders = {}
        return inst

    def capabilities(self) -> BackendCapabilities:
        vip_available = self._vip_source.is_available() if self._vip_source is not None else False
        return BackendCapabilities(
            supports_full_headers=True,
            supports_vip_status=vip_available,
            supports_fresh_lookup_by_mid=True,
            supports_count_by_mid=True,
            supports_account_sync=not self._read_only_only,
            supports_same_account_filing_move=not self._read_only_only,
            supports_same_account_trash_move=not self._read_only_only,
            supports_mailbox_verify=True,
            supports_flag_tag=not self._read_only_only,
        )

    def _require_account_uid(self, account_id: str) -> str:
        if not isinstance(account_id, str) or account_id not in self._account_uids:
            raise MailBackendError(f"unverified or unknown account: {account_id!r}")
        return self._account_uids[account_id]

    @classmethod
    def _run_script(
        cls,
        op: str,
        payload: Sequence[Any],
        *,
        timeout_seconds: float,
        runner: SubprocessRunner,
        osascript_bin: str,
    ) -> Dict[str, Any]:
        cmd: Sequence[str] = [osascript_bin, "-e", APPLE_MAIL_SCRIPT]
        stdin_json = json.dumps(list(payload), ensure_ascii=False)

        try:
            proc = runner(
                cmd,
                input=stdin_json,
                capture_output=True,
                text=True,
                timeout=timeout_seconds,
            )
        except subprocess.TimeoutExpired as exc:
            raise MailBackendTimeoutError(
                f"apple_mail {op} timed out after {timeout_seconds}s"
            ) from exc

        if proc.returncode != 0:
            stderr_text = proc.stderr if isinstance(proc.stderr, str) else ""
            if _TCC_ERR_RE.search(stderr_text):
                raise TCCPermissionError(
                    f"apple_mail {op} failed: TCC automation permission denied for Mail.app"
                )
            match = _ERR_TOKEN_RE.search(stderr_text)
            token = match.group(1) if match else f"exit_{proc.returncode}"
            if token in ("duplicate_message_id", "duplicate_message_id_across_mailboxes"):
                raise DuplicateMessageIdError(f"{op} failed: {token}")
            if token == "ambiguous_mailbox":
                raise AmbiguousMailboxError(f"{op} failed: ambiguous mailbox identity")
            raise MailBackendError(f"apple_mail {op} failed ({token})")

        stdout_text = proc.stdout if isinstance(proc.stdout, str) else ""
        if not stdout_text.strip():
            raise MailBackendProtocolError(f"apple_mail {op} returned empty stdout")
        if len(stdout_text.encode("utf-8")) > MAX_STDOUT_BYTES:
            raise MailBackendProtocolError(f"apple_mail {op} stdout exceeded {MAX_STDOUT_BYTES} bytes")

        try:
            data = json.loads(stdout_text)
        except json.JSONDecodeError as exc:
            raise MailBackendProtocolError(f"apple_mail {op} returned invalid JSON") from exc

        if not isinstance(data, dict) or data.get("ok") is not True:
            raise MailBackendProtocolError(f"apple_mail {op} returned non-ok payload")
        return data

    @classmethod
    def discover_accounts(
        cls,
        *,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        runner: SubprocessRunner = subprocess.run,
        osascript_bin: str = OSASCRIPT_BIN,
    ) -> list[Dict[str, Any]]:
        """Discover connected Apple Mail accounts and exact account identities (read-only)."""
        if (
            type(timeout_seconds) not in (int, float)
            or timeout_seconds < MIN_TIMEOUT_SECONDS
            or timeout_seconds > MAX_TIMEOUT_SECONDS
        ):
            raise ValueError(
                f"timeout_seconds must be between {MIN_TIMEOUT_SECONDS} and {MAX_TIMEOUT_SECONDS}"
            )
        script_timeout = max(1, int(float(timeout_seconds)) - 2)
        data = cls._run_script(
            "discover_accounts",
            ["discover_accounts", "", "", "", "", "", script_timeout],
            timeout_seconds=float(timeout_seconds),
            runner=runner,
            osascript_bin=osascript_bin,
        )
        raw_accounts = data.get("accounts")
        if not isinstance(raw_accounts, list):
            raise MailBackendProtocolError("discover_accounts returned invalid accounts list")

        seen_names: set[str] = set()
        seen_uids: set[str] = set()
        out: list[Dict[str, Any]] = []
        for item in raw_accounts:
            if not isinstance(item, dict):
                raise MailBackendProtocolError("discover_accounts entry must be an object")
            name = item.get("name")
            uid = item.get("id")
            enabled = item.get("enabled")
            raw_mbs = item.get("mailboxes")
            if not isinstance(name, str) or not name.strip() or _CONTROL_OR_BIDI_RE.search(name):
                raise MailBackendProtocolError("discover_accounts returned invalid account name")
            if not isinstance(uid, str) or not uid.strip() or _CONTROL_OR_BIDI_RE.search(uid):
                raise MailBackendProtocolError(f"discover_accounts returned invalid uid for {name!r}")
            if type(enabled) is not bool:
                raise MailBackendProtocolError(f"discover_accounts returned non-bool enabled for {name!r}")
            if not isinstance(raw_mbs, list):
                raise MailBackendProtocolError(f"discover_accounts returned invalid mailboxes for {name!r}")
            if name in seen_names or uid in seen_uids:
                raise MailBackendProtocolError(f"discover_accounts returned duplicate account {name!r}")
            seen_names.add(name)
            seen_uids.add(uid)

            mailboxes: list[str] = []
            seen_mb: set[str] = set()
            for mb in raw_mbs:
                if not isinstance(mb, str) or not mb.strip() or _CONTROL_OR_BIDI_RE.search(mb):
                    raise MailBackendProtocolError(f"discover_accounts returned invalid mailbox for {name!r}")
                if mb not in seen_mb:
                    seen_mb.add(mb)
                    mailboxes.append(mb)

            out.append(
                {
                    "account_id": name,
                    "account_uid": uid,
                    "account_identity": _sha256_hex(uid),
                    "enabled": enabled,
                    "mailboxes": mailboxes,
                }
            )
        return out

    def _invoke(
        self,
        op: str,
        *,
        account_id: str,
        source_mailbox: str = "",
        destination_mailbox: str = "",
        bare_mid: str = "",
    ) -> Dict[str, Any]:
        account_uid = self._require_account_uid(account_id)
        payload = [
            op,
            account_id,
            account_uid,
            source_mailbox,
            destination_mailbox,
            bare_mid,
            self._script_timeout_seconds,
        ]
        return self._run_script(
            op,
            payload,
            timeout_seconds=self._timeout_seconds,
            runner=self._runner,
            osascript_bin=self._osascript_bin,
        )

    def verify_mailbox(self, account_id: str, mailbox: str) -> bool:
        clean_mb = _validate_mailbox_name(mailbox)
        data = self._invoke("verify_mailbox", account_id=account_id, source_mailbox=clean_mb)
        count = data.get("count")
        verified = data.get("verified")
        if type(count) is not int or count < 0 or type(verified) is not bool:
            raise MailBackendProtocolError("verify_mailbox returned invalid count/verified fields")
        return verified is True and count == 1

    def fetch_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        bare_mid: str,
    ) -> Optional[Mapping[str, Any]]:
        clean_mb = _validate_mailbox_name(mailbox)
        clean_mid, expected_rfc_id = _validate_bare_mid(bare_mid)

        vip_snapshot: Optional[VIPSnapshot] = (
            self._vip_source.load_fresh() if self._vip_source is not None else None
        )

        data = self._invoke(
            "fetch_by_message_id",
            account_id=account_id,
            source_mailbox=clean_mb,
            bare_mid=clean_mid,
        )

        count = data.get("count")
        found = data.get("found")
        duplicate = data.get("duplicate", False)
        if type(count) is not int or count < 0 or type(found) is not bool or type(duplicate) is not bool:
            raise MailBackendProtocolError("fetch_by_message_id returned invalid envelope")

        if duplicate or count > 1:
            raise DuplicateMessageIdError(
                f"duplicate RFC Message-ID in {account_id!r}/{clean_mb!r}: count={count}"
            )
        if not found or count == 0:
            return None

        raw_row = data.get("row")
        if not isinstance(raw_row, dict):
            raise MailBackendProtocolError("fetch_by_message_id missing row object")

        row_id = raw_row.get("id")
        row_mid = raw_row.get("mid")
        sender = raw_row.get("sender")
        subject = raw_row.get("subject")
        read = raw_row.get("read")
        flagged = raw_row.get("flagged")
        junk = raw_row.get("junk")
        raw_headers = raw_row.get("raw_headers")

        if type(row_id) is not int or row_id <= 0:
            raise MailBackendProtocolError("row.id must be positive int")
        if not isinstance(row_mid, str) or apple_mid_to_rfc_message_id(row_mid) != expected_rfc_id:
            raise MailBackendProtocolError("returned row.mid does not match requested bare_mid")
        if not isinstance(sender, str) or not sender.strip():
            raise MailBackendProtocolError("row.sender must be non-empty string")
        if not isinstance(subject, str):
            raise MailBackendProtocolError("row.subject must be string")
        if type(read) is not bool or type(flagged) is not bool or type(junk) is not bool:
            raise MailBackendProtocolError("row boolean flags must be bool")
        if not isinstance(raw_headers, str):
            raise MailBackendProtocolError("row.raw_headers must be string")

        headers = parse_rfc_headers(raw_headers)
        result: Dict[str, Any] = {
            "id": row_id,
            "mid": row_mid.strip(),
            "sender": sender.strip(),
            "subject": subject,
            "read": read,
            "flagged": flagged,
            "junk": junk,
            "headers": headers,
        }

        if vip_snapshot is not None:
            from_hdr = next((v for k, v in headers.items() if k.lower() == "from"), None)
            sender_addrs = extract_sender_addresses(sender, from_header=from_hdr)
            if sender_addrs:
                result["is_vip"] = any(vip_snapshot.contains_address(addr) for addr in sender_addrs)
                if len(self._last_rechecked_senders) >= 1024:
                    self._last_rechecked_senders.pop(next(iter(self._last_rechecked_senders)))
                self._last_rechecked_senders[(account_id, clean_mb, clean_mid.lower())] = (
                    sender_addrs,
                    vip_snapshot.content_sha256,
                )

        return result

    def list_mailbox_page(
        self,
        account_id: str,
        mailbox: str,
        *,
        offset: int = 0,
        limit: int = 25,
        vip_snapshot: Optional[VIPSnapshot] = None,
    ) -> Dict[str, Any]:
        """Fetch one bounded, read-only page of header-only message rows from a single mailbox."""
        clean_mb = _validate_mailbox_name(mailbox)
        if type(offset) is not int or offset < 0:
            raise MailBackendError("offset must be a non-negative integer")
        if type(limit) is not int or limit < 1 or limit > 100:
            raise MailBackendError("limit must be an integer between 1 and 100")

        active_vip: Optional[VIPSnapshot] = vip_snapshot
        if active_vip is None and self._vip_source is not None:
            try:
                active_vip = self._vip_source.load_fresh()
            except VIPSourceError:
                active_vip = None

        data = self._invoke(
            "list_mailbox_page",
            account_id=account_id,
            source_mailbox=clean_mb,
            destination_mailbox=str(offset),
            bare_mid=str(limit),
        )

        total_count = data.get("total_count")
        has_more = data.get("has_more")
        raw_rows = data.get("rows")
        if (
            type(total_count) is not int
            or total_count < 0
            or type(has_more) is not bool
            or not isinstance(raw_rows, list)
        ):
            raise MailBackendProtocolError("list_mailbox_page returned invalid envelope")
        if len(raw_rows) > limit:
            raise MailBackendProtocolError(
                f"list_mailbox_page returned {len(raw_rows)} rows exceeding limit={limit}"
            )

        parsed_rows: list[Dict[str, Any]] = []
        for raw_row in raw_rows:
            if not isinstance(raw_row, dict):
                raise MailBackendProtocolError("list_mailbox_page row must be an object")
            row_id = raw_row.get("id")
            row_mid = raw_row.get("mid")
            sender = raw_row.get("sender")
            subject = raw_row.get("subject")
            read = raw_row.get("read")
            flagged = raw_row.get("flagged")
            junk = raw_row.get("junk")
            raw_headers = raw_row.get("raw_headers")

            if type(row_id) is not int or row_id <= 0:
                raise MailBackendProtocolError("row.id must be positive int")
            if not isinstance(row_mid, str):
                raise MailBackendProtocolError("row.mid must be string")
            if not isinstance(sender, str):
                raise MailBackendProtocolError("row.sender must be string")
            if not isinstance(subject, str):
                raise MailBackendProtocolError("row.subject must be string")
            if type(read) is not bool or type(flagged) is not bool or type(junk) is not bool:
                raise MailBackendProtocolError("row boolean flags must be bool")
            if not isinstance(raw_headers, str):
                raise MailBackendProtocolError("row.raw_headers must be string")

            headers = parse_rfc_headers(raw_headers)
            row_dict: Dict[str, Any] = {
                "id": row_id,
                "mid": row_mid.strip(),
                "sender": sender.strip(),
                "subject": subject,
                "read": read,
                "flagged": flagged,
                "junk": junk,
                "headers": headers,
            }
            if active_vip is not None:
                from_hdr = next((v for k, v in headers.items() if k.lower() == "from"), None)
                sender_addrs = extract_sender_addresses(sender, from_header=from_hdr)
                if sender_addrs:
                    row_dict["is_vip"] = any(active_vip.contains_address(addr) for addr in sender_addrs)
            parsed_rows.append(row_dict)

        return {
            "total_count": total_count,
            "offset": offset,
            "limit": limit,
            "has_more": has_more,
            "vip_verified": active_vip is not None,
            "rows": parsed_rows,
        }

    def move_by_message_id(
        self,
        account_id: str,
        source_mailbox: str,
        destination_mailbox: str,
        bare_mid: str,
    ) -> None:
        if self._read_only_only:
            raise MailBackendError("move_by_message_id is forbidden on read-only transport")
        clean_src = _validate_mailbox_name(source_mailbox, field_name="source_mailbox")
        clean_dst = _validate_mailbox_name(destination_mailbox, field_name="destination_mailbox")
        clean_mid, _ = _validate_bare_mid(bare_mid)

        if clean_src == clean_dst:
            raise MailBackendError("source_mailbox and destination_mailbox must differ")
        if clean_dst.strip().lower() in FORBIDDEN_DELETE_NAMES:
            raise MailBackendError(f"forbidden delete destination: {clean_dst!r}")

        if self._vip_source is not None:
            fresh_vip = self._vip_source.load_fresh()
            recheck_info = self._last_rechecked_senders.pop(
                (account_id, clean_src, clean_mid.lower()),
                None,
            )
            if recheck_info is not None:
                sender_addrs, prev_sha256 = recheck_info
                if any(fresh_vip.contains_address(addr) for addr in sender_addrs):
                    raise VIPSourceError("sender became VIP immediately before move; move aborted")
                if fresh_vip.content_sha256 != prev_sha256:
                    raise VIPSourceError("VIP source changed after pre-move recheck; move aborted")

        data = self._invoke(
            "move_by_message_id",
            account_id=account_id,
            source_mailbox=clean_src,
            destination_mailbox=clean_dst,
            bare_mid=clean_mid,
        )
        if data.get("moved") is not True:
            raise MailBackendProtocolError("move_by_message_id did not confirm moved=true")
        src_after = data.get("source_count_after")
        dst_after = data.get("destination_count_after")
        if type(src_after) is not int or type(dst_after) is not int or src_after != 0 or dst_after != 1:
            raise MailBackendProtocolError(
                f"move_by_message_id failed postcondition: source_count_after={src_after!r}, "
                f"destination_count_after={dst_after!r}"
            )

    def sync_account(self, account_id: str) -> None:
        if self._read_only_only:
            raise MailBackendError("sync_account is forbidden on read-only transport")
        data = self._invoke("sync_account", account_id=account_id)
        if data.get("synced") is not True:
            raise MailBackendProtocolError("sync_account did not confirm synced=true")

    def set_flag_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        bare_mid: str,
        flagged: bool,
    ) -> None:
        if self._read_only_only:
            raise MailBackendError("set_flag_by_message_id is forbidden on read-only transport")
        clean_mb = _validate_mailbox_name(mailbox, field_name="mailbox")
        clean_mid, _ = _validate_bare_mid(bare_mid)
        if self._vip_source is not None:
            fresh_vip = self._vip_source.load_fresh()
            recheck_info = self._last_rechecked_senders.pop(
                (account_id, clean_mb, clean_mid.lower()),
                None,
            )
            if recheck_info is not None:
                sender_addrs, prev_sha256 = recheck_info
                if any(fresh_vip.contains_address(addr) for addr in sender_addrs):
                    raise VIPSourceError("sender became VIP immediately before tag; tag aborted")
                if fresh_vip.content_sha256 != prev_sha256:
                    raise VIPSourceError("VIP source changed after pre-tag recheck; tag aborted")

        data = self._invoke(
            "set_flag_by_message_id",
            account_id=account_id,
            source_mailbox=clean_mb,
            destination_mailbox="1" if flagged else "0",
            bare_mid=clean_mid,
        )
        if data.get("tagged") is not True or data.get("flagged") is not bool(flagged):
            raise MailBackendProtocolError("set_flag_by_message_id did not confirm expected flag state")

    def count_by_message_id_details(
        self,
        account_id: str,
        mailbox: str,
        bare_mid: str,
    ) -> Tuple[int, int, int]:
        clean_mb = _validate_mailbox_name(mailbox)
        clean_mid, _ = _validate_bare_mid(bare_mid)
        data = self._invoke(
            "count_by_message_id",
            account_id=account_id,
            source_mailbox=clean_mb,
            bare_mid=clean_mid,
        )
        count = data.get("count")
        other_count = data.get("other_count")
        account_count = data.get("account_count")
        if (
            type(count) is not int
            or count < 0
            or type(other_count) is not int
            or other_count < 0
            or type(account_count) is not int
            or account_count < 0
            or account_count != count + other_count
        ):
            raise MailBackendProtocolError(
                f"count_by_message_id returned invalid counts: "
                f"count={count!r}, other_count={other_count!r}, account_count={account_count!r}"
            )
        return count, other_count, account_count

    def count_by_message_id(
        self,
        account_id: str,
        mailbox: str,
        bare_mid: str,
    ) -> int:
        count, _other_count, _account_count = self.count_by_message_id_details(
            account_id, mailbox, bare_mid
        )
        return count
