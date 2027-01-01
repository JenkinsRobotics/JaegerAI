/*! Adapted from Hermes Agent desktop app/library (v1.0.3) for Jaeger Nexus.
MIT License

Copyright (c) 2025 Nous Research

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
*/
import './library.css'
import { createContext, memo, useCallback, useContext, useDeferredValue, useEffect, useMemo, useRef, useState,
  type ComponentProps, type KeyboardEvent, type ReactNode, type RefObject } from 'react'
import { Check, ChevronLeft, ChevronRight, Copy, Download, ExternalLink, FileText, History, Image, Loader, MessageSquare, Pencil, Pin, Plus, RefreshCw, Search, Trash2, X, ZoomIn, ZoomOut } from 'lucide-react'
import { parseMarkdown, type MdInline } from '../chat/markdown'
import type { LivePage, LivePageFormat, LivePageInput, LivePageRevision } from '../gateway'
import { stars, type LibraryFolders } from '../work/libraryFolders.ts'
import { SavedDiagram } from '../diagrams/SavedDiagram.tsx'
import { assetKey, workKey, type WorkItem } from '../work/workNavigation.ts'
import type { PageProps } from './shared'

// destinations.read('library') => {items: ArtifactRecord[]} newest first, authorized
// for the current account. IDs are owner-scoped; sessionId must be routable by go.
// label/value are safe display strings (no credentials or signed URLs); timestamp in ms.
// read('library',{id,sessionId,preview:'image'|'thumbnail'|'markdown'}) => {src: raster data URL} or {text:string}.
// action('library','open'|'download',{id,sessionId}) => {ok:true} after the owning
// client handles a checked file/link or save dialog. Never execute a supplied path here.
const ARTIFACT_FILTERS = ['all','image','file','link','diagram'] as const
type ArtifactFilter = typeof ARTIFACT_FILTERS[number]
type LibraryTab = ArtifactFilter | 'pages' | 'learning'
type LearningEntry = {
  id: string; kind: 'learning' | 'wiki'; title: string; summary: string; tags: string[]; updatedAt: number
}
function useLearningKnowledge(gateway: PageProps['gateway'], enabled: boolean) {
  const [items, setItems] = useState<LearningEntry[]>([])
  const [refreshing, setRefreshing] = useState(false)
  const [error, setError] = useState('')
  const [revision, reload] = useState(0)
  useEffect(() => {
    if (!enabled || !gateway.listLearningKnowledge) return
    let active = true
    setRefreshing(true)
    setError('')
    gateway.listLearningKnowledge()
      .then(rows => { if (active && Array.isArray(rows)) setItems(rows) })
      .catch(() => { if (active) setError('Could not load learning & wiki knowledge.') })
      .finally(() => { if (active) setRefreshing(false) })
    return () => { active = false }
  }, [gateway, revision, enabled])
  return { items, refreshing, error, refresh: () => reload(r => r + 1) }
}
type ArtifactRecord = {
  id:string; kind:Exclude<ArtifactFilter,'all'>; label:string; value:string
  sessionId:string; sessionTitle:string; timestamp:number
}
type API = PageProps['gateway']['destinations']
const LibraryAPI = createContext<API>(undefined)
function validItem(x:unknown): x is ArtifactRecord {
  const row = x as ArtifactRecord
  return !!row && (row.kind !== 'diagram' || /^diagram-\d+-\d+$/.test(row.id)) && ['image','file','link','diagram'].includes(row.kind) &&
    [row.id,row.label,row.value,row.sessionId].every(v => typeof v === 'string' && !!v.trim()) &&
    typeof row.sessionTitle === 'string' && Number.isFinite(row.timestamp) && Number.isFinite(new Date(row.timestamp).getTime())
}
function useItemIndex(api: API, enabled: boolean) {
  const [items,setItems] = useState<ArtifactRecord[]>([])
  const [refreshing,setRefreshing] = useState(true)
  const [error,setError] = useState(false)
  const [revision,reload] = useState(0)
  useEffect(() => { setItems([]) }, [api])
  useEffect(() => {
    let active = true
    if (!enabled) return
    setRefreshing(true)
    setError(false)
    async function load() {
      const result = await api?.read('library')
      const rows = result?.items
      if (result?.error || result?.ok === false || !Array.isArray(rows) || !rows.every(validItem) ||
          new Set(rows.map(assetKey)).size !== rows.length) throw Error()
      if (active) setItems(rows)
    }
    load().catch(() => active && setError(true)).finally(() => active && setRefreshing(false))
    return () => { active = false }
  }, [api,revision,enabled])
  return {items, refreshing, error, refresh: () => reload(r => r+1)}
}
function usePreview(item: ArtifactRecord, preview:'image'|'thumbnail'|'markdown') {
  const api = useContext(LibraryAPI)
  const {id, sessionId} = item
  const [revision,reload] = useState(0)
  const [state,set] = useState<{id:string; data:string|null}>()
  useEffect(() => {
    let active = true
    set(undefined)
    async function load() {
      const data = await api?.read('library',{id,sessionId,preview})
      const value = preview === 'markdown' ? data?.text : data?.src
      if (data?.error || data?.ok === false || typeof value !== 'string' ||
          (preview !== 'markdown' && !/^data:image\/(png|jpe?g|webp|gif|avif);base64,[a-z0-9+/=\s]+$/i.test(value))) throw Error()
      if (active) set({id,data:value})
    }
    load().catch(() => active && set({id,data:null}))
    return () => { active = false }
  }, [api,id,sessionId,preview,revision])
  const data = state?.id === id ? state.data : undefined
  return {src:data ?? '', failed:data === null, loading:data === undefined, retry:()=>reload(r=>r+1), fail:()=>set({id,data:null})}
}
const fmtDateTime = new Intl.DateTimeFormat(undefined,{dateStyle:'medium',timeStyle:'short'})
const fmtDayTime = new Intl.DateTimeFormat(undefined,{month:'short',day:'numeric',hour:'numeric',minute:'2-digit'})
function Button({variant='primary',size='normal',className='',...props}: ComponentProps<'button'> & {variant?:string; size?:string}) {
  return <button type="button" title={props['aria-label']} className={`lib-btn ${className}`} data-size={size} data-variant={variant} {...props}/>
}
function CopyButton({label,text}:{label:string;text:string}) {
  const [status,set] = useState('')
  useEffect(()=>{const timer=setTimeout(()=>set(''),2000);return ()=>clearTimeout(timer)},[status,text])
  async function copy(){try {await navigator.clipboard.writeText(text);set('Copied')}catch{set('Copy failed')}}
  return <Button size="icon-sm" variant="ghost" onClick={copy} aria-label={status || label}>
    {status === 'Copied' ? <Check/> : status ? '!' : <Copy/>}
  </Button>
}
function EmptyState({title,description,action}:{title:string;description:string;action?:ReactNode}) {
  return <div className="lib-empty"><strong>{title}</strong><p>{description}</p>{action}</div>
}
function inline(nodes:MdInline[]): ReactNode {
  return nodes.map((v,j) => {
    switch (v.type) {
      case 'text':return v.text
      case 'code':return <code key={j}>{v.text}</code>
      case 'break':return <br key={j}/>
      case 'image':return v.alt || '[Image]'
      case 'link':return <span key={j} title={v.href}>{inline(v.children)}</span>
      case 'em':return <em key={j}>{inline(v.children)}</em>
      case 'strong':return <strong key={j}>{inline(v.children)}</strong>
    }
  })
}
function MarkdownPreview({text}:{text:string}) {
  return <>{parseMarkdown(text).map((v,j)=>{
    switch (v.type) {
      case 'paragraph':return <p key={j}>{inline(v.children)}</p>
      case 'heading':return <div key={j} role="heading" aria-level={v.level}>{inline(v.children)}</div>
      case 'code':return <pre key={j}><code>{v.code}</code></pre>
      case 'image':return <p key={j}>{v.alt || '[Image]'}</p>
      case 'list':{
        const Tag = v.ordered ? 'ol' : 'ul'
        return <Tag key={j} start={v.ordered?v.start:undefined}>{v.items.map((row,k)=><li key={k}>{inline(row)}</li>)}</Tag>
      }
    }
  })}</>
}
interface LibraryCopy {
  summary: (items: number, time: null | string) => string
  tabs: Record<ArtifactFilter, string>
  search: Record<ArtifactFilter, string>
  refresh: string
  refreshing: string
  viewAll: string
  columns: { name: string; location: string; path: string; url: string; chat: string }
  range: (start: number, end: number, total: number, tab: ArtifactFilter) => string
  pages: string
  page: (page: number) => string
  previousPage: string
  nextPage: string
  position: (index: number, total: number) => string
  previousImage: string
  nextImage: string
  meta: { chat: string; created: string; path: string }
  copyPath: string
  download: string
  openChat: string
  close: string
  zoomIn: string
  zoomOut: string
  fit: string
  enlarge: string
  imageSource: (type: string, chat: string, when: string) => string
  thumbnails: string
  emptyTitle: string
  emptyDescription: string
  noMatchesTitle: string
  noMatchesDescription: (query: string) => string
  errorTitle: string
  errorDescription: string
  retry: string
  loading: string
  imageUnavailable: string
}

