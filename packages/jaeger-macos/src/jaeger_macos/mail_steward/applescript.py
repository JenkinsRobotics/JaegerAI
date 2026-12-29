"""Static AppleScript payload for Jaeger bounded Apple Mail subprocess transport."""

from __future__ import annotations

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
