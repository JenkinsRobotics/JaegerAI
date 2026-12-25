// Offline smoke test. No dev server or debugging port. Load the actual production module
// inline because browsers disallow module imports across file:// origins.
import { execFileSync } from 'node:child_process';
import { readFileSync, writeFileSync, rmSync, mkdtempSync } from 'node:fs';
import assert from 'node:assert/strict';
import { resolve } from 'node:path';

async function exercise() {
  const q = s => document.querySelector(s);
  const check = (ok, message) => { if (!ok) throw Error(message); };
  const tick = () => new Promise(resolve => setTimeout(resolve, 40));
  function input(selector, value) {
    const el = q(selector);
    Object.getOwnPropertyDescriptor(Object.getPrototypeOf(el), 'value').set.call(el, value);
    el.dispatchEvent(new Event('input', {bubbles:true}));
  }
  const log = [];
  const threads = [{id:'first', title:'First', updated_at:42}, {id:'old', title:'Old', updated_at:12}];
  const history = [{role:'assistant',content:'**Welcome** ![no](https://invalid.invalid/pixel)'}];
  let busy = true;
  let expired = false;
  window.fetch = async (path, init) => {
    const data = JSON.parse(init.body);
    log.push([path,data]);
    if (expired && path === '/chat') return Response.json({}, {status:401});
    switch(path) {
      case '/login': return Response.json({role:'standard',token:'offline'});
      case '/threads': return Response.json({threads});
      case '/state': return Response.json({username:'sample',memory:'notes',history:data.id==='third'?[]:history});
      case '/new': threads.unshift({id:'third',title:'New chat',updated_at:100}); return Response.json({id:'third'});
      case '/chat':
        if (busy) { busy = false; return Response.json({}, {status:429}); }
        return Response.json({history:[{role:'user',content:data.message},{role:'assistant',content:'Reply'}]});
      case '/memory': case '/password': case '/logout': return Response.json({ok:true});
      default: throw Error('Unexpected path: '+path);
    }
  };
  const login = async () => {
    input('[autocomplete=username]', 'sample'); input('[autocomplete=current-password]', 'offline-fixture');
    q('form').requestSubmit(); await tick();
  };
  const rail = async () => {
    if (!q('.nx-rail')) {q('[aria-label="Open chat list"]').click(); await tick();}
    const rect = q('.nx-rail').getBoundingClientRect();
    check(rect.width > 200 && rect.right <= innerWidth, 'rail clipped');
  };
  try {
    await tick(); await login();
    check(q('.nx-chat-markdown strong')?.textContent === 'Welcome', 'missing rendered reply');
    check(!q('img[src^="http"]'), 'model images must not load');
    check(!q('[aria-label="Add files or options"], [aria-label="Switch model"], [aria-label="New agent"]'), 'owner controls');
    await rail();
    q('button[aria-label="Search chats"]').click(); await tick();
    input('[type=search]', 'old'); await tick();
    check(!q('[title="First"]'), 'title search failed');
    q('[title="Old"]').click(); await tick();
    check(log.at(-1)[1].id==='old', 'switch failed');
    await rail(); q('.nx-rail-new-main').click(); await tick();
    check(q('.nx-chat-start') && !q('.nx-chat-row'), 'new chat failed');
    input('.nx-chat-input','test message'); await tick();
    const rect = q('.nx-chat-send').getBoundingClientRect();
    check(rect.width && rect.right<=innerWidth && rect.bottom<=innerHeight,'composer clipped '+JSON.stringify(rect));
    check(getComputedStyle(q('.nx-chat-main')).display==='flex','Nexus CSS missing');
    q('.nx-chat-send').click(); await tick();
    check(q('.nx-chat-input').value==='test message' && q('[role=alert]'), 'lost draft on error');
    q('.nx-chat-input').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',bubbles:true})); await tick();
    check(log.find(([path])=>path==='/chat')[1].id==='third','wrong chat');
    check(q('.nx-chat-user-text')?.textContent==='test message' && q('.nx-chat-markdown')?.textContent==='Reply','send failed');
    q('[aria-label="Account"]').click(); await tick();
    check(q('dialog textarea').value==='notes', 'memory missing');
    input('dialog textarea','update'); q('dialog form').requestSubmit(); await tick();
    check(log.at(-1)[1].memory==='update','memory not saved');
    input('[autocomplete=new-password]','offline-changed'); q('[autocomplete=new-password]').form.requestSubmit(); await tick();
    check(log.at(-1)[0]==='/password' && q('[autocomplete=username]'), 'password signout');
    threads.length = 0;
    await login();
    check(log.filter(([path])=>path==='/new').length===2 && q('.nx-chat-start'),'first login without threads');
    q('[aria-label="Sign out"]').click(); await tick();
    check(log.at(-1)[0]==='/logout' && !q('.nx-chat-input') && q('[autocomplete=username]'), 'logout');
    await login(); expired = true;
    input('.nx-chat-input','expired'); await tick();
    q('.nx-chat-send').click(); await tick();
    check(!q('.nx-chat-input') && q('[autocomplete=username]') && q('[role=status]')?.textContent.includes('expired'),'401 signout');
    check(!localStorage.length && !sessionStorage.length,'persisted data');
    parent.document.body.textContent='PASS '+innerWidth;
  } catch (e) {parent.document.body.textContent='FAILED '+e.message+' after '+log.map(x=>x[0]);}
}

