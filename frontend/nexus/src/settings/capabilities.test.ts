import assert from 'node:assert/strict'
import test from 'node:test'
import {shellStatus} from '../gateway/agent.ts'
import {ruleError} from './permission-pattern.ts'

test('WebUI compatibility status cannot enable native Mac controls', async t => {
  t.mock.method(globalThis,'fetch',async () => Response.json({ok:true,paused:false,gateway_up:true,pending:null}))
  assert.equal(await shellStatus(),null)
})

test('native status with actual control state is retained', async t => {
  const native={hotkey:'custom',paused:false,login:true,history_app_names:false,permissions:{microphone:'allowed'},
    tasks:{running:[],recent:[],state:'ok'}}
  t.mock.method(globalThis,'fetch',async () => Response.json(native))
  assert.deepEqual(await shellStatus(),native)
})

test('rule examples match the Gateway syntax and do not broaden mistyped scopes', () => {
  for(const good of ['shell:pytest','write_file:/tmp/example','read_file:*','remote_exec:studio','delete_file:notes']){
    assert.equal(ruleError(good),'')
  }
  for(const bad of ['shell','shell:','read_file:/tmp','write_file:/tmp/*',':*','shell:pytest -q','read_file /tmp']){
    assert.ok(ruleError(bad))
  }
})

test('saving an account preference does not request notification permission', async () => {
  const {readFileSync} = await import('node:fs')
  const source = readFileSync(new URL('notifications.tsx', import.meta.url),'utf8')
  const save = source.slice(source.indexOf('function save('),source.indexOf('<section><h2>Desktop alerts'))
  assert.equal(save.includes('requestPermission('),false)
  assert.ok(source.includes('Allow on this device'))
  assert.ok(source.includes("permission==='granted'"))
})
