import { describe, expect, it } from 'vitest'

import { WorkbenchUploads } from './workbench-uploads'

function stage(uploads: WorkbenchUploads, name: string, session = 'one') {
  return uploads.attach({ name, data_url: 'data:text/plain;base64,' + btoa(name) }, session, false)
}

describe('browser attachments', () => {
  it('submits exactly the selected chips and forgets bytes only after admission', () => {
    const uploads = new WorkbenchUploads()
    const kept = stage(uploads, 'notes.txt')
    const removed = stage(uploads, 'discarded.txt')
    expect(uploads.resolve({}, 'one').payload).toEqual({})
    expect(uploads.resolve({ attachments: [kept] }, 'one').payload).toEqual({
      attachments: [{ name: 'notes.txt', data_base64: btoa('notes.txt'), mime_type: 'text/plain' }]
    })
    const retry = uploads.resolve({ attachments: [kept, kept] }, 'one')
    expect(retry.payload.attachments).toHaveLength(1)
    retry.accepted()
    expect(() => uploads.preview(kept.path)).toThrow('expired')
    expect(uploads.preview(removed.path)?.dataUrl).toContain(btoa('discarded.txt'))
    uploads.forgetSession('one')
    expect(() => uploads.preview(removed.path)).toThrow('expired')
  })

  it('does not bind a stale or foreign file to another session', () => {
    const uploads = new WorkbenchUploads()
    const original = stage(uploads, 'one.txt')
    expect(() => uploads.attach({ staged_upload: original }, 'two', false)).toThrow('different chat')
    expect(() => uploads.resolve({ attachments: [original] }, 'two')).toThrow('different chat')
    expect(() => new WorkbenchUploads().resolve({ attachments: [original] }, 'one')).toThrow('expired')
  })

  it('maps a picked text file into the original prompt without filesystem access', async () => {
    const uploads = new WorkbenchUploads()
    const body = new FormData()
    body.append('file', new Blob(['sample'], { type: 'text/plain' }), 'project.txt')
    const staged = await uploads.upload(new Request('https://example.test', { method: 'POST', body }), false)
    const attached = uploads.attach(staged, 'one', false)
    expect(attached.ref_text).toBe('Attached file: project.txt')
    expect(uploads.resolve({ attachments: [attached] }, 'one').payload.attachments).toEqual([
      { name: 'project.txt', mime_type: 'text/plain', data_base64: btoa('sample') }
    ])
  })

  it('sends image bytes in Gateway images and prevents unsupported raster submissions', async () => {
    const uploads = new WorkbenchUploads()
    const data = 'data:image/png;base64,iVBORw0KGgo='
    const upload = async (data_url: string) =>
      uploads.upload(new Request('https://example.test', { method: 'POST', body: JSON.stringify({ data_url }) }), true)
    const image = await upload(data)
    expect(uploads.preview(image.path)).toEqual({ dataUrl: data })
    expect(uploads.resolve({ attachments: [image] }, 'one').payload).toEqual({ images: ['iVBORw0KGgo='] })
    await expect(upload('data:image/svg+xml;base64,YQ==')).rejects.toThrow('PNG or JPEG')
  })

  it('bounds page-local staging and makes evicted selections recoverable', () => {
    const uploads = new WorkbenchUploads()
    const old = stage(uploads, 'old.txt')
    for (let n = 0; n < 64; n++) stage(uploads, n + '.txt')
    expect(() => uploads.resolve({ attachments: [old] }, 'one')).toThrow('choose the file again')
  })
})
