"""Session-scoped owner-only Tailscale Serve for the room monitor."""
import asyncio,json,subprocess,time
from aiohttp import web,ClientSession,ClientTimeout


def permitted(user,owner,method,path,origin,marker,base):
    if not owner or user!=owner:return False
    if method=='GET':return path in ('/','/frame','/stats','/log')
    return method=='POST' and path in ('/mute','/ask','/stop') and origin==base and marker=='1'


async def main():
    state=json.loads(subprocess.check_output(['tailscale','status','--json']))
    me=state['Self'];owner=state['User'][str(me['UserID'])]['LoginName']
    base='https://'+me['DNSName'].rstrip('.')+':8445'
    local='http://127.0.0.1:33429'
    async with ClientSession(trust_env=False,timeout=ClientTimeout(total=40)) as client:
        async def deadline():
            async with client.get(local+'/stats',timeout=ClientTimeout(total=3)) as r:return (await r.json())['end']
        end=await deadline()
        async def handle(req):
            if time.time()>=end or len(req.headers.getall('Tailscale-User-Login',[]))!=1 or not permitted(req.headers.get('Tailscale-User-Login'),owner,req.method,req.path,req.headers.get('Origin'),req.headers.get('X-Room'),base):raise web.HTTPForbidden()
            if req.path!='/' and req.headers.get('Sec-Fetch-Site','none') not in ('same-origin','none'):raise web.HTTPForbidden()
            async with client.request(req.method,local+req.path,data=await req.read(),headers={'X-Room':'1'},allow_redirects=False) as r:
                return web.Response(status=r.status,body=await r.read(),headers={'Content-Type':r.headers['Content-Type'],'Cache-Control':'no-store','Referrer-Policy':'no-referrer','Cross-Origin-Resource-Policy':'same-origin','X-Frame-Options':'DENY','Content-Security-Policy':"default-src 'self'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"})
        server=web.Application(client_max_size=2048);server.router.add_route('*','/{path:.*}',handle)
        runner=web.AppRunner(server,access_log=None,shutdown_timeout=1);await runner.setup()
        await web.TCPSite(runner,'127.0.0.1',33430).start()
        p=await asyncio.create_subprocess_exec('tailscale','serve','--https=8445','--yes','http://127.0.0.1:33430')
        try:
            while time.time()<end and p.returncode is None:
                await asyncio.sleep(3)
                if await deadline()!=end:break
        finally:
            if p.returncode is None:p.terminate();await p.wait()
            await runner.cleanup()

if __name__=='__main__':asyncio.run(main())
