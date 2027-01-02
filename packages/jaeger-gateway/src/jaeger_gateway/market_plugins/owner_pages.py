"""Local owner pages for opt-in capture and final channel approval."""

import re

from aiohttp import web

from jaeger_gateway.routes_helpers import owner_local_only

_SHELL = """<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Jaeger · {title}</title>
<style>
body{{margin:0 auto;max-width:640px;padding:8vh 24px;color:#eef1f6;background:#121519;font:16px/1.55 system-ui}}
small{{color:#87dccc;font-weight:650;letter-spacing:.08em}}
h1{{line-height:1.1;margin:12px 0 24px;font-size:clamp(28px,5vw,42px)}}
p,label{{color:#c1c8d1}} button,input,a{{font:inherit;border-radius:9px;padding:10px 15px;display:inline-block;margin:5px 5px 5px 0}}
button,a{{background:#87dccc;color:#0b2221;cursor:pointer;font-weight:600;border:none}}
input,pre{{max-width:100%;box-sizing:border-box;background:#1e232b;border:1px solid #374351;color:white}}
pre{{padding:16px;white-space:pre-wrap;overflow-wrap:anywhere;font-size:14px}}
button:disabled{{opacity:.45;cursor:default}} button[hidden]{{display:none}}
#status{{color:#ffce8a}} hr{{border:0;border-top:1px solid #374351;margin:26px 0}}
</style>
<main><small>JAEGER / LOCAL OWNER</small><h1>{title}</h1>{content}
<p id="status" role="status"></p></main></html>"""

