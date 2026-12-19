import {createRequire} from 'node:module'
import {readFileSync} from 'node:fs'
import assert from 'node:assert/strict'
const req=createRequire(new URL('../../frontend/web/apps/desktop/package.json',import.meta.url))
const R=req('react'), render=req('react-dom/server').renderToStaticMarkup
const src=readFileSync(process.argv[2]||new URL('./desktop/plugin.js',import.meta.url),'utf8')
const build=Function('h','useState','useRef','useEffect','useQuery',src.slice(src.indexOf('const id ='),src.indexOf('const identity='))+';return Page')
const tasks=[{mode:'chat',brief:'private message',id:'c',state:'replied',created:1},{mode:'assign',id:'a',brief:'Check the retry',result:'<unsafe>',state:'changes',created:3,evidence:'Counterexample exists'}, {mode:'inbox',id:'b',brief:'peer.ask',result:'Can you verify?',state:'reply_required',created:4}]
function page(mode,data={online:true,tasks},sid='sid'){
 const Page=build(R.createElement,x=>[x==='work'&&mode?mode:x,()=>{}],R.useRef,R.useEffect,()=>({data}))
 return render(R.createElement(Page,{sid,scope:'x'}))
}
const work=page()
assert.ok(work.includes('Hermes ↔ Jaeger'),'Droid should default to the shared conversation')
for(const s of ['Check the retry','&lt;unsafe&gt;','Counterexample exists','Can you verify?','Changes requested','Reply needed'])assert.ok(work.includes(s),s)
assert.ok(!work.includes('private message')&&!work.includes('<textarea')&&!work.includes('<unsafe>'))
assert.ok(!page(null,{tasks},'').includes('Check the retry'))
const chat=page('chat');assert.ok(chat.includes('private message')&&!chat.includes('Check the retry'))
assert.ok(page('assign').includes('Assign to Jaeger'))
assert.ok(page('review').includes('Send for review'))
assert.ok(!work.includes('>Backlog<'))
assert.ok(page(null,{tasks,shared_backlog:true}).includes('>Backlog<'))
console.log('OK: peer default, escaped content, private chat isolation, opt-in backlog, assignment & review controls')
