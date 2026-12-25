"""Browser-only membership management. No credentials, memory or history on reads."""
import asyncio
import html
import secrets
import sqlite3

from aiohttp import web

from .standard_portal import ROLES, derive, validate_account

_HEADERS = {
    'Cache-Control': 'no-store', 'Referrer-Policy': 'same-origin', 'X-Frame-Options': 'DENY',
    'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; "
                               "form-action 'self'; base-uri 'none'",
}


def _roles(selected='standard'):
    options = ''.join(f'<option {"selected" if role == selected else ""}>{role}</option>' for role in sorted(ROLES))
    return f'<label>Role <select name="role">{options}</select></label>'


def _page(rows, owner):
    parts = ['''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Jaeger · Members</title>
<style>body{font:1rem/1.5 system-ui;max-width:42rem;margin:3rem auto;padding:0 1rem;color-scheme:light dark}
form{display:flex;gap:.75rem;align-items:center;flex-wrap:wrap;margin:.75rem 0}button,input,select{font:inherit;
min-height:44px;box-sizing:border-box}button{padding:0 .8rem;cursor:pointer}label{display:grid}section{border-top:1px solid;
padding:1rem 0}b{overflow-wrap:anywhere}</style><main><a href="/">Back to Jaeger</a><h1>Members</h1>
<p>Account changes end existing sessions. Chats and memory stay private.</p>''']
    if owner:
        parts.append('''<h2>Add a member</h2><form method="post"><label>Username
<input name="name" required maxlength="32" autocomplete="off" placeholder="lowercase, 2–32 characters"></label>
<label>Initial password<input type="password" name="password" autocomplete="new-password" required minlength="14"
maxlength="128"></label>''' + _roles() + '<button name="action" value="create">Create account</button></form>')
    for name, role, enabled in rows:
        if role not in ROLES or not owner and role == 'admin':
            continue
        safe = html.escape(name, quote=True)
        action = 'disable' if enabled else 'enable'
        start = f'<form method="post"><input type="hidden" name="name" value="{safe}">'
        parts.append(f'<section><b>{safe}</b> · {role} · {"Enabled" if enabled else "Disabled"}')
        parts.append(start + f'<button name="action" value="{action}">{action.title()}</button></form>')
        if owner:
            parts.append(start + _roles(role) + '<button name="action" value="role">Change role</button></form>')
        parts.append('</section>')
    return web.Response(text=''.join(parts) + '</main></html>', content_type='text/html', headers=_HEADERS)


async def manage(request, members, authorize, reserved):
    def check():
        role = authorize()
        if role not in ('owner', 'admin'):
            raise web.HTTPForbidden()
        return role == 'owner'

    owner = check()
    if request.method == 'GET':
        return _page(members.db.execute('SELECT name, role, enabled FROM members ORDER BY name'), owner)
    if (request.method != 'POST' or request.content_type != 'application/x-www-form-urlencoded'
            or not 0 < (request.content_length or 0) <= 8192):
        raise web.HTTPBadRequest()
    data = await request.post()
    action, name, role = data.get('action'), data.get('name'), data.get('role')
    required = {'create': {'role', 'password'}, 'role': {'role'}, 'enable': set(), 'disable': set()}
    if action not in required or set(data) != {'action', 'name'} | required[action] or len(data) != len(set(data)):
        raise web.HTTPBadRequest()
    if check() != owner or name in reserved() or action in ('role', 'create') and (not owner or role not in ROLES):
        raise web.HTTPForbidden()
    if action == 'create':
        try:
            validate_account(name, data['password'])
        except ValueError:
            raise web.HTTPBadRequest(text='Use a lowercase username (2–32 characters) and a 14–128 character password.') from None
        async with members.lock:
            verifier = await asyncio.to_thread(derive, data['password'], secrets.token_bytes(16))
            if not check() or name in reserved():
                raise web.HTTPForbidden()
            try:
                members.db.execute('INSERT INTO members(name, verifier, role) VALUES(?,?,?)', (name, verifier, role))
            except sqlite3.IntegrityError:
                raise web.HTTPConflict(text='Account already exists.') from None
    elif action == 'role':
        if not members.db.execute("UPDATE members SET role=? WHERE name=? AND role IN ('admin','standard','guest')",
                                  (role, name)).rowcount:
            raise web.HTTPForbidden()
    else:
        result = members.db.execute("""UPDATE members SET enabled=? WHERE name=?
            AND (role IN ('standard','guest') OR (role='admin' AND ?))""", (action == 'enable', name, owner))
        if not result.rowcount:
            raise web.HTTPForbidden()
    raise web.HTTPSeeOther('/web/members', headers=_HEADERS)