_RECORDER = r"""
<style>
#presenter textarea,#presenter input,#presenter select{display:block;width:100%;box-sizing:border-box;
background:#1e232b;border:1px solid #465462;color:inherit;border-radius:8px;
padding:12px;margin:6px 0 14px;font:inherit}
#presenter textarea{resize:vertical;min-height:108px}
#presenter button{margin-left:0}#demo{color:#87dccc;background:#213337}
#preview{width:100%;border-radius:10px;aspect-ratio:16/9;background:#0b1016}
#receipt{overflow-wrap:anywhere;color:#87dccc}
details{margin-top:24px}summary{cursor:pointer;font-weight:600}
</style>
<section id="presenter">
<p>Turn a script into a narrated 720p draft with a local VRM, gestures and captions. Nothing is uploaded.</p>
<label for="script">Narration</label>
<textarea id="script" rows="4" maxlength="6000" placeholder="Write what your presenter should say…"></textarea>
<label for="model">Presenter</label><select id="model"><option value="">Automatic · local VRM library</option></select>
<button id="render" type="button">Render draft</button>
<button id="demo" type="button">Render robot demo</button>
<p id="receipt" role="status"></p>
<div id="review" hidden>
<video id="preview" controls playsinline preload="metadata"></video>
<button id="download" type="button">Save MP4</button>
</div>
</section>
<script>
(()=>{
 const el=id=>document.getElementById(id), render=el('render'),demo=el('demo'),receipt=el('receipt');
 const root='/v1/plugins/avatar-production/';
 fetch('/v1/avatars/assets',{cache:'no-store',redirect:'error'}).then(r=>r.json()).then(({assets})=>{
   for(const a of assets||[])if(/\.vrm$/i.test(a.name))el('model').add(new Option(a.name,a.sha256));
 }).catch(()=>{receipt.textContent='Could not list models. Check your avatar library.'});
 async function run(example){
   const opts=example?{demo:true}:{script:el('script').value.trim()};
   if(!example&&!opts.script){el('script').focus();receipt.textContent='Enter a script first.';return}
   if(el('model').value)opts.avatar=el('model').value;
   render.disabled=demo.disabled=true;
   receipt.textContent='Rendering locally. Keep this page open to review your draft.';
   try{
     const response=await fetch(root+'tools/render_presenter',{method:'POST',redirect:'error',
       headers:{'Content-Type':'application/json'},body:JSON.stringify({arguments:opts})});
     const result=await response.json(), draft=result.output;
     if(!result.ok||!draft?.ok){receipt.textContent=draft?.hint||result.error||'Check plugin settings.';return}
     const url=root+'drafts/'+encodeURIComponent(draft.file);
     el('preview').src=url;el('download').dataset.file=draft.file;el('review').hidden=false;
     receipt.textContent=draft.avatar+' · '+draft.duration_s+' seconds · Saved in creator-drafts';
   }catch{receipt.textContent='Connection lost. Check creator-drafts before retrying.'}
   finally{render.disabled=demo.disabled=false}
 }
 // A native download can lose the embedded browser's authentication headers.
 // Fetch through this page, then give the browser a local object URL.
 el('download').onclick=async()=>{
   const button=el('download'),file=button.dataset.file;
   if(!file||button.disabled)return;
   button.disabled=true;button.textContent='Preparing MP4…';
   try{
     const response=await fetch(root+'drafts/'+encodeURIComponent(file),{cache:'no-store',redirect:'error'});
     if(!response.ok||!response.headers.get('content-type')?.startsWith('video/mp4'))throw Error();
     const blob=await response.blob();
     if(!blob.size)throw Error();
     const link=document.createElement('a'),url=URL.createObjectURL(blob);
     link.href=url;link.download=file;document.body.append(link);link.click();link.remove();
     setTimeout(()=>URL.revokeObjectURL(url),60000);
   }catch{receipt.textContent='Could not save a copy. Your draft is still in creator-drafts.'}
   finally{button.disabled=false;button.textContent='Save MP4'}
 };
 render.onclick=()=>run(false);demo.onclick=()=>run(true);
})();
</script>
<details><summary>Record a screen and green-screen performance</summary>

<p>Choose the screen and the green-screen avatar window separately. Add your microphone if you want a narration track. Each track stays in your browser until you save it.</p>
<button id="screen">Choose screen</button><button id="avatar">Choose avatar</button>
<button id="mic">Add microphone</button>
<hr><button id="start" disabled>Start recording</button><button id="stop" disabled>Stop</button>
<p>Record up to five minutes per take. Save the tracks in your Jaeger state folder under <code>creator-footage</code>, then ask your agent to composite them.</p>
<div id="clips"></div>
<script>
const $=id=>document.getElementById(id), streams=new Map(), encoders=[];
let timer,closed=false;
function stop(){
  closed=true; clearTimeout(timer);
  for(const recorder of encoders)if(recorder.state!=='inactive')recorder.stop();
  for(const stream of streams.values())for(const track of stream.getTracks())track.stop();
  document.querySelectorAll('button').forEach(btn=>btn.disabled=true);
  $('status').textContent='Capture stopped. Save your tracks before closing this tab.';
}
for(const id of ['screen','avatar','mic']){
  $(id).onclick=async()=>{
    try{
      const stream=id==='mic'?await navigator.mediaDevices.getUserMedia({audio:true}):
        await navigator.mediaDevices.getDisplayMedia({video:{frameRate:24},audio:false});
      if(closed){stream.getTracks().forEach(t=>t.stop());return;}
      stream.getTracks().forEach(t=>t.onended=stop);
      streams.set(id,stream);$(id).disabled=true;$(id).textContent=id+' ready';
      $('start').disabled=!(streams.has('screen')&&streams.has('avatar'));
      $('stop').disabled=false;
      $('status').textContent='Sharing selected sources. Recording has not started.';
    }catch(e){$('status').textContent='Source unavailable. Check browser permissions or choose again.';}
  };
}
$('start').onclick=()=>{
  try{
    document.querySelectorAll('button:not(#stop)').forEach(btn=>btn.disabled=true);
    const take=Date.now();
    for(const [id,stream] of streams){
      const chunks=[];
      const type=id==='mic'?'audio/webm':'video/webm';
      const recorder=new MediaRecorder(stream,{mimeType:type});
      recorder.ondataavailable=e=>chunks.push(e.data);
      recorder.onstop=()=>{
        const blob=new Blob(chunks,{type});if(!blob.size)return;
        const link=document.createElement('a');
        link.href=URL.createObjectURL(blob);link.download=id+'-'+take+'.webm';
        link.textContent='Save '+id;$('clips').append(link);
      };
      recorder.onerror=stop;encoders.push(recorder);
    }
    encoders.forEach(r=>r.start(1000)); timer=setTimeout(stop,300000);
    $('status').textContent='Recording… Stop to save your tracks.';
  }catch(e){stop();$('status').textContent='Recording unavailable. Try a browser with WebM capture support.';}
};
$('stop').onclick=stop; window.addEventListener('pagehide',stop);
const heartbeat=setInterval(async()=>{
  if(closed){clearInterval(heartbeat);return;}
  try{const r=await fetch(location.pathname,{method:'HEAD',cache:'no-store',redirect:'error'});if(!r.ok)stop();}
  catch(e){stop();}
},2000);
</script></details>"""