const en: LibraryCopy = {
  summary: (items, time) => `${items} ${items === 1 ? 'item' : 'items'}${time ? ` · Updated ${time}` : ''}`,
  tabs: { all: 'All', image: 'Images', file: 'Files', link: 'Links', diagram: 'Diagrams' },
  search: { all: 'Search library', image: 'Search images', file: 'Search files', link: 'Search links', diagram: 'Search diagrams' },
  refresh: 'Refresh',
  refreshing: 'Refreshing',
  viewAll: 'View all',
  columns: { name: 'Name', location: 'Location', path: 'Path', url: 'URL', chat: 'Chat' },
  range: (start, end, total, tab) =>
    `${start}–${end} of ${total} ${{ all: 'items', image: 'images', file: 'files', link: 'links', diagram: 'diagrams' }[tab]}`,
  pages: 'Pages',
  page: page => `Page ${page}`,
  previousPage: 'Previous page',
  nextPage: 'Next page',
  position: (index, total) => `${index} of ${total}`,
  previousImage: 'Previous image',
  nextImage: 'Next image',
  meta: { chat: 'Chat', created: 'Created', path: 'Path' },
  copyPath: 'Copy path',
  download: 'Download',
  openChat: 'Open chat',
  close: 'Close',
  zoomIn: 'Zoom in',
  zoomOut: 'Zoom out',
  fit: 'Fit',
  enlarge: 'Open full size',
  imageSource: (type, chat, when) => `${type} · From “${chat}” · ${when}`,
  thumbnails: 'Images',
  emptyTitle: 'Nothing here yet',
  emptyDescription: 'Images, files, diagrams and links from your recent chats show up here.',
  noMatchesTitle: 'No matches',
  noMatchesDescription: query => `Nothing here matches “${query}”.`,
  errorTitle: 'The library could not load',
  errorDescription: 'Jaeger could not check your chats.',
  retry: 'Try again',
  loading: 'Loading the library',
  imageUnavailable: 'Image unavailable'
}

function useRefreshHotkey(onRefresh: () => void, enabled = true) {
  const ref = useRef(onRefresh)
  ref.current = onRefresh

  useEffect(() => {
    if (!enabled) {
      return
    }

    const onKeyDown = (event: globalThis.KeyboardEvent) => {
      if (event.key !== 'r' && event.key !== 'R') {
        return
      }

      if (event.metaKey || event.ctrlKey || event.altKey || event.shiftKey || event.repeat) {
        return
      }

      const target = event.target as HTMLElement | null

      if (
        target?.isContentEditable ||
        target instanceof HTMLInputElement ||
        target instanceof HTMLTextAreaElement ||
        target instanceof HTMLSelectElement
      ) {
        return
      }

      event.preventDefault()
      ref.current()
    }

    window.addEventListener('keydown', onKeyDown)

    return () => window.removeEventListener('keydown', onKeyDown)
  }, [enabled])
}

function paginationItems(page: number, pageCount: number): Array<number | 'ellipsis'> {
  if (pageCount <= 7) {
    return Array.from({ length: pageCount }, (_, index) => index + 1)
  }

  const pages: Array<number | 'ellipsis'> = [1]
  const start = Math.max(2, page - 1)
  const end = Math.min(pageCount - 1, page + 1)

  if (start > 2) {
    pages.push('ellipsis')
  }

  for (let nextPage = start; nextPage <= end; nextPage += 1) {
    pages.push(nextPage)
  }

  if (end < pageCount - 1) {
    pages.push('ellipsis')
  }

  pages.push(pageCount)

  return pages
}
const formatItemTime = (timestamp: number) => fmtDayTime.format(new Date(timestamp))

