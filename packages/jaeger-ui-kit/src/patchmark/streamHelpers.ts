import { BNode, splitTableRow } from "./blocks"
import { applyTailHeal, type TailHeal } from "./heal"
import { renderBlockKindToHtml } from "./html"
import { parseInlines, type ReferenceDef, type RefMap } from "./inline"
import type {
  BlockKind,
  HeadingLevel,
  InlineNode,
  ListItemNode,
  MarkdownBlock,
  StreamOptions,
} from "./types"

export type ResolvedStreamOptions = Required<StreamOptions>

export interface Converted {
  kind: BlockKind | null
  used: Set<string>
  unresolved: Set<string>
}

export interface ConvertContext {
  refmap: RefMap
  /** whether results for persistent (non-forked) closed nodes may be cached */
  cacheable: boolean
  /** true when converting a block in the active streaming tail */
  inTail: boolean
  /** true when converting the last tail unit and the input ends with a non-empty partial line (no trailing `\n`) */
  partialLine: boolean
  healTarget: BNode | null
  heal: TailHeal | null
  used: Set<string>
  unresolved: Set<string>
}

export function unescapePipes(cell: string): string {
  return cell.includes("\\|") ? cell.replace(/\\\|/g, "|") : cell
}

export function matchTask(content: string): { checked: boolean; rest: string } | null {
  if (content.length < 4 || content.charCodeAt(0) !== 0x5b || content.charCodeAt(2) !== 0x5d) return null
  const mark = content[1]!
  if (mark !== " " && mark !== "x" && mark !== "X") return null
  const after = content.charCodeAt(3)
  if (after !== 0x20 && after !== 0x09 && after !== 0x0a) return null
  if (content.slice(3).trim().length === 0) return null
  return { checked: mark !== " ", rest: content.slice(4) }
}

export function makeMarkdownBlock(
  id: number,
  start: number,
  raw: string,
  status: "streaming" | "settled",
  kind: BlockKind,
  used: Set<string>,
  refmap: RefMap,
  liveRaw: string | null,
  lineStarts: number[],
  fed: number,
  options: ResolvedStreamOptions,
): MarkdownBlock {
  const block: MarkdownBlock = { id, start, end: start + raw.length, raw, status, kind }
  if (used.size > 0) {
    const defs: string[] = []
    for (const label of used) {
      const def = refmap.get(label)
      if (!def?.raw) continue
      const defStart =
        def.line !== undefined ? (def.line <= lineStarts.length ? lineStarts[def.line - 1]! : fed) : -1
      if (!options.settleOnComplete && defStart >= start && defStart < block.end) continue
      defs.push(def.raw)
    }
    if (defs.length > 0) block.defs = defs.join("\n")
  }
  if (liveRaw !== null) block.liveRaw = liveRaw
  if (options.renderHtml) block.html = renderBlockKindToHtml(kind, { gfm: options.gfm, math: options.math })
  return block
}

export class BlockConverter {
  private cache = new WeakMap<BNode, { version: number; result: Converted }>()
  private itemCache = new WeakMap<
    BNode,
    { version: number; item: ListItemNode; used: Set<string>; unresolved: Set<string> }
  >()

  constructor(private readonly options: ResolvedStreamOptions) {}

  clearCaches(): void {
    this.cache = new WeakMap()
    this.itemCache = new WeakMap()
  }

  convertUnit(nodes: BNode[], first: number, last: number, ctx: ConvertContext): BlockKind | null {
    if (first === last) return this.convert(nodes[first]!, ctx)
    const blocks: BlockKind[] = []
    for (let k = first; k <= last; k++) {
      const kind = this.convert(nodes[k]!, ctx)
      if (kind) blocks.push(kind)
    }
    return { type: "group", blocks }
  }

  convert(node: BNode, ctx: ConvertContext): BlockKind | null {
    const persistent = ctx.cacheable && !node.open && !node.forked
    if (persistent) {
      const hit = this.cache.get(node)
      if (hit && hit.version === ctx.refmap.size) {
        for (const label of hit.result.used) ctx.used.add(label)
        for (const label of hit.result.unresolved) ctx.unresolved.add(label)
        return hit.result.kind
      }
      const sub: ConvertContext = { ...ctx, used: new Set(), unresolved: new Set() }
      const kind = this.convertUncached(node, sub)
      this.cache.set(node, { version: ctx.refmap.size, result: { kind, used: sub.used, unresolved: sub.unresolved } })
      for (const label of sub.used) ctx.used.add(label)
      for (const label of sub.unresolved) ctx.unresolved.add(label)
      return kind
    }
    return this.convertUncached(node, ctx)
  }

