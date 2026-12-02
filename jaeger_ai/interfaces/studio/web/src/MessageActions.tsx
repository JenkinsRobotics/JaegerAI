import { useState } from "react";
import {Icon} from "./app-shell/AppShell";

export async function copyText(text: string) {
  if (navigator.clipboard?.writeText) {
    try { await navigator.clipboard.writeText(text); return; } catch { /* WKWebView fallback */ }
  }
  const active = document.activeElement as HTMLElement | null;
  const field = document.createElement("textarea");
  field.value = text; field.style.cssText = "position:fixed;left:-10000px;top:0";
  document.body.append(field); field.select();
  try { if (!document.execCommand("copy")) throw new Error("Copy unavailable"); }
  finally { field.remove(); active?.focus(); }
}

export function MessageActions({text,onEdit,onRead}: {text:string;onEdit?:()=>void;onRead?:()=>Promise<unknown>}) {
  const [notice,setNotice]=useState("");
  return <div className="message-actions">
    <button type="button" onClick={()=>{void copyText(text).then(()=>setNotice("Copied"),()=>setNotice("Copy unavailable"));}}><Icon name="copy"/>Copy</button>
    {onEdit && <button type="button" onClick={onEdit} title="Edit and resend in composer"><Icon name="edit"/>Edit</button>}
    {onRead && <button type="button" onClick={()=>{void onRead().then(()=>setNotice("Reading queued"),e=>setNotice(e.message));}}><Icon name="audio"/>Read</button>}
    {notice && <span role="status">{notice}</span>}
  </div>;
}
