import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { strict as assert } from 'node:assert'
const require = createRequire(new URL('../../frontend/web/apps/desktop/package.json',import.meta.url))
const React = require('react')
const {renderToStaticMarkup} = require('react-dom/server')
const src=readFileSync(new URL('./desktop/plugin.js',import.meta.url),'utf8')
const shelf=src.slice(src.indexOf('const id ='),src.indexOf('function Page('))
const cards=Function('h', shelf+'; return backlogRows')(React.createElement)
const rev='a'
const rows=[
  {state:'draft',source:'intake',actionable:false,plan:null,title:'Intake <draft>',criteria:'Criteria D',id:'intake_abc',revision:rev},
  {state:'ready',source:'register',actionable:true,plan:null,title:'Ready item',criteria:'Criteria R',id:'R01',revision:rev},
  {state:'waiting',source:'register',actionable:false,plan:null,title:'Waiting item',criteria:'Criteria W',id:'W02',revision:rev},
  {state:'staged',source:'register',actionable:true,plan:{state:'dismissed',revision:rev},title:'Staged item',criteria:'Criteria S',id:'S03',revision:rev},
]
const html=renderToStaticMarkup(cards(rows,()=>{},false))
// Exactly one actionable button: the ready register row. Draft and waiting rows are not buttons.
assert.equal((html.match(/<button/g)||[]).length,1)
assert.ok(html.includes('intake draft') && html.includes('Draft only'))       // draft labeled and unactionable
assert.ok(html.includes('intake_abc') && html.includes('&lt;draft&gt;'))        // draft row rendered, escaped
assert.ok(html.includes('waiting') && html.includes('dismissed'))              // preserved states
assert.ok(html.includes('3 open in the saved Hermes register') && html.includes('1 intake draft'))
assert.ok(!html.includes('<textarea'))
console.log('Backlog rendered: drafts shown sourced and unactionable, only eligible register rows actionable')