  private inlines(content: string, ctx: ConvertContext): InlineNode[] {
    return parseInlines(content, {
      gfm: this.options.gfm,
      math: this.options.math,
      defs: ctx.refmap as ReadonlyMap<string, ReferenceDef>,
      usedRefs: ctx.used,
      unresolvedRefs: ctx.unresolved,
    })
  }

  private convertUncached(node: BNode, ctx: ConvertContext): BlockKind | null {
    const healHere = ctx.healTarget === node && ctx.heal !== null
    switch (node.type) {
      case "paragraph": {
        if (node.defsOnly) return null
        const content = healHere ? applyTailHeal(node.content, ctx.heal!) : node.content
        return { type: "paragraph", inlines: this.inlines(content, ctx) }
      }
      case "heading": {
        const content = healHere ? applyTailHeal(node.content, ctx.heal!) : node.content
        return { type: "heading", level: node.level as HeadingLevel, inlines: this.inlines(content, ctx) }
      }
      case "thematic_break":
        return { type: "hr" }
      case "code_block":
        return this.convertCodeBlock(node, ctx)
      case "html_block":
        return { type: "html_block", raw: node.literal }
      case "math_block":
        return {
          type: "math",
          source: node.literal.trim(),
          delimiter: node.mathDelimiter === "$" ? "dollar" : "double-dollar",
          complete: node.mathClosed,
        }
      case "block_quote": {
        const blocks: BlockKind[] = []
        for (const child of node.children) {
          const kind = this.convert(child, ctx)
          if (kind) blocks.push(kind)
        }
        return { type: "blockquote", blocks }
      }
      case "list":
        return this.convertList(node, ctx)
      case "table":
        return this.convertTable(node, ctx, healHere)
      case "document":
      case "item":
        return null
    }
  }

  private convertCodeBlock(node: BNode, ctx: ConvertContext): BlockKind | null {
    const literal = node.literal
    const info = node.info
    const words = info ? info.split(/\s+/) : []
    const language = words[0] || undefined
    const meta = language ? info.slice(info.indexOf(language) + language.length).trim() || undefined : undefined
    const complete = node.isFenced ? node.fenceClosed : !node.forked
    if (ctx.inTail && node.isFenced && !complete && literal.length === 0) {
      return null
    }
    const keepTrailingNewline = ctx.inTail && node.isFenced && !complete && !ctx.partialLine
    const source = !keepTrailingNewline && literal.endsWith("\n") ? literal.slice(0, -1) : literal
    const defaultHtmlLiteral = source ? (source.endsWith("\n") && !complete ? source : `${source}\n`) : ""
    const htmlLiteral = literal !== defaultHtmlLiteral ? literal : undefined
    if (language && language.toLowerCase() === "mermaid") {
      return { type: "mermaid", source, complete, ...(htmlLiteral !== undefined ? { htmlLiteral } : {}) }
    }
    return {
      type: "code",
      ...(language ? { language } : {}),
      ...(meta ? { meta } : {}),
      source,
      fence: node.isFenced ? node.fenceChar.repeat(node.fenceLength) : "",
      ...(node.isFenced ? {} : { indented: true }),
      complete,
      ...(htmlLiteral !== undefined ? { htmlLiteral } : {}),
    }
  }

  private convertList(node: BNode, ctx: ConvertContext): BlockKind {
    const ld = node.listData!
    const version = ctx.cacheable ? ctx.refmap.size : -1
    const memo = node.listMemo!
    if (version < 0 || memo.version !== version) {
      memo.version = version
      memo.items = []
      memo.count = 0
      memo.used = new Set()
      memo.unresolved = new Set()
    }
    const ch = node.children
    let closedPrefix = ch.length
    while (closedPrefix > 0 && ch[closedPrefix - 1]!.forked) closedPrefix--
    if (memo.count > closedPrefix) {
      memo.items.length = closedPrefix
      memo.count = closedPrefix
    }
    for (let i = memo.count; i < closedPrefix; i++) {
      memo.items.push(this.convertItemCached(ch[i]!, { ...ctx, used: memo.used, unresolved: memo.unresolved }))
      memo.count = i + 1
    }
    for (const label of memo.used) ctx.used.add(label)
    for (const label of memo.unresolved) ctx.unresolved.add(label)
    const items = (memo.items as ListItemNode[]).slice()
    for (let i = closedPrefix; i < ch.length; i++) {
      items.push(this.convertItemCached(ch[i]!, ctx))
    }
    return {
      type: "list",
      ordered: ld.type === "ordered",
      marker: ld.type === "ordered" ? ld.delimiter! : ld.bulletChar!,
      ...(ld.type === "ordered" ? { start: ld.start! } : {}),
      tight: ld.tight,
      items,
    }
  }