/** The short type tag a row wears (LINK, MD, PNG): the extension, else the kind. */
function itemTypeTag(item: ArtifactRecord): string {
  if (item.kind === 'link') {
    return 'link'
  }

  const name = item.value.split(/[?#]/)[0] ?? ''
  const ext = /\.([a-z0-9]{1,5})$/i.exec(name)?.[1]

  return ext ?? (item.value.startsWith('data:image/') ? item.value.slice(11).split(/[;,]/)[0] || 'image' : item.kind)
}

interface ThumbProps {
  item: ArtifactRecord
  className?: string
}

/** An image as a cover-cropped thumbnail; a source that cannot be shown says so in place. */
const ItemThumb = memo(function ItemThumb({ className, item }: ThumbProps) {
  const { failed, src } = usePreview(item,'thumbnail')
  const [broken, setBroken] = useState(false)
  const copy = en

  return (
    <span className={className} data-slot="library-thumb">
      {failed || broken ? (
        <span className="library-thumb-missing">
          <Image/>
          <span className="sr-only">{copy.imageUnavailable}</span>
        </span>
      ) : (
        src && (
          <img alt="" decoding="async" draggable={false} loading="lazy" onError={() => setBroken(true)} src={src} />
        )
      )}
    </span>
  )
})

interface ImageCardProps {
  item: ArtifactRecord
  onOpen: (item: ArtifactRecord) => void
}

/** 1163:18113: the thumbnail, the file name, then "chat · date". */
const ImageCard = memo(function ImageCard({ item, onOpen }: ImageCardProps) {
  return (
    <button className="library-card" onClick={() => onOpen(item)} type="button">
      <ItemThumb className="library-card-thumb" item={item} />
      <span className="library-card-meta">
        <span className="library-card-name">{item.label}</span>
        <span className="library-card-sub">
          {item.sessionTitle} · {formatItemTime(item.timestamp)}
        </span>
      </span>
    </button>
  )
})

interface ImageGridProps {
  items: readonly ArtifactRecord[]
  onOpen: (item: ArtifactRecord) => void
}

function ImageGrid({ items, onOpen }: ImageGridProps) {
  return (
    <div className="library-grid">
      {items.map(item => (
        <ImageCard item={item} key={assetKey(item)} onOpen={onOpen} />
      ))}
    </div>
  )
}

const locationHeader = (filter: ArtifactFilter, copy: LibraryCopy) =>
  filter === 'file' ? copy.columns.path : filter === 'link' ? copy.columns.url : copy.columns.location

interface ItemTableProps {
  items: readonly ArtifactRecord[]
  filter: ArtifactFilter
  onOpen: (item: ArtifactRecord) => void
  onOpenChat: (item: ArtifactRecord) => void
}

/** 1163:18155: type tag, name, location (path or URL), then the chat and its date. The name opens
 *  the item (a link through the app's link rules, a file with `onOpen`); the chat cell its chat. */
interface ItemTableRowProps {
  item: ArtifactRecord
  copyPathLabel: string
  onOpen: (item: ArtifactRecord) => void
  onOpenChat: (item: ArtifactRecord) => void
}

const ItemTableRow = memo(function ItemTableRow({ copyPathLabel, item, onOpen, onOpenChat }: ItemTableRowProps) {
  const link = item.kind === 'link'

  return (
    <tr>
      <td className="library-col-tag">
        <span className="library-tag">{itemTypeTag(item)}</span>
      </td>
      <td className="library-col-name">
        <button className="library-row-open" title={item.value} onClick={() => onOpen(item)} type="button">
          {item.label}
        </button>
      </td>
      <td className="library-col-location">
        <div className="lib-location">
          {link ? <button className="library-url" title={item.value} onClick={()=>onOpen(item)}>{item.value.replace(/^https?:\/\//i,'')}</button>
            : <span title={item.value}>{item.value}</span>}
          <CopyButton label={link ? 'Copy URL' : copyPathLabel} text={item.value}/>
        </div>
      </td>
      <td className="library-col-chat">
        <button className="library-chat-cell" onClick={() => onOpenChat(item)} type="button">
          <span className="library-chat-title">{item.sessionTitle}</span>
          <span className="library-chat-date">{formatItemTime(item.timestamp)}</span>
        </button>
      </td>
    </tr>
  )
})

function ItemTable({ filter, items, onOpen, onOpenChat }: ItemTableProps) {
  const copy = en

  return (
    <div className="library-table-card">
      <table className="library-table">
        <thead>
          <tr>
            <th aria-label={copy.columns.name} className="library-col-tag" />
            <th className="library-col-name">{copy.columns.name}</th>
            <th className="library-col-location">{locationHeader(filter, copy)}</th>
            <th className="library-col-chat">{copy.columns.chat}</th>
          </tr>
        </thead>
        <tbody>
          {items.map(item => (
            <ItemTableRow
              copyPathLabel={copy.copyPath}
              item={item}
              key={assetKey(item)}
              onOpen={onOpen}
              onOpenChat={onOpenChat}
            />
          ))}
        </tbody>
      </table>
    </div>
  )
}

interface PagerProps {
  filter: ArtifactFilter
  page: number
  pageSize: number
  total: number
  onPage: (page: number) => void
}

/** "1–24 of 161 images ‹ 1 2 3 … 7 ›" (1163:18242). */
function Pager({ filter, onPage, page, pageSize, total }: PagerProps) {
  const copy = en
  const pageCount = Math.max(1, Math.ceil(total / pageSize))
  const start = total ? (page - 1) * pageSize + 1 : 0
  const end = Math.min(total, page * pageSize)

  return (
    <nav aria-label={copy.pages} className="library-pager">
      <span className="library-pager-range">{copy.range(start, end, total, filter)}</span>
      {pageCount > 1 && (
        <>
          <button aria-label={copy.previousPage} disabled={page <= 1} onClick={() => onPage(page - 1)} type="button">
            <ChevronLeft/>
          </button>
          {paginationItems(page, pageCount).map((entry, index) =>
            entry === 'ellipsis' ? (
              <span aria-hidden className="library-pager-gap" key={`gap-${index}`}>
                …
              </span>
            ) : (
              <button
                aria-current={entry === page ? 'page' : undefined}
                aria-label={copy.page(entry)}
                key={entry}
                onClick={() => onPage(entry)}
                type="button"
              >
                {entry}
              </button>
            )
          )}
          <button
            aria-label={copy.nextPage}
            disabled={page >= pageCount}
            onClick={() => onPage(page + 1)}
            type="button"
          >
            <ChevronRight/>
          </button>
        </>
      )}
    </nav>
  )
}
/** Neighbours either side of the open image in the filmstrip. */
const FILMSTRIP_REACH = 5

const ZOOM_STEPS = [0.5, 0.75, 1, 1.5, 2, 3]

interface ImageViewProps {
  items: readonly ArtifactRecord[]
  index: number
  onIndex: (index: number) => void
  onOpenChat: (item: ArtifactRecord) => void
  onDownload: (item: ArtifactRecord) => void
}

/** Left/right step through the images; the caller owns what Escape does. */
function stepKeys(event: KeyboardEvent, { index, items, onIndex }: ImageViewProps) {
  const rtl = getComputedStyle(event.currentTarget).direction === 'rtl'
  const step = { ArrowLeft: rtl ? 1 : -1, ArrowRight: rtl ? -1 : 1 }[event.key]

  if (!step || (event.target as HTMLElement).closest('input, textarea')) {
    return
  }

  const next = index + step

  if (next >= 0 && next < items.length) {
    event.preventDefault()
    onIndex(next)
  }
}

function StepButtons({ copy, props }: { copy: LibraryCopy; props: ImageViewProps }) {
  return (
    <>

        <Button
          aria-label={copy.previousImage}
          disabled={props.index <= 0}
          onClick={() => props.onIndex(props.index - 1)}
          size="icon"
          variant="secondary"
        >
          <ChevronLeft/>
        </Button>


        <Button
          aria-label={copy.nextImage}
          disabled={props.index >= props.items.length - 1}
          onClick={() => props.onIndex(props.index + 1)}
          size="icon"
          variant="secondary"
        >
          <ChevronRight/>
        </Button>

    </>
  )
}

interface ImagePreviewProps extends ImageViewProps {
  /** The image button, which the full-window view gives focus back to. */
  enlargeRef: RefObject<HTMLButtonElement>
  backLabel: string
  onBack: () => void
  onEnlarge: () => void
}

/** 1170:8636 "Image preview": the image on the stage with zoom, its chat / created / path, the
 *  actions, and a filmstrip of its neighbours. Escape goes back to the list. */
function ImagePreview(props: ImagePreviewProps) {
  const { backLabel, enlargeRef, index, items, onBack, onDownload, onEnlarge, onIndex, onOpenChat } = props
  const copy = en
  const item = items[index]!
  const { failed, src, fail } = usePreview(item,'image')
  const [zoom, setZoom] = useState<null | number>(null)
  const titleRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => setZoom(null), [item.id, item.sessionId])
  useEffect(() => titleRef.current?.focus({ preventScroll: true }), [])

  const zoomBy = (direction: 1 | -1) => {
    const current = zoom ?? 1
    const next = direction > 0 ? ZOOM_STEPS.find(step => step > current) : [...ZOOM_STEPS].reverse().find(step => step < current)

    setZoom(next ?? current)
  }

  const first = Math.max(0, index - FILMSTRIP_REACH)
  const strip = items.slice(first, index + FILMSTRIP_REACH + 1)

  return (
    <div
      className="library-preview"
      onKeyDown={event => {
        if (event.key === 'Escape' && !event.defaultPrevented) {
          event.preventDefault()
          onBack()
        } else {
          stepKeys(event, props)
        }
      }}
      tabIndex={-1}
    >
      <div className="library-preview-head">
        <Button className="library-back" onClick={onBack} size="sm" variant="secondary">
          <ChevronLeft/>
          {backLabel}
        </Button>
        <div className="library-preview-title">
          <h1 className="library-preview-name" ref={titleRef} tabIndex={-1}>
            {item.label}
          </h1>
          <p>{copy.position(index + 1, items.length)}</p>
        </div>
        <div className="library-preview-steps">
          <StepButtons copy={copy} props={props} />
        </div>
      </div>

      <div className="library-preview-stage">
        {failed ? (
          <p className="library-preview-missing">{copy.imageUnavailable}</p>
        ) : (
          <button
            aria-label={copy.enlarge}
            className="library-preview-image"
            onClick={onEnlarge}
            ref={enlargeRef}
            type="button"
          >
            {src && (
              <img
                alt={item.label}
                onError={fail} src={src}
                style={zoom === null ? undefined : { width: `${zoom * 100}%`, maxWidth: 'none', maxHeight: 'none' }}
              />
            )}
          </button>
        )}
        <div className="library-zoom">
          <Button aria-label={copy.zoomOut} onClick={() => zoomBy(-1)} size="icon-sm" variant="ghost">
            <ZoomOut/>
          </Button>
          <Button aria-pressed={zoom === null} onClick={() => setZoom(null)} size="sm" variant="ghost">
            {zoom === null ? copy.fit : `${Math.round(zoom * 100)}%`}
          </Button>
          <Button aria-label={copy.zoomIn} onClick={() => zoomBy(1)} size="icon-sm" variant="ghost">
            <ZoomIn/>
          </Button>
        </div>
      </div>

      <div className="library-preview-meta">
        <dl>
          <div>
            <dt>{copy.meta.chat}</dt>
            <dd>{item.sessionTitle}</dd>
          </div>
          <div>
            <dt>{copy.meta.created}</dt>
            <dd>{fmtDateTime.format(new Date(item.timestamp))}</dd>
          </div>
          <div className="library-preview-path">
            <dt>{copy.meta.path}</dt>
            <dd>{item.value.startsWith('data:') ? itemTypeTag(item) : <span title={item.value}>{item.value}</span>}</dd>
          </div>
        </dl>
        <div className="library-preview-actions">
          <CopyButton label={copy.copyPath} text={item.value}/>

            <Button aria-label={copy.download} onClick={() => onDownload(item)} size="icon" variant="ghost">
              <Download/>
            </Button>

          <Button onClick={() => onOpenChat(item)}>{copy.openChat}</Button>
        </div>
      </div>

      <div aria-label={copy.thumbnails} className="library-filmstrip" role="group">
        {strip.map((entry, offset) => (
          <button
            aria-current={first + offset === index ? 'true' : undefined}
            aria-label={entry.label}
            key={entry.id}
            onClick={() => onIndex(first + offset)}
            type="button"
          >
            <ItemThumb className="library-filmstrip-thumb" item={entry} />
          </button>
        ))}
      </div>
    </div>
  )
}

interface ImageLightboxProps extends ImageViewProps {
  onClose: () => void
  /** Where focus goes when it closes (the control that opened it). */
  returnFocus: RefObject<HTMLElement>
}

/** 1192:8764 "Image open": the image over the whole window with its name and source, Open chat,
 *  Download, previous / next and "1 of 161". A modal dialog: focus stays inside, Escape closes, and
 *  focus returns to what opened it. */
function ImageLightbox(props: ImageLightboxProps) {
  const { index, items, onClose, onDownload, onOpenChat, returnFocus } = props
  const copy = en
  const item = items[index]!
  const { failed, src, fail } = usePreview(item,'image')

  const dialog = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const node = dialog.current!
    node.showModal()
    node.focus()
    return () => { node.close(); returnFocus.current?.focus() }
  }, [returnFocus])
  return (
    <dialog ref={dialog} aria-label={item.label} className="library-lightbox"
      onCancel={event => { event.preventDefault(); onClose() }}
      onKeyDown={event => stepKeys(event,props)}>
          <div className="library-lightbox-head">
            <div className="library-lightbox-title">
              <h2>{item.label}</h2>
              <p>
                {copy.imageSource(
                  itemTypeTag(item).toUpperCase(),
                  item.sessionTitle,
                  formatItemTime(item.timestamp)
                )}
              </p>
            </div>
            <Button onClick={() => onOpenChat(item)} size="sm">
              <MessageSquare/>
              {copy.openChat}
            </Button>
            <Button onClick={() => onDownload(item)} size="sm" variant="secondary">
              <Download/>
              {copy.download}
            </Button>

              <Button onClick={onClose} aria-label={copy.close} size="icon" variant="ghost">
                <X/>
              </Button>

          </div>
          <div className="library-lightbox-body">
            <span className="library-lightbox-step">
              <Button
                aria-label={copy.previousImage}
                disabled={index <= 0}
                onClick={() => props.onIndex(index - 1)}
                size="icon"
                variant="secondary"
              >
                <ChevronLeft/>
              </Button>
            </span>
            {failed ? (
              <p className="library-preview-missing">{copy.imageUnavailable}</p>
            ) : (
              src && <img alt={item.label} onError={fail} src={src} />
            )}
            <span className="library-lightbox-step">
              <Button
                aria-label={copy.nextImage}
                disabled={index >= items.length - 1}
                onClick={() => props.onIndex(index + 1)}
                size="icon"
                variant="secondary"
              >
                <ChevronRight/>
              </Button>
            </span>
          </div>
          <p aria-live="polite" className="library-lightbox-position">
            {copy.position(index + 1, items.length)}
          </p>
        </dialog>
  )
}

type MarkdownViewMode = 'rendered' | 'source'

interface MarkdownPreviewViewProps {
  item: ArtifactRecord
  backLabel: string
  onBack: () => void
  onDownload: (item: ArtifactRecord) => void
  onOpenChat: (item: ArtifactRecord) => void
  onOpenExternal: (item: ArtifactRecord) => void
}

/** Markdown preview uses the Nexus parser without loading remote media. */
function MarkdownPreviewView({
  backLabel,
  item,
  onBack,
  onDownload,
  onOpenChat,
  onOpenExternal
}: MarkdownPreviewViewProps) {
  const copy = en
  const titleRef = useRef<HTMLHeadingElement>(null)
  const [mode,setMode] = useState<MarkdownViewMode>('rendered')
  const state = usePreview(item,'markdown')
  useEffect(()=>titleRef.current?.focus({preventScroll:true}),[])
  return (
    <div
      className="library-preview"
      data-slot="library-markdown-preview"
      onKeyDown={event => {
        if (event.key === 'Escape' && !event.defaultPrevented) {
          event.preventDefault()
          onBack()
        }
      }}
      tabIndex={-1}
    >
      <div className="library-preview-head">
        <Button className="library-back" onClick={onBack} size="sm" variant="secondary">
          <ChevronLeft/>
          {backLabel}
        </Button>
        <div className="library-preview-title">
          <h1 className="library-preview-name" ref={titleRef} tabIndex={-1}>
            {item.label}
          </h1>
          <p>Markdown</p>
        </div>
        <div className="library-preview-steps">
          {(['rendered','source'] as const).map(value=>
            <Button key={value} size="sm" variant="secondary" aria-pressed={value===mode} onClick={()=>setMode(value)}>
              {value==='source'?'Source':'Preview'}
            </Button>)}
        </div>
      </div>

      <div className="library-markdown-stage">
        {state.loading ? (
          <div aria-busy="true" className="library-markdown-skeleton" role="status">
            <span className="lib-skeleton h-5 w-2/5" />
            <span className="lib-skeleton h-3 w-full" />
            <span className="lib-skeleton h-3 w-5/6" />
            <span className="lib-skeleton h-3 w-3/4" />
          </div>
        ) : state.failed ? (
          <div className="library-markdown-error" role="alert">
            <p>Markdown preview unavailable</p>
            <div className="flex items-center gap-2">
              <Button onClick={state.retry} size="sm" variant="secondary">
                Retry
              </Button>
              <Button onClick={() => onOpenExternal(item)} size="sm" variant="ghost">
                Open file
              </Button>
            </div>
          </div>
        ) : mode === 'rendered' ? (
          <div className="library-markdown-body">
            <MarkdownPreview text={state.src} />
          </div>
        ) : (
          <pre className="library-markdown-source">
            <code>{state.src}</code>
          </pre>
        )}
      </div>

      <div className="library-preview-meta">
        <dl>
          <div>
            <dt>{copy.meta.chat}</dt>
            <dd>{item.sessionTitle}</dd>
          </div>
          <div>
            <dt>{copy.meta.created}</dt>
            <dd>{fmtDateTime.format(new Date(item.timestamp))}</dd>
          </div>
          <div className="library-preview-path">
            <dt>{copy.meta.path}</dt>
            <dd>
              <span title={item.value}>{item.value}</span>
            </dd>
          </div>
        </dl>
        <div className="library-preview-actions">
          <CopyButton label={copy.copyPath} text={item.value}/>

            <Button aria-label={copy.download} onClick={() => onDownload(item)} size="icon" variant="ghost">
              <Download/>
            </Button>

          <Button onClick={() => onOpenExternal(item)} size="sm" variant="secondary">
            Open file
          </Button>
          <Button onClick={() => onOpenChat(item)}>{copy.openChat}</Button>
        </div>
      </div>
    </div>
  )
}
const IMAGE_PAGE = 24
const TABLE_PAGE = 100
/** The All view's strips (1163:17585): one row of images, a short table. */
const ALL_IMAGES = 4
const ALL_ROWS = 6
/** All's table strips, each the head of its own tab. */
const TABLE_KINDS = ['file', 'link', 'diagram'] as const

function matches(item: ArtifactRecord, query: string): boolean {
  return (
    !query ||
    item.label.toLowerCase().includes(query) ||
    item.value.toLowerCase().includes(query) ||
    (item.sessionTitle).toLowerCase().includes(query)
  )
}

const isMarkdownItem = (item: ArtifactRecord) => item.kind === 'file' && /\.(md|markdown|mdown|mkd)(?:[?#]|$)/i.test(item.value)

function findPreviewMarkdown(
  preview: null | string,
  previewIndex: number,
  rows: readonly ArtifactRecord[]
): ArtifactRecord | null {
  if (preview === null || previewIndex >= 0) {
    return null
  }

  return rows.find(item => assetKey(item) === preview && isMarkdownItem(item)) ?? null
}

const isPreviewMissing = (preview: null | string, previewIndex: number, previewMarkdown: ArtifactRecord | null) =>
  preview !== null && previewIndex < 0 && previewMarkdown === null

function LibrarySkeleton({ label }: { label: string }) {
  return (
    <div aria-busy="true" aria-label={label} className="library-skeleton" role="status">
      <div className="library-grid">
        {Array.from({ length: ALL_IMAGES }, (_, index) => (
          <span className="lib-skeleton library-skeleton-card" key={index} />
        ))}
      </div>
      <div className="library-table-card">
        {Array.from({ length: ALL_ROWS }, (_, index) => (
          <div className="library-skeleton-row" key={index}>
            <span className="lib-skeleton h-3 w-1/3" />
            <span className="lib-skeleton ml-auto h-3 w-24" />
          </div>
        ))}
      </div>
    </div>
  )
}

function SectionHead({ count, label, onViewAll }: { count: number; label: string; onViewAll: () => void }) {
  const copy = en

  return (
    <div className="lib-section-head">
      <h2>{label}<span className="library-section-count">{count}</span></h2>
      <Button aria-label={`${copy.viewAll}: ${label}`} onClick={onViewAll} size="sm" variant="secondary">
        {copy.viewAll}<ChevronRight/>
      </Button>
    </div>
  )
}

interface LibraryBodyProps {
  tab: ArtifactFilter
  images: ArtifactRecord[]
  rows: ArtifactRecord[]
  page: number
  onPage: (page: number) => void
  onTab: (tab: ArtifactFilter) => void
  onOpenImage: (item: ArtifactRecord) => void
  onOpenItem: (item: ArtifactRecord) => void
  onOpenChat: (item: ArtifactRecord) => void
}

/** The stage under the header: All's two strips, the Images grid, or the Files / Links table. */
function LibraryBody({
  images,
  onOpenChat,
  onOpenImage,
  onOpenItem,
  onPage,
  onTab,
  page,
  rows,
  tab
}: LibraryBodyProps) {
  const copy = en

  const table = (items: ArtifactRecord[], filter: ArtifactFilter = tab) => (
    <ItemTable filter={filter} items={items} onOpen={onOpenItem} onOpenChat={onOpenChat} />
  )

  if (tab === 'all') {
    return (
      <>
        {images.length > 0 && (
          <section className="library-section">
            <SectionHead count={images.length} label={copy.tabs.image} onViewAll={() => onTab('image')} />
            <ImageGrid items={images.slice(0, ALL_IMAGES)} onOpen={onOpenImage} />
          </section>
        )}
        {TABLE_KINDS.map(kind => {
          const kept = rows.filter(item => item.kind === kind)

          return (
            kept.length > 0 && (
              <section className="library-section" key={kind}>
                <SectionHead count={kept.length} label={copy.tabs[kind]} onViewAll={() => onTab(kind)} />
                {table(kept.slice(0, ALL_ROWS), kind)}
              </section>
            )
          )
        })}
      </>
    )
  }

  const list = tab === 'image' ? images : rows
  const size = tab === 'image' ? IMAGE_PAGE : TABLE_PAGE
  const shown = list.slice((page - 1) * size, page * size)

  return (
    <section className="library-section">
      <Pager filter={tab} onPage={onPage} page={page} pageSize={size} total={list.length} />
      {tab === 'image' ? <ImageGrid items={shown} onOpen={onOpenImage} /> : table(shown)}
    </section>
  )
}

interface LibraryStateProps {
  body: ReactNode
  error: unknown
  loading: boolean
  /** The search that found nothing ('' when none is typed). */
  noMatches: string
  shown: number
  onRetry: () => void
}

/** What the stage shows under its header: the error (over whatever was found before), the first
 *  load's skeleton, an empty or no-match state, or the items. */
function LibraryState({ body, error, loading, noMatches, onRetry, shown }: LibraryStateProps) {
  const copy = en

  return (
    <>
      {Boolean(error) && (
        <div role="alert">
          <EmptyState
            action={
              <Button onClick={onRetry} variant="secondary">
                {copy.retry}
              </Button>
            }
            description={copy.errorDescription}
            title={copy.errorTitle}
          />
        </div>
      )}
      {loading ? (
        <LibrarySkeleton label={copy.loading} />
      ) : shown > 0 ? (
        body
      ) : (
        !error &&
        (noMatches ? (
          <EmptyState description={copy.noMatchesDescription(noMatches)} title={copy.noMatchesTitle} />
        ) : (
          <EmptyState description={copy.emptyDescription} title={copy.emptyTitle} />
        ))
      )}
    </>
  )
}

function fmtEpoch(seconds: number): string {
  if (!Number.isFinite(seconds) || seconds <= 0) return '—'
  const ms = seconds > 1e12 ? seconds : seconds * 1000
  return fmtDateTime.format(new Date(ms))
}

function useLivePages(gateway: PageProps['gateway'], enabled: boolean) {
  const [items, setItems] = useState<LivePage[]>([])
  const [refreshing, setRefreshing] = useState(Boolean(gateway.listPages))
  const [error, setError] = useState('')
  const [revision, reload] = useState(0)

  useEffect(() => {
    setItems([])
  }, [gateway])

  useEffect(() => {
    const listPages = gateway.listPages
    if (!enabled || !listPages) {
      setRefreshing(false)
      setError('')
      return
    }
    let active = true
    setRefreshing(true)
    setError('')
    listPages()
      .then(rows => {
        if (active) setItems(rows)
      })
      .catch(err => {
        if (active) setError(err instanceof Error ? err.message : 'Failed to load live pages.')
      })
      .finally(() => {
        if (active) setRefreshing(false)
      })
    return () => { active = false }
  }, [gateway, revision, enabled])

  return {
    items,
    setItems,
    refreshing,
    error,
    supported: Boolean(gateway.listPages),
    refresh: () => reload(r => r + 1),
  }
}

interface LivePageEditorProps {
  initial?: LivePage | null
  saving: boolean
  error: string
  onCancel: () => void
  onSave: (input: LivePageInput) => void
}

function LivePageEditor({ initial, saving, error, onCancel, onSave }: LivePageEditorProps) {
  const [title, setTitle] = useState(initial?.title ?? '')
  const [slug, setSlug] = useState(initial?.slug ?? '')
  const [format, setFormat] = useState<LivePageFormat>(initial?.format ?? 'markdown')
  const [summary, setSummary] = useState(initial?.summary ?? '')
  const [pinned, setPinned] = useState(initial?.pinned ?? false)
  const [content, setContent] = useState(initial?.content ?? '')

  function submit(event: React.FormEvent) {
    event.preventDefault()
    if (!title.trim() || !content.trim() || saving) return
    onSave({
      title: title.trim(),
      content,
      slug: slug.trim() || undefined,
      botId: initial?.botId || 'chief',
      format,
      summary: summary.trim(),
      pinned,
    })
  }

  return (
    <form className="lib-page-form" onSubmit={submit}>
      <div className="lib-page-form-row">
        <label className="lib-page-field">
          <span>Title</span>
          <input
            type="text"
            required
            maxLength={140}
            placeholder="Release checklist, status dashboard…"
            value={title}
            onChange={e => setTitle(e.target.value)}
          />
        </label>
        <label className="lib-page-field">
          <span>Slug (optional)</span>
          <input
            type="text"
            maxLength={64}
            placeholder="auto-generated-from-title"
            value={slug}
            disabled={Boolean(initial)}
            onChange={e => setSlug(e.target.value)}
          />
        </label>
        <label className="lib-page-field lib-page-field-sm">
          <span>Format</span>
          <select value={format} onChange={e => setFormat(e.target.value === 'html' ? 'html' : 'markdown')}>
            <option value="markdown">Markdown</option>
            <option value="html">HTML (sandboxed)</option>
          </select>
        </label>
      </div>
      <div className="lib-page-form-row">
        <label className="lib-page-field">
          <span>Summary</span>
          <input
            type="text"
            maxLength={300}
            placeholder="Short description shown in Library"
            value={summary}
            onChange={e => setSummary(e.target.value)}
          />
        </label>
        <label className="lib-page-check">
          <input type="checkbox" checked={pinned} onChange={e => setPinned(e.target.checked)} />
          <span>Pin to top</span>
        </label>
      </div>
      <label className="lib-page-field">
        <span>Content</span>
        <textarea
          rows={12}
          required
          placeholder={format === 'html' ? '<main><h1>Dashboard</h1></main>' : '# Title\n\nWrite markdown here…'}
          value={content}
          onChange={e => setContent(e.target.value)}
        />
      </label>
      {error && <div className="lib-page-form-error" role="alert">{error}</div>}
      <div className="lib-page-form-actions">
        <Button variant="secondary" size="sm" onClick={onCancel} disabled={saving}>Cancel</Button>
        <button type="submit" className="lib-btn" data-size="sm" data-variant="primary" disabled={saving || !title.trim() || !content.trim()}>
          {saving ? 'Saving…' : initial ? 'Save new version' : 'Create page'}
        </button>
      </div>
    </form>
  )
}

interface LivePageDetailProps {
  page: LivePage
  gateway: PageProps['gateway']
  onBack: () => void
  onUpdated: (page: LivePage) => void
  onDeleted: (slug: string) => void
}

function LivePageDetailView({ page, gateway, onBack, onUpdated, onDeleted }: LivePageDetailProps) {
  const [view, setView] = useState<'preview' | 'source' | 'edit' | 'revisions'>('preview')
  const [revisions, setRevisions] = useState<LivePageRevision[] | null>(null)
  const [revError, setRevError] = useState('')
  const [saving, setSaving] = useState(false)
  const [saveError, setSaveError] = useState('')
  const [confirmDelete, setConfirmDelete] = useState(false)
  const [deleting, setDeleting] = useState(false)
  const titleRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    titleRef.current?.focus({ preventScroll: true })
  }, [page.slug])

  useEffect(() => {
    if (view !== 'revisions' || !gateway.getPageRevisions) return
    let active = true
    setRevError('')
    gateway.getPageRevisions(page.slug)
      .then(list => { if (active) setRevisions(list) })
      .catch(err => { if (active) setRevError(err instanceof Error ? err.message : 'Could not load revisions.') })
    return () => { active = false }
  }, [view, page.slug, page.version, gateway])

  async function handleSave(input: LivePageInput) {
    if (!gateway.savePage) return
    setSaving(true)
    setSaveError('')
    try {
      const updated = await gateway.savePage({ ...input, slug: page.slug })
      onUpdated(updated)
      setView('preview')
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Failed to save page.')
    } finally {
      setSaving(false)
    }
  }

  async function togglePin() {
    if (!gateway.savePage || saving) return
    setSaving(true)
    setSaveError('')
    try {
      const updated = await gateway.savePage({
        title: page.title,
        content: page.content,
        slug: page.slug,
        botId: page.botId,
        format: page.format,
        summary: page.summary,
        pinned: !page.pinned,
      })
      onUpdated(updated)
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Failed to update pin state.')
    } finally {
      setSaving(false)
    }
  }

  async function handleDelete() {
    if (!gateway.deletePage || deleting) return
    setDeleting(true)
    setSaveError('')
    try {
      await gateway.deletePage(page.slug)
      onDeleted(page.slug)
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : 'Failed to delete page.')
      setDeleting(false)
    }
  }

  const renderUrl = gateway.pageRenderUrl?.(page.slug)

  return (
    <div
      className="library-preview"
      data-slot="library-live-page-preview"
      onKeyDown={event => {
        if (event.key === 'Escape' && !event.defaultPrevented && view !== 'edit') {
          event.preventDefault()
          onBack()
        }
      }}
      tabIndex={-1}
    >
      <div className="library-preview-head">
        <Button className="library-back" onClick={onBack} size="sm" variant="secondary">
          <ChevronLeft />
          Pages
        </Button>
        <div className="library-preview-title">
          <h1 className="library-preview-name" ref={titleRef} tabIndex={-1}>
            {page.title}
          </h1>
          <p>
            /{page.slug} · {page.format.toUpperCase()} · v{page.version} · {page.botId}
          </p>
        </div>
        <div className="library-preview-steps">
          <Button size="sm" variant="secondary" aria-pressed={view === 'preview'} onClick={() => setView('preview')}>Preview</Button>
          <Button size="sm" variant="secondary" aria-pressed={view === 'source'} onClick={() => setView('source')}>Source</Button>
          {gateway.savePage && (
            <Button size="sm" variant="secondary" aria-pressed={view === 'edit'} onClick={() => { setSaveError(''); setView('edit') }}>
              <Pencil size={13} /> Edit
            </Button>
          )}
          {gateway.getPageRevisions && (
            <Button size="sm" variant="secondary" aria-pressed={view === 'revisions'} onClick={() => setView('revisions')}>
              <History size={13} /> v{page.version}
            </Button>
          )}
        </div>
      </div>

      {saveError && view !== 'edit' && <div className="lib-alert" role="alert">{saveError}</div>}

      <div className="library-markdown-stage">
        {view === 'edit' ? (
          <LivePageEditor
            initial={page}
            saving={saving}
            error={saveError}
            onCancel={() => setView('preview')}
            onSave={input => void handleSave(input)}
          />
        ) : view === 'revisions' ? (
          <div className="lib-revisions">
            {revError ? (
              <div className="lib-page-form-error" role="alert">{revError}</div>
            ) : revisions === null ? (
              <p className="lib-muted">Loading revisions…</p>
            ) : revisions.length === 0 ? (
              <p className="lib-muted">No revisions recorded yet.</p>
            ) : (
              <table className="library-table">
                <thead>
                  <tr>
                    <th>Version</th>
                    <th>Updated by</th>
                    <th>Size</th>
                    <th>Timestamp</th>
                  </tr>
                </thead>
                <tbody>
                  {revisions.map(rev => (
                    <tr key={rev.version}>
                      <td><span className="library-tag">v{rev.version}</span></td>
                      <td>{rev.updatedBy}</td>
                      <td>{rev.bytes.toLocaleString()} B</td>
                      <td>{fmtEpoch(rev.createdAt)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        ) : view === 'source' ? (
          <pre className="library-markdown-source">
            <code>{page.content}</code>
          </pre>
        ) : page.format === 'html' ? (
          <iframe
            className="lib-html-sandbox"
            sandbox=""
            srcDoc={page.content}
            title={page.title}
          />
        ) : (
          <div className="library-markdown-body">
            <MarkdownPreview text={page.content} />
          </div>
        )}
      </div>

      <div className="library-preview-meta">
        <dl>
          <div>
            <dt>Bot</dt>
            <dd>{page.botId}</dd>
          </div>
          <div>
            <dt>Updated</dt>
            <dd>{fmtEpoch(page.updatedAt)}</dd>
          </div>
          {page.summary && (
            <div className="library-preview-path">
              <dt>Summary</dt>
              <dd>{page.summary}</dd>
            </div>
          )}
        </dl>
        <div className="library-preview-actions">
          <CopyButton label="Copy content" text={page.content} />
          {renderUrl && (
            <a className="lib-btn" data-size="sm" data-variant="secondary" href={renderUrl} target="_blank" rel="noreferrer noopener">
              <ExternalLink size={13} /> Open render
            </a>
          )}
          {gateway.savePage && (
            <Button size="sm" variant="secondary" disabled={saving} onClick={() => void togglePin()}>
              <Pin size={13} /> {page.pinned ? 'Unpin' : 'Pin'}
            </Button>
          )}
          {gateway.deletePage && (
            confirmDelete ? (
              <>
                <Button size="sm" variant="secondary" disabled={deleting} onClick={() => setConfirmDelete(false)}>Cancel</Button>
                <Button size="sm" variant="primary" disabled={deleting} onClick={() => void handleDelete()}>
                  {deleting ? 'Deleting…' : 'Confirm delete'}
                </Button>
              </>
            ) : (
              <Button size="sm" variant="ghost" aria-label="Delete page" onClick={() => setConfirmDelete(true)}>
                <Trash2 size={14} />
              </Button>
            )
          )}
        </div>
      </div>
    </div>
  )
}

export default function Page({gateway,go,back,section,folders,intent,workItem,onOpenWork,onReturn,onRemove,active=true}: Omit<PageProps, 'back'> & {
  back?: () => void
  section?: string
  folders?: LibraryFolders
  intent?: { id: string; serial: number }
  workItem?: WorkItem
  onOpenWork?: (item: WorkItem) => void
  onReturn?: () => void
  onRemove?: () => void
  active?: boolean
}) {
  const copy = en
  const api = gateway.destinations
  const index = useItemIndex(api, workItem?.kind !== 'page')
  const livePages = useLivePages(gateway, workItem?.kind !== 'asset')
  const learning = useLearningKnowledge(gateway, !workItem)
  const [notice,setNotice] = useState('')
  const [tab,setTab] = useState<LibraryTab>(workItem?.kind === 'page' || section === 'versions' ? 'pages' : 'all')
  const [queries, setQueries] = useState<Record<LibraryTab, string>>({ all: '', image: '', file: '', link: '', diagram: '', pages: '', learning: '' })
  const [pages, setPages] = useState<Record<ArtifactFilter, number>>({ all: 1, image: 1, file: 1, link: 1, diagram: 1 })
  const [localPreview, setPreview] = useState<null | string>(null)
  const target = workItem?.kind === 'asset'
    ? index.items.find(row => row.id === workItem.id && row.sessionId === workItem.sessionId)
    : undefined
  const preview = target ? assetKey(target) : localPreview
  const [activePageSlug, setActivePageSlug] = useState<null | string>(workItem?.kind === 'page' ? workItem.id : null)
  function showPage(page: LivePage) {
    if (onOpenWork) onOpenWork({ kind: 'page', id: page.slug, label: page.title || page.slug })
    else setActivePageSlug(page.slug)
  }
  const [creatingPage, setCreatingPage] = useState(false)
  const [createSaving, setCreateSaving] = useState(false)
  const [createError, setCreateError] = useState('')
  const [lightbox, setLightbox] = useState(false)
  const [scrollNode, setScrollNode] = useState<HTMLDivElement | null>(null)
  const searchRef = useRef<HTMLInputElement>(null)
  const enlargeRef = useRef<HTMLButtonElement>(null)
  // What opened the preview: its focus returns there when the preview closes.
  const openerRef = useRef<HTMLElement | null>(null)
  const folder = !workItem && folders?.folders.find(f => f.name === (section === 'starred' ? stars : section === 'all' ? intent?.id : ''))
  const items = useMemo(() => {
    if (folder) return index.items.filter(item => folder.keys.includes(assetKey(item)))
    if (!workItem && section === 'library') return index.items.slice(0, 30)
    return index.items
  }, [index.items, folder, section, workItem])

  useRefreshHotkey(() => {
    if (tab === 'pages') void livePages.refresh()
    else if (tab === 'learning') void learning.refresh()
    else void index.refresh()
  }, active)

  const deferredQuery = useDeferredValue(queries[tab])
  const query = deferredQuery.trim().toLowerCase()

  const artifactTab: ArtifactFilter = tab === 'pages' || tab === 'learning' ? 'all' : tab

  const { images, rows } = useMemo(() => {
    const kept = items.filter(
      item => (artifactTab === 'all' || item.kind === artifactTab) && matches(item, query)
    )

    return { images: kept.filter(item => item.kind === 'image'), rows: kept.filter(item => item.kind !== 'image') }
  }, [items, query, artifactTab])

  const filteredLivePages = useMemo(() => {
    const pages = folder ? livePages.items.filter(p => folder.keys.includes(workKey({ kind: 'page', id: p.slug, label: p.title }))) : livePages.items
    if (!query) return pages
    return pages.filter(p =>
      p.title.toLowerCase().includes(query) ||
      p.slug.toLowerCase().includes(query) ||
      p.summary.toLowerCase().includes(query) ||
      p.botId.toLowerCase().includes(query) ||
      p.content.toLowerCase().includes(query)
    )
  }, [livePages.items, query, folder])

  const activeLivePage = useMemo(
    () => (activePageSlug ? livePages.items.find(p => p.slug === activePageSlug) ?? null : null),
    [activePageSlug, livePages.items]
  )

  const counts = useMemo(() => {
    const count = (kind: ArtifactFilter) =>
      kind === 'all' ? items.length : items.filter(item => item.kind === kind).length

    return Object.fromEntries(ARTIFACT_FILTERS.map(kind => [kind, count(kind)])) as Record<ArtifactFilter, number>
  }, [items])

  const pageCount = Math.max(
    1,
    Math.ceil((artifactTab === 'image' ? images : rows).length / (artifactTab === 'image' ? IMAGE_PAGE : TABLE_PAGE))
  )

  const page = Math.min(pages[artifactTab], pageCount)
  const previewIndex = preview ? images.findIndex(item => assetKey(item) === preview) : -1

  // The full-window view lives inside a preview: closing the preview closes it too.
  const closePreview = useCallback(() => {
    if (workItem && onReturn) return onReturn()
    setPreview(null)
    setLightbox(false)
    const opener = openerRef.current
    openerRef.current = null

    // The row that opened it is gone with the preview: the search field is the page's fallback.
    requestAnimationFrame(() => {
      if (opener?.isConnected) {
        opener.focus()

        return
      }

      searchRef.current?.focus()
    })
  }, [workItem, onReturn])

  const openPreview = useCallback((item: ArtifactRecord) => {
    if (onOpenWork) return onOpenWork({ kind: 'asset', id: item.id, sessionId: item.sessionId, label: item.label })
    openerRef.current = document.activeElement instanceof HTMLElement ? document.activeElement : null
    setPreview(assetKey(item))
  }, [onOpenWork])

  const previewDiagram = index.items.find(item => item.kind === 'diagram' && assetKey(item) === preview)
  const previewMarkdown = findPreviewMarkdown(preview, previewIndex, rows)

  // The previewed item left the list (a refresh dropped its chat): close it here, so neither view
  // reopens by itself should the item come back.
  useEffect(() => {
    if (!workItem && !previewDiagram && isPreviewMissing(preview, previewIndex, previewMarkdown)) closePreview()
  }, [workItem,preview,previewIndex,previewMarkdown,previewDiagram,closePreview])
  useEffect(()=>{scrollNode?.scrollTo(0,0)},[scrollNode,tab,page,!!preview])
  useEffect(()=>{setNotice('')},[preview,tab])
  const selectTab = useCallback(
    (next: LibraryTab) => {
      closePreview()
      setActivePageSlug(null)
      setCreatingPage(false)
      setTab(next)
    },
    [closePreview, setTab]
  )

  async function handleCreatePage(input: LivePageInput) {
    if (!gateway.savePage) return
    setCreateSaving(true)
    setCreateError('')
    try {
      const created = await gateway.savePage(input)
      livePages.setItems(curr => [created, ...curr.filter(p => p.slug !== created.slug)])
      setCreatingPage(false)
      showPage(created)
    } catch (err) {
      setCreateError(err instanceof Error ? err.message : 'Failed to create page.')
    } finally {
      setCreateSaving(false)
    }
  }

  const openChat = useCallback((item:ArtifactRecord)=>go('chat',item.sessionId),[go])
  const perform = useCallback(async (action:'open'|'download',{id,sessionId}:ArtifactRecord) => {
    setNotice('')
    try {
      const result = await api?.action('library',action,{id,sessionId})
      if (result?.ok !== true || result.error) throw Error()
    } catch {
      setLightbox(false)
      setNotice(action==='open'?'This item could not be opened.':'Download unavailable.')
    }
  },[api])
  const download = (item:ArtifactRecord) => void perform('download',item)
  const openFileExternal = (item:ArtifactRecord) => void perform('open',item)
  const openItem = (item:ArtifactRecord) => onOpenWork || item.kind === 'diagram' || isMarkdownItem(item) ? openPreview(item) : openFileExternal(item)
  const loading = items.length === 0 && index.refreshing && !index.error
  const isRefreshing = tab === 'pages' ? livePages.refreshing : tab === 'learning' ? learning.refreshing : index.refreshing
  const refresh = (

      <Button
        aria-label={isRefreshing ? copy.refreshing : copy.refresh}
        className="library-refresh"
        data-busy={isRefreshing || undefined}
        disabled={isRefreshing}
        onClick={() => void (tab === 'pages' ? livePages.refresh() : tab === 'learning' ? learning.refresh() : index.refresh())}
        size="icon"
        variant="secondary"
      >
        {isRefreshing ? <Loader/> : <RefreshCw/>}
      </Button>

  )

  const filteredLearning = useMemo(() => {
    if (!query) return learning.items
    return learning.items.filter(item =>
      item.title.toLowerCase().includes(query) ||
      item.summary.toLowerCase().includes(query) ||
      item.tags.some(t => t.toLowerCase().includes(query))
    )
  }, [learning.items, query])

  const searchPlaceholder = tab === 'pages' ? 'Search pages' : tab === 'learning' ? 'Search learning & wiki' : copy.search[tab]
  const search = <label className="library-search">
    <Search size={15}/>
    <input type="search" aria-label={searchPlaceholder} ref={searchRef} placeholder={searchPlaceholder}
      value={queries[tab]} onChange={event=>{
        const value = event.target.value
        setQueries(current=>({...current,[tab]:value}))
        if (tab !== 'pages' && tab !== 'learning') setPages(current=>({...current,[tab]:1}))
      }} onKeyDown={event=>{
        if(event.key==='Escape' && queries[tab]) {
          event.preventDefault();event.stopPropagation()
          setQueries(current=>({...current,[tab]:''}))
          if (tab !== 'pages' && tab !== 'learning') setPages(current=>({...current,[tab]:1}))
        }
      }}/>
  </label>

  const body = (
    <LibraryBody
      images={images}
      onOpenChat={openChat}
      onOpenImage={openPreview}
      onOpenItem={openItem}
      onPage={next => setPages(current => ({ ...current, [artifactTab]: next }))}
      onTab={selectTab}
      page={page}
      rows={rows}
      tab={artifactTab}
    />
  )

  const viewImage =
    previewIndex >= 0 ? { index: previewIndex, items: images, onDownload: download, onOpenChat: openChat } : null

  const tabItems = useMemo(
    () => [
      ...ARTIFACT_FILTERS.map(kind => ({
        id: kind as LibraryTab,
        label: copy.tabs[kind],
        meta: loading || (index.error && !items.length) ? null : counts[kind]
      })),
      ...(livePages.supported
        ? [{
            id: 'pages' as LibraryTab,
            label: copy.pages,
            meta: livePages.refreshing && !livePages.items.length ? null : livePages.items.length
          }]
        : []),
      {
        id: 'learning' as LibraryTab,
        label: 'Learning',
        meta: learning.refreshing && !learning.items.length ? null : learning.items.length
      },
    ],
    [copy.tabs, copy.pages, counts, loading, index.error, items.length, livePages.supported, livePages.refreshing, livePages.items.length, learning.refreshing, learning.items.length]
  )

  return (
    <LibraryAPI.Provider value={api}>
    <section aria-label="Library" className="nd-library library-page">
      {notice && <div className="lib-alert" role="alert">{notice}<Button variant="ghost" aria-label="Dismiss" onClick={()=>setNotice('')}><X/></Button></div>}
      <div className="library-stage page-stage" ref={setScrollNode}>
        {folders?.temporary && <p role="status">Collections and searches are available only for this visit.</p>}
        {folder && <h2>{folder.name}</h2>}
        {workItem && folders && <div className="jg-library-actions">
          {folders.folders.map(f => <Button key={f.name} size="sm" variant="secondary"
            aria-pressed={f.keys.includes(workKey(workItem))} onClick={() => folders.toggle(f.name, workKey(workItem))}>
            {f.keys.includes(workKey(workItem)) ? '✓ ' : '+ '}{f.name}
          </Button>)}
        </div>}
        {!workItem && section === 'saved' && folders && <div className="jg-library-actions">
          <Button size="sm" disabled={!query} onClick={() => folders.search(query)}>
            {folders.searches.includes(query) ? 'Remove search' : 'Save search'}
          </Button>
          {folders.searches.map(q => <Button key={q} size="sm" variant="secondary" onClick={() => setQueries(old => ({ ...old, [tab]: q }))}>{q}</Button>)}
        </div>}
        {!workItem && section === 'versions' && <p>Open a page and select its version number to see earlier revisions.</p>}
        {workItem && !target && !activeLivePage ? (
          isRefreshing ? <p role="status">Loading item…</p> :
            <EmptyState title="Item unavailable" description="Refresh or return to the library." action={refresh} />
        ) : activeLivePage ? (
          <LivePageDetailView
            page={activeLivePage}
            gateway={gateway}
            onBack={() => workItem ? onReturn?.() : setActivePageSlug(null)}
            onUpdated={updated => {
              livePages.setItems(curr => [updated, ...curr.filter(p => p.slug !== updated.slug)])
            }}
            onDeleted={slug => {
              livePages.setItems(curr => curr.filter(p => p.slug !== slug))
              if (workItem) onRemove?.()
              else setActivePageSlug(null)
            }}
          />
        ) : viewImage ? (
          <ImagePreview
            {...viewImage}
            backLabel={workItem ? 'Library' : copy.tabs[artifactTab]}
            enlargeRef={enlargeRef}
            onBack={closePreview}
            onEnlarge={() => setLightbox(true)}
            onIndex={next => images[next] && openPreview(images[next])}
          />
        ) : previewDiagram ? (
          <SavedDiagram key={assetKey(previewDiagram)} asset={previewDiagram} gateway={gateway} close={closePreview} />
        ) : previewMarkdown ? (
          <MarkdownPreviewView
            backLabel={workItem ? 'Library' : copy.tabs[artifactTab]}
            item={previewMarkdown}
            key={assetKey(previewMarkdown)}
            onBack={closePreview}
            onDownload={download}
            onOpenChat={openChat}
            onOpenExternal={openFileExternal}
          />
        ) : target ? (
          <article className="jg-work-file">
            <h2>{target.label}</h2>
            <p>{target.value}</p>
            <div className="jg-plans-actions">
              <Button onClick={() => openFileExternal(target)}>Open {target.kind}</Button>
              {target.kind === 'file' && <Button variant="secondary" onClick={() => download(target)}>Download</Button>}
              <Button variant="secondary" onClick={() => openChat(target)}>Open chat</Button>
            </div>
          </article>
        ) : (
          <>
            {back && <header className="portal-page-header">
              <Button variant="ghost" aria-label="Back" onClick={back}><ChevronLeft/>Back</Button>
            </header>}
            <div className="portal-page-sticky-bar">
              {search}
              <select autoFocus={section === 'types'} aria-label="Library type" value={tab} onChange={event => selectTab(event.target.value as LibraryTab)}>
                {tabItems.map(({id,label,meta}) => (
                  <option key={id} value={id}>{label}{meta !== null ? ' (' + meta + ')' : ''}</option>
                ))}
              </select>
              <div className="lib-tools">
                {tab === 'pages' && gateway.savePage && (
                  <Button
                    size="sm"
                    variant="primary"
                    onClick={() => { setCreateError(''); setCreatingPage(v => !v) }}
                  >
                    <Plus size={14} /> {creatingPage ? 'Close' : 'New page'}
                  </Button>
                )}
                {refresh}
              </div>
            </div>
            {tab === 'pages' ? (
              <div className="lib-pages-section">
                {creatingPage && (
                  <LivePageEditor
                    saving={createSaving}
                    error={createError}
                    onCancel={() => setCreatingPage(false)}
                    onSave={input => void handleCreatePage(input)}
                  />
                )}
                {livePages.error && (
                  <div className="library-error">
                    <EmptyState
                      action={<Button onClick={() => void livePages.refresh()} size="sm" variant="secondary">{copy.retry}</Button>}
                      description={livePages.error}
                      title="Could not load pages"
                    />
                  </div>
                )}
                {livePages.refreshing && livePages.items.length === 0 ? (
                  <LibrarySkeleton label="Loading pages" />
                ) : filteredLivePages.length > 0 ? (
                  <div className="lib-pages-grid">
                    {filteredLivePages.map(p => (
                      <button
                        key={p.pageId}
                        type="button"
                        className="lib-page-card"
                        onClick={() => showPage(p)}
                      >
                        <div className="lib-page-card-head">
                          <span className="library-tag">{p.format === 'html' ? 'HTML' : 'MD'}</span>
                          <span className="lib-page-ver">v{p.version}</span>
                          {p.pinned && <span className="lib-page-pin" title="Pinned"><Pin size={12} /></span>}
                        </div>
                        <strong className="lib-page-card-title">
                          <FileText size={14} /> {p.title}
                        </strong>
                        {p.summary && <p className="lib-page-card-summary">{p.summary}</p>}
                        <span className="lib-page-card-meta">
                          /{p.slug} · {p.botId} · {fmtEpoch(p.updatedAt)}
                        </span>
                      </button>
                    ))}
                  </div>
                ) : !livePages.error && !creatingPage && (
                  query ? (
                    <EmptyState description={copy.noMatchesDescription(queries.pages)} title={copy.noMatchesTitle} />
                  ) : (
                    <EmptyState
                      title="No live pages yet"
                      description="Versioned markdown and sandboxed HTML pages created by you or your bots appear here."
                      action={gateway.savePage ? (
                        <Button size="sm" variant="primary" onClick={() => { setCreateError(''); setCreatingPage(true) }}>
                          <Plus size={14} /> Create first page
                        </Button>
                      ) : undefined}
                    />
                  )
                )}
              </div>
            ) : tab === 'learning' ? (
              <div className="lib-pages-section">
                {learning.error && (
                  <div className="library-error">
                    <EmptyState
                      action={<Button onClick={() => void learning.refresh()} size="sm" variant="secondary">{copy.retry}</Button>}
                      description={learning.error}
                      title="Could not load learning"
                    />
                  </div>
                )}
                {learning.refreshing && learning.items.length === 0 ? (
                  <LibrarySkeleton label="Loading learning and wiki" />
                ) : filteredLearning.length > 0 ? (
                  <div className="lib-pages-grid">
                    {filteredLearning.map(entry => (
                      <article key={entry.id} className="lib-page-card">
                        <div className="lib-page-card-head">
                          <span className="library-tag">{entry.kind === 'wiki' ? 'WIKI' : 'LEARNED'}</span>
                          {entry.tags.slice(0, 2).map(t => <span key={t} className="lib-page-ver">{t}</span>)}
                        </div>
                        <strong className="lib-page-card-title">
                          <FileText size={14} /> {entry.title}
                        </strong>
                        {entry.summary && <p className="lib-page-card-summary">{entry.summary}</p>}
                        {entry.updatedAt > 0 && (
                          <span className="lib-page-card-meta">{fmtEpoch(entry.updatedAt)}</span>
                        )}
                      </article>
                    ))}
                  </div>
                ) : !learning.error && (
                  query ? (
                    <EmptyState description={copy.noMatchesDescription(queries.learning)} title={copy.noMatchesTitle} />
                  ) : (
                    <EmptyState
                      title="No learning entries yet"
                      description="Distilled lessons, preferences, and shared knowledge wiki pages from your agents appear here."
                    />
                  )
                )}
              </div>
            ) : (
              <LibraryState
                body={body}
                error={index.error}
                loading={loading}
                noMatches={query ? queries[tab] : ''}
                onRetry={() => void index.refresh()}
                shown={images.length + rows.length}
              />
            )}
          </>
        )}
      </div>

      {viewImage && lightbox && (
        <ImageLightbox
          {...viewImage}
          onClose={() => setLightbox(false)}
          onIndex={next => images[next] && openPreview(images[next])}
          returnFocus={enlargeRef}
        />
      )}
    </section>
    </LibraryAPI.Provider>
  )
}