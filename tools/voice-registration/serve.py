import asyncio, json, os, subprocess, sys, tempfile
from pathlib import Path
from aiohttp import web, ClientSession
root = Path(__file__).resolve().parent
sys.path.insert(0,str(root.parents[1]/'packages/jaeger-gateway/src/jaeger_gateway'))
from speaker_gate import verify_voice
lab = sys.argv[1:]==['--test']
port = 39154 if lab else 39155
if lab:
    origin='http://127.0.0.1:39154'
else:
    ts=json.loads(subprocess.check_output(['tailscale','status','--json']))
    owner=ts['User'][str(ts['Self']['UserID'])]['LoginName']
    assert owner
    origin='https://'+ts['Self']['DNSName'].rstrip('.')+':8443'
lock=asyncio.Lock()
def validate(data):
    with tempfile.TemporaryDirectory() as folder:
        wav=Path(folder)/'sample.wav'
        subprocess.run(['ffmpeg','-nostdin','-loglevel','error','-protocol_whitelist','pipe','-i','pipe:0','-t','10','-ac','1','-ar','16000','-c:a','pcm_s16le',str(wav)],input=data,check=True,timeout=12,capture_output=True)
        if wav.stat().st_size<160000:return False
        # Isolate the test reference from the live profile. This worker serializes enrollment.
        old=os.environ.get('JAEGER_STATE_DIR')
        os.environ['JAEGER_STATE_DIR']=folder
        try:
            return verify_voice(wav,True)=='Voice enrolled locally.' and verify_voice(wav,False)==''
        finally:
            if old is None:os.environ.pop('JAEGER_STATE_DIR',None)
            else:os.environ['JAEGER_STATE_DIR']=old
async def handle(req):
    if not lab and req.headers.getall('Tailscale-User-Login',[]) != [owner]:raise web.HTTPForbidden()
    if req.method=='GET':return web.Response(body=(root/'index.html').read_bytes(),content_type='text/html',headers={'Cache-Control':'no-store','Content-Security-Policy':"default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'"})
    if req.method!='POST' or req.headers.get('Origin')!=origin or req.headers.get('X-Voice-ID')!='save':raise web.HTTPForbidden()
    if lock.locked():raise web.HTTPConflict()
    async with lock:
        if not lab and (Path.home()/'.jaeger/droid-speaker.npy').exists():return web.Response(status=409,text='Voice already registered. Existing profile preserved.')
        data=await req.read()
        try:
            if not await asyncio.to_thread(validate,data):raise ValueError()
        except Exception:return web.Response(status=422,text='Could not verify one clear speaker. Try again without background audio.')
        if not lab:
            async with ClientSession() as session:
                async with session.post('http://127.0.0.1:33418/v1/droid/transcribe?enroll=1&speaker_gate=1',data=data,headers={'X-Jaeger':'1'},allow_redirects=False,timeout=30) as resp:
                    if resp.status!=200 or (await resp.json()).get('notice')!='Voice enrolled locally.' or not (Path.home()/'.jaeger/droid-speaker.npy').is_file():return web.Response(status=502,text='Jaeger did not confirm registration.')
        return web.Response(text='Voice registered on the Mac Studio.' if not lab else 'Voice registered in test only.')
app=web.Application(client_max_size=2097152)
app.router.add_route('*','/{rest:.*}',handle)
web.run_app(app,host='127.0.0.1',port=port,access_log=None)
