import { createRequire } from 'node:module'
import { readFileSync } from 'node:fs'
import { strict as assert } from 'node:assert'
const require = createRequire(new URL('../../frontend/web/apps/desktop/package.json',import.meta.url))
const React = require('react')
const {renderToStaticMarkup} = require('react-dom/server')
const src=readFileSync(new URL('./desktop/plugin.js',import.meta.url),'utf8')
const shelf=src.slice(src.indexOf('const id ='),src.indexOf('function Page('))
const cards=Function('h', shelf+'; return backlogRows')(React.createElement)
const rows=['ready','waiting','staged'].map((state,i)=>({state,source:'register',actionable:['ready','staged'].includes(state),title:'Check <title>',criteria:'Review source',id:'A'+i,revision:'a',plan:i===2?{state:'dismissed',revision:'a'}:null}))
const html=renderToStaticMarkup(cards(rows,()=>{},false))
assert.equal((html.match(/<button/g)||[]).length,1)
assert.ok(html.includes('dismissed') && html.includes('waiting') && html.includes('&lt;title&gt;'))
assert.ok(!html.includes('<textarea'))
console.log('Backlog rendered: only eligible unlinked card actionable')
