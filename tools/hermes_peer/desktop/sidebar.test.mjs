import test from 'node:test'
import assert from 'node:assert/strict'
import {readFileSync} from 'node:fs'
import vm from 'node:vm'
const source=readFileSync(new URL('./plugin.js',import.meta.url),'utf8')
function load(protocol,hostname){
  const entries=[],opened=[]
  const sandbox={location:{protocol,hostname},host:{navigate:x=>opened.push(x)},h:(type,props,...children)=>({type,props,children}),ROUTES_AREA:'routes',SIDEBAR_NAV_AREA:'nav',SIDEBAR_PROFILE_GROUP_HEADER_AREA:'sidebar.profileGroup.header',PALETTE_AREA:'commands',openExternalLink:url=>opened.push(url)}
  vm.runInNewContext(source.replace(/^import .*$/gm,'').replace('export default','globalThis.plugin='),sandbox)
  sandbox.plugin.register({register:x=>entries.push(x)})
  const row=entries.find(x=>x.area==='sidebar.profileGroup.header')
  assert.ok(row,'Jaeger peer row is registered')
  assert.ok(entries.some(x=>x.id==='nav'))
  return {render:row.data.render,opened}
}
test('only the native Jaeger card gets a link to its original history',()=>{
  const {render,opened}=load('app:','hermes')
  assert.equal(render({profile:'default',connectionId:null}),null)
  assert.equal(render({profile:'other',connectionId:null}),null)
  assert.equal(render({profile:'jaeger',connectionId:'ssh:other'}),null)
  for(const connectionId of [null,'local']) render({profile:'jaeger',connectionId}).props.onClick()
  assert.deepEqual(opened,Array(2).fill('http://127.0.0.1:33418/#/sess_jaeger_chat'))
})
test('remote web clients never dial their own loopback',()=>{
  const {render,opened}=load('https:','remote.example')
  assert.equal(render({profile:'jaeger',connectionId:null}),null)
  assert.deepEqual(opened,[])
})
