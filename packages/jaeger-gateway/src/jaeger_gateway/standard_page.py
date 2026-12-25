"""Standard chat: keyboard-first, high-contrast ink, slate, fog, chalk and mint.
One focal action per screen, compact account drawer, no dashboard, avatars or motion.
"""
HTML = r"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Jaeger · Private chat</title>
<style>
:root{color-scheme:dark;--ink:#101415;--slate:#1b2224;--line:#425153;--fog:#b6c4c5;--chalk:#f2f7f6;--mint:#93e5c7;font:16px/1.55 system-ui;background:var(--ink);color:var(--chalk)}
*{box-sizing:border-box}body{margin:auto;max-width:840px;padding:0 20px}main{height:100dvh;display:flex;flex-direction:column}header,footer,form{display:flex;align-items:center;gap:12px;flex-wrap:wrap}header{padding:16px 0;border-bottom:1px solid var(--line)}strong{letter-spacing:-.04em;font-size:22px;margin-right:auto}strong:before{content:'◩';color:var(--mint);margin-right:10px}h1{letter-spacing:-.04em;line-height:1.2;margin:0 0 12px}label,small,p{color:var(--fog)}label,input,textarea{display:block;width:100%}input,textarea,button{font:inherit;color:inherit;background:var(--slate);border:1px solid var(--line);border-radius:10px;padding:10px 14px;min-height:44px}textarea{resize:vertical}input, label textarea{margin-top:6px}button{cursor:pointer;font-weight:600}button[type=submit]{background:var(--mint);color:var(--ink);border:none}button:active{opacity:.8}button:disabled{opacity:.6;cursor:wait}:focus-visible{outline:2px solid var(--mint);outline-offset:3px}#login{width:min(100%,360px);margin:auto;gap:20px}#login button{width:100%}#room{display:flex;flex-direction:column;flex:1;min-height:0}#log{flex:1;overflow:auto;overflow-wrap:anywhere;padding:20px 0}article{white-space:pre-wrap;margin-bottom:24px}article b{display:block;font-size:14px;margin-bottom:4px;color:var(--mint)}article.user{background:var(--slate);margin-left:auto;width:fit-content;max-width:90%;border-radius:16px;padding:12px 16px}article.user b{color:var(--fog)}#ask textarea{flex:1;min-width:120px}#status{min-height:32px;margin:4px 0 12px;color:var(--mint)}dialog{width:min(440px,94vw);background:var(--ink);border:1px solid var(--line);border-radius:16px;padding:24px}dialog::backdrop{background:#000a}dialog form{margin:24px 0}[hidden]{display:none!important}
</style><main><header><strong>Jaeger</strong><button hidden id="settings">Account</button><button hidden id="out">Sign out</button></header>
<form id="login"><h1>Sign in to chat</h1><label>Username<input id="name" autocomplete="username" required autocapitalize="none"></label><label>Password<input id="pass" type="password" autocomplete="current-password" required></label><button type="submit">Sign in</button></form>
<section id="room" hidden><div id="log" role="log"></div><form id="ask"><textarea id="msg" rows="2" placeholder="Message Jaeger" aria-label="Message Jaeger" maxlength="4000" required></textarea><button type="submit">Send</button></form></section><div role="status" id="status"></div></main>
<dialog id="panel" aria-label="Account"><header><strong id="who"></strong><button id="close">Close</button></header><form id="notes"><label>What should Jaeger remember?<textarea rows="4" id="memory" maxlength="1600"></textarea></label><button type="submit">Save memory</button></form><form id="change"><label>New password · 14–128 characters<input type="password" autocomplete="new-password" id="newpass" required minlength="14" maxlength="128"></label><button type="submit">Change password and sign out</button></form><small role="status" id="notice"></small></dialog><script src="/page.js"></script></html>"""

JS = r"""
const el=id=>document.getElementById(id);
let token='';
async function call(path,data={}){
 const r=await fetch('/'+path,{method:'POST',credentials:'omit',headers:{'Content-Type':'application/json',Authorization:'Bearer '+token},body:JSON.stringify(data)});
 if(r.status===401 && token){location.reload();throw Error('Sign in again.')}
 if(!r.ok)throw Error(r.status===401?'Check your username and password.':r.status===429?'Busy or too many attempts. Try again later.':'Could not complete the request. Try again.');
 return r.json();
}
function show(rows){
 const log=el('log');log.replaceChildren();
 if(!rows.length){const h=document.createElement('h1');h.textContent='What’s on your mind?';log.append(h,'This chat runs locally. Add preferences in Account.')}
 for(const row of rows){const item=document.createElement('article'),b=document.createElement('b');item.className=row.role;b.textContent=row.role==='user'?'You':'Jaeger';item.append(b,row.content);log.append(item)}
 log.scrollTop=log.scrollHeight;
}
function bind(id,fn){const form=el(id),btn=form.querySelector('button');form.onsubmit=async e=>{
 e.preventDefault();if(btn.disabled)return;btn.disabled=true;const s=el(el('panel').open?'notice':'status');s.textContent=id==='ask'?'Jaeger is thinking…':'Working…';
 try{s.textContent=await fn()||''}catch(err){s.textContent=err.message}finally{btn.disabled=false}
}}
bind('login',async()=>{token=(await call('login',{username:el('name').value.trim(),password:el('pass').value})).token;el('pass').value='';const d=await call('state');el('who').textContent=d.username+' · Standard';el('memory').value=d.memory;el('login').hidden=true;for(const id of ['room','settings','out'])el(id).hidden=false;show(d.history);el('msg').focus()});
bind('ask',async()=>{const m=el('msg'),message=m.value;const d=await call('chat',{message});show(d.history);if(m.value===message)m.value='';m.focus()});
el('msg').onkeydown=e=>{if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();el('ask').requestSubmit()}};
el('settings').onclick=()=>el('panel').showModal();el('close').onclick=()=>el('panel').close();el('panel').onclose=()=>{el('newpass').value='';el('notice').textContent=''};
bind('notes',async()=>{await call('memory',{memory:el('memory').value});return 'Memory saved.'});
bind('change',async()=>{await call('password',{password:el('newpass').value});location.reload()});
el('out').onclick=async()=>{try{await call('logout')}finally{location.reload()}};
"""
