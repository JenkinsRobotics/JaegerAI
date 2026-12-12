import { bytesToBase64 } from './base64'
import type { PromptAttachment } from './jaeger-gateway-contract.generated'
import { type Fields, stringField, WorkbenchRequestError } from './workbench-backend'

const prefix = 'workbench-attachment:'
const mib = 1024 * 1024
type Staged = { session?: string; attachment: PromptAttachment; size: number; image: boolean }

function encoded(data: unknown) {
  return stringField(data)?.match(/^data:([^;,]*);base64,([a-zA-Z0-9+/]+=*)$/)
}

/** Page-local staging only. The Gateway receives bytes on explicit submit.
 * A removed chip, a refused submission or a different tab must not send a file. */
export class WorkbenchUploads {
  private readonly files = new Map<string, Staged>()

  private stage(name: string, mime: string, content: string, image: boolean) {
    const size = Math.floor(content.replace(/=+$/, '').length * 3 / 4)
    if (!size) throw new WorkbenchRequestError('Select a non-empty file.', 400)
    if (size > (image ? 4 : 16) * mib) {
      throw new WorkbenchRequestError(image ? 'Images must be at most 4 MiB.' : 'Files must be at most 16 MiB.', 413)
    }
    if (image && !['image/png', 'image/jpeg'].includes(mime)) {
      throw new WorkbenchRequestError('Choose a PNG or JPEG image.', 400)
    }
    let bytes = size
    for (const entry of this.files.values()) bytes += entry.size
    while (this.files.size >= 64 || bytes > 32 * mib) {
      const oldest = this.files.entries().next().value
      if (!oldest) break
      bytes -= oldest[1].size
      this.files.delete(oldest[0])
    }
    const label = name.split(/[\\/]/).pop()?.replace(/[\r\n]/g, ' ') || 'Attachment'
    const path = prefix + crypto.randomUUID() + '/' + label
    this.files.set(path, { image, size, attachment: {
      name: label, mime_type: mime || 'application/octet-stream', data_base64: content
    } })
    return path
  }

  async upload(request: Request, image: boolean) {
    if (image) {
      const body = await request.json()
      const data = encoded(body.data_url)
      if (!data) throw new WorkbenchRequestError('Select a PNG or JPEG image.', 400)
      return { path: this.stage(stringField(body.filename) || 'image', data[1], data[2], true), mime_type: data[1] }
    }
    const file = (await request.formData()).get('file')
    if (!file || typeof file === 'string') throw new WorkbenchRequestError('Select a file.', 400)
    if (file.size > 16 * mib) throw new WorkbenchRequestError('Files must be at most 16 MiB.', 413)
    const path = this.stage(file.name, file.type, bytesToBase64(await file.arrayBuffer()), file.type.startsWith('image/'))
    return { path, staged_upload: { path, install_id: 'jaeger', profile_home: 'local' } }
  }

  private get(path: string) {
    const entry = this.files.get(path)
    if (!entry) throw new WorkbenchRequestError('This upload expired. Remove it and choose the file again.', 409)
    return entry
  }

  preview(path: string) {
    if (!path.startsWith(prefix)) return null
    const { attachment } = this.get(path)
    return { dataUrl: 'data:' + attachment.mime_type + ';base64,' + attachment.data_base64 }
  }

  private bind(path: string, session: string) {
    const entry = this.get(path)
    if (!session || (entry.session && entry.session !== session)) {
      throw new WorkbenchRequestError('This upload belongs to a different chat. Choose the file again.', 409)
    }
    entry.session = session
    return entry
  }

  attach(params: Fields, session: string, image: boolean) {
    const data = encoded(params.data_url)
    const body = stringField(params.content_base64 ?? params.data_base64 ?? params.base64) ?? data?.[2]
    const name = stringField(params.filename ?? params.name) || 'Attachment'
    const type = stringField(params.mime) || data?.[1] || (name.endsWith('.png') ? 'image/png' : 'image/jpeg')
    const path = body
      ? this.stage(name, image || data ? type : 'application/octet-stream', body, image)
      : stringField((params.staged_upload as Fields | undefined)?.path ?? params.path) || ''
    const { attachment } = this.bind(path, session)
    return { ok: true, attached: true, path, name: attachment.name, mime: attachment.mime_type, ref_text: 'Attached file: ' + attachment.name }
  }

  resolve(params: Fields, session: string) {
    const attachments: PromptAttachment[] = []
    const images: string[] = []
    const paths = new Set<string>()
    for (const item of (Array.isArray(params.attachments) ? params.attachments : []) as Fields[]) {
      const path = stringField(item.path)
      if (!path || paths.has(path)) continue
      paths.add(path)
      if (!path.startsWith(prefix)) {
        attachments.push({ name: path.split('/').pop() || 'Attachment', mime_type: stringField(item.mime), path })
        continue
      }
      const entry = this.bind(path, session)
      if (entry.image) images.push(entry.attachment.data_base64!)
      else attachments.push(entry.attachment)
    }
    return {
      payload: { ...(attachments.length ? { attachments } : {}), ...(images.length ? { images } : {}) },
      accepted: () => { for (const path of paths) this.files.delete(path) }
    }
  }

  forgetSession(session: string) {
    for (const [path, entry] of this.files) if (entry.session === session) this.files.delete(path)
  }
}