_REVIEW = """
<p>Connect the channel you intend to use. Then enter the review ID your agent supplied. Check the local video in <code>creator-drafts</code> before confirming.</p>
<button id="connect">Connect YouTube</button>
<hr><label for="key">Review ID</label><br>
<input id="key" maxlength="32" autocomplete="off" spellcheck="false" size="34">
<button id="review">Load review</button>
<pre id="details" hidden></pre>
<button id="confirm" hidden>Confirm upload</button>
<script>
const $=id=>document.getElementById(id);
let review=null,id='';
function clearPlan(){
  review=null;$('details').hidden=true;$('confirm').hidden=true;
}
$('key').oninput=clearPlan;
async function run(action,body){
  $('status').textContent='Working…';
  document.querySelectorAll('button,input').forEach(el=>el.disabled=true);
  try{
    const opts=body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{};
    const r=await fetch('/v1/plugins/youtube-publisher/'+action,opts);
    const data=await r.json();if(!r.ok)throw Error(data.error||'Request failed');
    if(action==='connect')$('status').textContent='Channel connected. Prepare a fresh review.';
    else if(body)$('status').textContent='YouTube received video '+data.video_id+'. Check its status in YouTube Studio.';
    else{
      review=data;$('details').textContent=JSON.stringify(data,null,2);$('details').hidden=false;
      $('confirm').textContent=data.metadata.status.publishAt?'Confirm upload and schedule':'Confirm '+data.metadata.status.privacyStatus+' upload';
      $('confirm').hidden=false;$('status').textContent='Nothing uploaded yet.';
    }
  }catch(e){$('status').textContent=e.message+' Check YouTube Studio before retrying.';}
  finally{document.querySelectorAll('button,input').forEach(el=>el.disabled=false);}
}
$('connect').onclick=()=>{clearPlan();run('connect',{connect:true});};
$('review').onclick=()=>{
  clearPlan();id=$('key').value.trim();
  if(!/^[a-f0-9]{32}$/.test(id)){$('status').textContent='Enter a valid review ID.';return;}
  run('review/'+id);
};
$('confirm').onclick=()=>{
  if(!review||!window.confirm($('confirm').textContent+' for '+review.metadata.snippet.title+'?'))return;
  const plan=review;clearPlan();run('confirm/'+id,{confirm_upload:true,review:plan});
};
</script>"""


def register_owner_pages(app, plugins):
    async def draft(request):
        from .production import media_path

        pack = plugins.service("avatar-production", "workflow")
        if not owner_local_only(request) or not getattr(pack, "host", None):
            raise web.HTTPForbidden()
        filename = request.match_info["file"]
        if not re.fullmatch(r"presenter-[0-9a-f]{32}\.mp4", filename):
            raise web.HTTPNotFound()
        try:
            path = media_path(pack.host.state_dir, "creator-drafts", filename, {".mp4"})
        except ValueError as exc:
            raise web.HTTPNotFound() from exc
        return web.FileResponse(path, headers={"Cache-Control": "private, no-store", "Content-Type": "video/mp4"})

    app.router.add_get("/v1/plugins/avatar-production/drafts/{file}", draft)

    def page(pid, title, content):
        async def render(request):
            if (
                not owner_local_only(request)
                or plugins.service(pid, "workflow") is None
            ):
                raise web.HTTPForbidden()
            return web.Response(
                text=_SHELL.format(title=title, content=content),
                content_type="text/html",
                headers={
                    "Cache-Control": "no-store",
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; media-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                    "Permissions-Policy": "camera=(), microphone=(self), display-capture=(self)",
                },
            )

        return render

    from jaeger_gateway.workflow_catalog import WORKFLOWS

    for pid, title, content in (
        ("avatar-production", "Avatar Production Studio", _RECORDER),
        ("youtube-publisher", "Review an upload", _REVIEW),
    ):
        app.router.add_get(
            f"/v1/plugins/{pid}/{WORKFLOWS[pid].owner_page}", page(pid, title, content)
        )
