import subprocess as sp,sys,os,base64
from playwright.sync_api import sync_playwright
url=sys.argv[1]
with sync_playwright() as p:
 b=p.webkit.launch();page=b.new_page();page.set_default_timeout(16000)
 res=page.goto(url);print(res.status,page.title());assert res.status==200 and page.title()=='Jaeger · Voice ID'
 assert page.get_by_role('button',name='Record sample').is_visible()
 if '127.0.0.1' in url:
  audio=sp.check_output(['espeak','--stdout','This is a clear voice sample from my personal computer. I am speaking naturally and reading aloud to test local speaker registration.'])
  page.evaluate("""a=>{Object.defineProperty(navigator,'mediaDevices',{value:{getUserMedia:async()=>({getTracks:()=>[{stop(){}}]})}});window.MediaRecorder=class{start(){this.state='recording'}stop(){this.state='inactive';this.ondataavailable({data:new Blob([Uint8Array.from(atob(a),x=>x.charCodeAt(0))])});this.onstop()}}}""",base64.b64encode(audio).decode())
  page.get_by_text('Record sample').click();page.get_by_text('Save voiceprint').click();page.get_by_text('Voice registered',exact=False).wait_for();print('Synthetic registration OK')
 b.close()
