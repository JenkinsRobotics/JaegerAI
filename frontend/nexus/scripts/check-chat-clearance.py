from pathlib import Path
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
 b=p.chromium.launch(); t=b.new_page(); t.set_content(Path('scripts/check-chat-clearance.html').read_text());
 for name in ('index','chat'):t.add_style_tag(content=next(Path('dist/assets').glob(name+'-*.css')).read_text())
 for w,h in [(390,844),(768,1024),(1024,768),(390,440),(1440,900)]:
  t.set_viewport_size(dict(width=w,height=h));print(w,h,t.evaluate('measure()'))
 b.close()
