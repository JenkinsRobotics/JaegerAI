"""A small server-rendered login document. No JavaScript or application data."""


def login_page(target: str, configured: bool, error: str) -> str:
    form = f"""
      <p>Sign in to open your workspace.</p>
      <form method="post" action="/web/login">
        <input type="hidden" name="next" value="{target}">
        <label>Username<input name="username" autocomplete="username" maxlength="100" required autofocus></label>
        <label>Password<input name="password" type="password" autocomplete="current-password" maxlength="256" required></label>
        <div role="alert">{error}</div>
        <button>Sign in</button>
      </form>""" if configured else """
      <p>Set up your web login on the computer running Jaeger. In the Jaeger project folder, run</p>
      <pre>./jaeger web-password</pre>
      <p>Return here when your username and password are ready.</p>
      <a href="">Check again</a>"""
    return """<!doctype html>
<html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="theme-color" content="#0e0e1b"><title>Sign in · Jaeger AI</title>
<style>
* {box-sizing:border-box}
body {margin:0;display:grid;place-items:center;min-height:100dvh;padding: max(22px,env(safe-area-inset-top)) 20px max(22px,env(safe-area-inset-bottom));background:#0e0e1b;color:#f4f4f7;font:1rem/1.5 system-ui,sans-serif;color-scheme:dark}
main {width:min(100%,22rem);min-width:0}
header {display:flex;align-items:center;gap:10px;font-weight:600}
svg {width:28px;height:28px}
h1 {font-size:2rem;letter-spacing:-.04em;margin:1.5rem 0 0}
p {color:#b7b7c8;margin:.45rem 0 1.5rem}
label {display:block;margin-top:1rem;font-size:.9rem;font-weight:500}
input,button,a,pre {width:100%;display:block;min-height:46px;margin-top:.4rem;padding:10px 14px;background:#191928;border:1px solid #424253;border-radius:10px;color:inherit;font:1rem system-ui}
pre {font: .94rem monospace;white-space:pre-wrap;overflow-wrap:anywhere}
button,a {margin-top:1.5rem;color:#151521;background:#f4f4f7;cursor:pointer;text-align:center;font-weight:600;text-decoration:none}
button:hover,a:hover {background:#dddde8}
:focus-visible {outline:2px solid #999aff;outline-offset:3px}
[role=alert]:not(:empty) {color:#ffabab;margin-top:1rem}
</style></head><body><main>
<header><svg viewBox="0 0 512 512" aria-hidden="true"><path d="M256 84 400 140v108c0 92-62 156-144 180-82-24-144-88-144-180V140z" fill="#d63a3a"/><path d="M290 176v128c0 40-26 62-62 62-22 0-40-8-52-22l22-26c8 8 18 14 30 14 16 0 24-10 24-30V176z" fill="#fff"/></svg>Jaeger AI</header>
<h1>Sign in</h1>""" + form + "</main></body></html>"