const dir = resolve('dist-standard');
const html = readFileSync(resolve(dir,'standard.html'),'utf8');
const script = html.match(/src="\/(assets\/[^" ]+\.js)"/)[1];
const source = readFileSync(resolve(dir,script),'utf8');
assert.doesNotMatch(source, /\/v1\/|localStorage|sessionStorage|WebSocket|127\.0\.0\.1|localhost:|createAgent|Switch model/);
const stylesheet = html.match(/href="\/(assets\/[^" ]+\.css)"/)[1];
const css = readFileSync(resolve(dir,stylesheet),'utf8').replaceAll('/fonts/', './fonts/');
for (const [,path] of css.matchAll(/url\(["']?(?!#)([^"')]+)/g)) {
  assert.match(path, /^\.\/fonts\//);
  assert.ok(readFileSync(resolve(dir,path)).length);
}
assert.ok(readFileSync(resolve(dir,'jaeger-mark.svg')).length);
const fixture = html.replace(/<link rel="stylesheet"[^>]*>/, () => `<style>${css}</style>`).replace(/<script[^>]+><\/script>/,'').replaceAll('href="/','href="./').replace('</body>', () =>
  `<script type="module">${source.replaceAll('</script','<\\/script')}\n;(${exercise})();</script></body>`);
const chrome = process.env.CHROME || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
const temp = mkdtempSync(resolve('node_modules/.standard-'));
const file = resolve(dir, 'offline-test.html');
try {

  for (const width of [320,768,1024,1440]) {
    // Chrome clamps top-level windows to 500px; srcdoc preserves the requested CSS viewport.
    writeFileSync(file, `<body><iframe width="${width}" height="780" srcdoc="${fixture.replaceAll('&','&amp;').replaceAll('"','&quot;')}"></iframe></body>`);
    const dom = execFileSync(chrome, ['--headless','--no-first-run','--no-default-browser-check','--disable-sync',
      '--disable-background-networking','--disable-component-update','--disable-extensions','--disable-gpu',
      '--host-resolver-rules=MAP * ~NOTFOUND',`--user-data-dir=${temp}`,`--window-size=${width},860`,
      '--virtual-time-budget=4000','--dump-dom',`file://${file}`],
      {encoding:'utf8',stdio:['ignore','pipe','pipe'],timeout:20000,env:{...process.env,TMPDIR:temp}});
    const result = dom.match(/<body[^>]*>(PASS [0-9]+|FAILED [^<]+)/)?.[1];
    assert.equal(result, `PASS ${width}`, result || 'No test result');
    console.log(result);
  }
} finally {rmSync(file,{force:true}); rmSync(temp,{recursive:true,force:true});}