  private convertTable(node: BNode, ctx: ConvertContext, healHere: boolean): BlockKind {
    const width = node.header.length
    const version = ctx.cacheable ? ctx.refmap.size : -1
    const memo = node.tableMemo!
    if (version < 0 || memo.version !== version) {
      memo.version = version
      memo.headers = null
      memo.rows = []
      memo.rawRows = []
      memo.used = new Set()
      memo.unresolved = new Set()
    }
    const parseRow = (split: string[], targetUsed: Set<string>, targetUnresolved: Set<string>): InlineNode[][] => {
      const sub: ConvertContext = { ...ctx, used: targetUsed, unresolved: targetUnresolved }
      const row: InlineNode[][] = []
      for (let c = 0; c < width; c++) row.push(c < split.length ? this.inlines(unescapePipes(split[c]!), sub) : [])
      return row
    }
    if (!memo.headers) {
      memo.headers = parseRow(node.header, memo.used, memo.unresolved)
    }
    const headers = memo.headers as InlineNode[][]
    const trailingBarePipe =
      ctx.inTail && ctx.partialLine && node.rows.length > 0 && node.rows[node.rows.length - 1]!.trim() === "|"
    const rowLen = trailingBarePipe ? node.rows.length - 1 : node.rows.length
    const stableCount = healHere && rowLen > 0 && !trailingBarePipe ? rowLen - 1 : rowLen
    let common = Math.min(memo.rows.length, stableCount)
    while (common > 0 && memo.rawRows[common - 1] !== node.rows[common - 1]) common--
    if (common < memo.rows.length) {
      memo.rows.length = common
      memo.rawRows.length = common
    }
    for (let r = common; r < stableCount; r++) {
      const rowText = node.rows[r]!
      memo.rawRows.push(rowText)
      memo.rows.push(parseRow(splitTableRow(rowText), memo.used, memo.unresolved))
    }
    for (const label of memo.used) ctx.used.add(label)
    for (const label of memo.unresolved) ctx.unresolved.add(label)
    const rows = (memo.rows as InlineNode[][][]).slice()
    if (stableCount < rowLen) {
      const rowText = applyTailHeal(node.rows[rowLen - 1]!, ctx.heal!)
      rows.push(parseRow(splitTableRow(rowText), ctx.used, ctx.unresolved))
    }
    return { type: "table", align: node.align, headers, rows }
  }

  private convertItemCached(item: BNode, ctx: ConvertContext): ListItemNode {
    if (!ctx.cacheable || item.forked) return this.convertItem(item, ctx)
    const version = ctx.refmap.size
    const hit = this.itemCache.get(item)
    if (hit && hit.version === version) {
      for (const label of hit.used) ctx.used.add(label)
      for (const label of hit.unresolved) ctx.unresolved.add(label)
      return hit.item
    }
    const sub: ConvertContext = { ...ctx, used: new Set(), unresolved: new Set() }
    const result = this.convertItem(item, sub)
    this.itemCache.set(item, { version, item: result, used: sub.used, unresolved: sub.unresolved })
    for (const label of sub.used) ctx.used.add(label)
    for (const label of sub.unresolved) ctx.unresolved.add(label)
    return result
  }

  private convertItem(item: BNode, ctx: ConvertContext): ListItemNode {
    const blocks: BlockKind[] = []
    let checked: boolean | undefined
    const children = item.children
    for (let i = 0; i < children.length; i++) {
      const child = children[i]!
      if (i === 0 && this.options.gfm && child.type === "paragraph" && !child.defsOnly) {
        const task = matchTask(child.content)
        if (task) {
          checked = task.checked
          const content = task.rest
          const leadingBr = /^[ ]+\n/.test(content)
          const leadingWs = leadingBr ? "" : (content.match(/^[ \t]+(?=[^\s])/)?.[0] ?? "")
          const healed = ctx.healTarget === child && ctx.heal ? applyTailHeal(content, ctx.heal) : content
          const inlines = this.inlines(healed, ctx)
          if (leadingBr) {
            inlines.unshift({ type: "br" })
          } else if (leadingWs && inlines.length > 0) {
            if (inlines[0]!.type === "text") {
              inlines[0] = { type: "text", text: leadingWs + inlines[0]!.text }
            } else {
              inlines.unshift({ type: "text", text: leadingWs })
            }
          }
          blocks.push({ type: "paragraph", inlines })
          continue
        }
      }
      const kind = this.convert(child, ctx)
      if (kind) blocks.push(kind)
    }
    return { ...(checked !== undefined ? { checked } : {}), blocks }
  }
}
