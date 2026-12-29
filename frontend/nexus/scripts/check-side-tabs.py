from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as pw:
    browser = pw.chromium.launch()
    page = browser.new_page()
    page.set_content(Path('scripts/check-chat-clearance.html').read_text())
    for name in ('index', 'chat'):
        page.add_style_tag(content=next(Path('dist/assets').glob(name+'-*.css')).read_text())
    page.evaluate('''() => {
      const root=document.querySelector('#root'), chat=root.firstElementChild;
      root.innerHTML=`<div class="jg-shell" data-sidebar-collapsed="true"><header class="jg-mobile-header">Jaeger</header><main class="jg-main"></main><nav class="jg-mobile-bottom-bar mobile-capsule jg-glass-popover"></nav></div>`;
      document.querySelector('.jg-main').append(chat);
      for(const name of ['Chat','Agents','Work','Research','More'])document.querySelector('nav').innerHTML+=`<button class="jg-mobile-tab"><span>${name}</span></button>`;
    }''')
    for w,h,end in [(466,678,156),(390,644,200),(390,844,0)]:
        page.set_viewport_size(dict(width=w,height=h))
        print(w,h,page.evaluate('''end=>{
          const s=document.querySelector('.jg-shell'); s.dataset.sideStatus=String(end>0);
          s.style.cssText=`--jaeger-status-island-bottom:${end}px;--jaeger-status-trailing:${end?84:0}px;--safe-bottom:24px`;
          const box=q=>document.querySelector(q).getBoundingClientRect();
          const gaps=measure(), nav=box('nav'), main=box('.jg-main'), input=box('.nx-chat-composer');
          if(nav.width<44 || nav.bottom>innerHeight || nav.right>innerWidth || (end ? nav.top<end || nav.left<Math.max(main.right,input.right) || main.right>innerWidth-84 : nav.top<input.bottom)) throw Error(JSON.stringify({nav,main,input}));
          return {gaps,x:nav.x,y:nav.y};
        }''',end))
    browser.close()
