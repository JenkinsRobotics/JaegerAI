import type { BlockParser, BNode } from "./blocks"
import { applyTailHeal, computeTailHeal, type TailHeal } from "./heal"
import type { RefMap } from "./inline"
import {
  BlockConverter,
  makeMarkdownBlock,
  type ConvertContext,
  type ResolvedStreamOptions,
} from "./streamHelpers"
import type { BlockKind, BlockPatch, MarkdownBlock } from "./types"

// A partial line that is only `-`/`=` (with optional surrounding spaces) would turn the paragraph above into a
// setext heading for a frame, before it grows into a list item or thematic break. Always hold it.
export const RE_SETEXT_CANDIDATE = /^[ \t]*(?:-+|=+)[ \t]*$/
export const RE_OPEN_FENCE_CANDIDATE = /^[ \t]{0,3}(?:`{3,}[^`\n]*|~{3,}[^\n]*)$/

/**
 * If the last line holds only a bare block opener (`-`, `*`, `+`, `##`, `12.`, `>`, ```` ``` ````, `$$`), hold that
 * line back until its first content character or newline arrives. Prevents 1-frame paragraph-to-heading/list pops.
 */
export function splitPendingMarker(text: string): { visible: string; held: string } {
  const lastNl = text.lastIndexOf("\n")
  const lineStart = lastNl + 1
  const tailLine = text.slice(lineStart)
  if (!tailLine || tailLine.length > 12) return { visible: text, held: "" }

  const trimmed = tailLine.trim()
  if (!trimmed) return { visible: text, held: "" }

  const first = trimmed.charCodeAt(0)
  if (
    first === 0x23 /* # */ ||
    first === 0x60 /* ` */ ||
    first === 0x7e /* ~ */ ||
    first === 0x2d /* - */ ||
    first === 0x2a /* * */ ||
    first === 0x5f /* _ */ ||
    first === 0x24 /* $ */ ||
    first === 0x3d /* = */
  ) {
    let allSame = true
    for (let i = 1; i < trimmed.length; i++) {
      if (trimmed.charCodeAt(i) !== first) {
        allSame = false
        break
      }
    }
    if (allSame) {
      const maxHold = first === 0x23 ? 6 : first === 0x60 || first === 0x7e ? 3 : 2
      if (trimmed.length <= maxHold) return { visible: text.slice(0, lineStart), held: tailLine }
    }
  }

  if (trimmed === "+" || trimmed === "•" || trimmed === ">" || trimmed === "\\[") {
    return { visible: text.slice(0, lineStart), held: tailLine }
  }

  let d = 0
  while (d < trimmed.length && trimmed.charCodeAt(d) >= 0x30 && trimmed.charCodeAt(d) <= 0x39) d++
  if (d > 0) {
    const rest = trimmed.slice(d)
    if (rest === "" || rest === "." || rest === ")") return { visible: text.slice(0, lineStart), held: tailLine }
  }

  return { visible: text, held: "" }
}

export function holdTailMarker(
  partial: string,
  inOpenFencedCode: boolean,
  holdPendingMarkers: boolean,
): { visible: string; held: string } {
  let visible = partial
  if (visible.endsWith("\r")) visible = visible.slice(0, -1)
  if (!visible) return { visible: "", held: "" }
  if (RE_SETEXT_CANDIDATE.test(visible)) {
    return { visible: "", held: visible }
  }
  if (!holdPendingMarkers) {
    return { visible, held: "" }
  }
  if (!inOpenFencedCode && RE_OPEN_FENCE_CANDIDATE.test(visible)) {
    return { visible: "", held: visible }
  }
  return splitPendingMarker(visible)
}

const VOID_TAGS = new Set([
  "area",
  "base",
  "br",
  "col",
  "embed",
  "hr",
  "img",
  "input",
  "link",
  "meta",
  "param",
  "source",
  "track",
  "wbr",
])
const RE_TAG = /<(\/?)([A-Za-z][A-Za-z0-9-]*)\b(?:[^>"']|"[^"]*"|'[^']*')*?(\/?)>/g

/** Open minus closed (non-void) tags in an HTML block */
export function htmlBalance(node: BNode): number {
  if (node.type !== "html_block") return 0
  if (node.htmlBlockType <= 5) return 0
  const html = (node.open ? node.content : node.literal).replace(/<!--[\s\S]*?(?:-->|$)/g, "")
  let balance = 0
  for (const m of html.matchAll(RE_TAG)) {
    if (m[3] || VOID_TAGS.has(m[2]!.toLowerCase())) continue
    balance += m[1] ? -1 : 1
  }
  return balance
}

/** Index of the last node in the display unit starting at `first`, or -1 if an HTML group is still open */
export function groupEndIndex(nodes: BNode[], first: number, groupHtmlBlocks: boolean): number {
  if (!groupHtmlBlocks) return first
  let balance = htmlBalance(nodes[first]!)
  if (balance <= 0) return first
  for (let k = first + 1; k < nodes.length; k++) {
    balance += htmlBalance(nodes[k]!)
    if (balance <= 0) return k
  }
  return -1
}

export function resolveTailHeal(
  tip: BNode,
  healEnabled: boolean,
): { healTarget: BNode | null; heal: TailHeal | null } {
  if (!healEnabled || (tip.type !== "paragraph" && tip.type !== "heading" && tip.type !== "table")) {
    return { healTarget: null, heal: null }
  }
  const content = tip.type === "table" ? (tip.rows[tip.rows.length - 1] ?? "") : tip.content
  if (!content) return { healTarget: null, heal: null }
  const h = computeTailHeal(content)
  if (h.strip > 0 || h.append) {
    return { healTarget: tip, heal: h }
  }
  return { healTarget: null, heal: null }
}

export function reconcileTailBlocks(
  blocks: MarkdownBlock[],
  oldSettledCount: number,
  prevTail: MarkdownBlock[],
  nextBlocks: MarkdownBlock[],
  nextIdRef: { n: number },
): BlockPatch[] {
  const patches: BlockPatch[] = []
  for (let j = 0; j < nextBlocks.length; j++) {
    const index = oldSettledCount + j
    let block = nextBlocks[j]!
    const prev = prevTail[j]
    if (prev) {
      block.id = prev.id
      if (block.status === "settled") {
        patches.push({ op: "finalize", id: block.id, index, block })
      } else if (
        prev.raw === block.raw &&
        prev.liveRaw === block.liveRaw &&
        prev.status === block.status &&
        prev.defs === block.defs
      ) {
        block = prev
      } else {
        patches.push({ op: "replace", id: block.id, index, block })
      }
    } else {
      block.id = nextIdRef.n++
      patches.push({ op: "append", block })
      if (block.status === "settled") patches.push({ op: "finalize", id: block.id, index, block })
    }
    nextBlocks[j] = block
  }
  if (prevTail.length > nextBlocks.length) {
    patches.push({ op: "truncate", keepCount: oldSettledCount + nextBlocks.length })
  }
  blocks.length = oldSettledCount
  for (const block of nextBlocks) blocks.push(block)
  return patches
}

export interface SettledMeta {
  docIndex: number
  lastIndex: number
  unresolved: Set<string>
}

export function collectTouchedRefBlocks(
  parser: BlockParser,
  waiting: Map<string, Set<number>>,
  refsSeen: number,
  provisional: string[],
  tailRefsAdded: string[],
): { touched: number[]; nextRefsSeen: number } {
  const added = parser.refsAdded
  if (refsSeen >= added.length && tailRefsAdded.length === 0 && provisional.length === 0) {
    return { touched: [], nextRefsSeen: refsSeen }
  }
  const touched = new Set<number>()
  for (const label of provisional) {
    const set = waiting.get(label)
    if (set) for (const idx of set) touched.add(idx)
  }
  for (let i = refsSeen; i < added.length; i++) {
    const set = waiting.get(added[i]!)
    if (!set) continue
    for (const idx of set) touched.add(idx)
    waiting.delete(added[i]!)
  }
  for (const label of tailRefsAdded) {
    const set = waiting.get(label)
    if (!set) continue
    for (const idx of set) touched.add(idx)
  }
  return {
    touched: [...touched].sort((a, b) => a - b),
    nextRefsSeen: added.length,
  }
}

export function registerWaitingLabels(
  waiting: Map<string, Set<number>>,
  idx: number,
  unresolved: Set<string>,
  used: Set<string>,
  refmap: RefMap,
): void {
  for (const label of unresolved) {
    let set = waiting.get(label)
    if (!set) waiting.set(label, (set = new Set()))
    set.add(idx)
  }
  for (const label of used) {
    if (!refmap.has(label)) {
      let set = waiting.get(label)
      if (!set) waiting.set(label, (set = new Set()))
      set.add(idx)
    }
  }
}

export interface TailBuildInput {
  parser: BlockParser
  settledNodes: number
  lines: string[]
  lineStarts: number[]
  fed: number
  options: ResolvedStreamOptions
  converter: BlockConverter
  visible: string
  preFork: { fork: BlockParser; tip: BNode } | null
  joinLines: (from: number, to: number) => string
  joinTail: (from: number, to: number) => string
}

export function buildTailBlocks(
  input: TailBuildInput,
): { blocks: MarkdownBlock[]; refmap: RefMap | null; refsAdded: string[] } {
  const { parser, settledNodes, lines, lineStarts, fed, options, converter, visible, preFork, joinLines, joinTail } = input
  const children = parser.doc.children
  const last = children[children.length - 1]
  const openChild = last && last.open ? last : null
  const openIndex = openChild ? children.length - 1 : -1
  if (settledNodes >= children.length && !visible) {
    return { blocks: [], refmap: null, refsAdded: [] }
  }

  let fork: BlockParser
  let tip: BNode
  if (preFork) {
    fork = preFork.fork
    tip = preFork.tip
  } else {
    fork = parser.fork()
    if (visible) fork.incorporateLine(visible)
    tip = fork.tip
    fork.finish()
  }

  const { healTarget, heal } = resolveTailHeal(tip, options.heal)
  const lineCount = lines.length
  const tailNodes = children.slice(settledNodes, openChild ? openIndex : children.length)
  for (const node of fork.doc.children.slice(openChild && openIndex < settledNodes ? 1 : 0)) tailNodes.push(node)

  const units: Array<{ first: number; last: number; kind: BlockKind; ctx: ConvertContext }> = []
  let first = 0
  while (first < tailNodes.length) {
    let last = groupEndIndex(tailNodes, first, options.groupHtmlBlocks)
    if (last < 0) last = tailNodes.length - 1
    const isLastUnit = last === tailNodes.length - 1
    const ctx: ConvertContext = {
      refmap: fork.refmap,
      cacheable: fork.refmap.size === parser.refmap.size,
      inTail: true,
      partialLine: isLastUnit && visible.length > 0,
      healTarget,
      heal,
      used: new Set(),
      unresolved: new Set(),
    }
    const kind = converter.convertUnit(tailNodes, first, last, ctx)
    if (kind) units.push({ first, last, kind, ctx })
    first = last + 1
  }

  const out: MarkdownBlock[] = []
  for (let u = 0; u < units.length; u++) {
    const { first: f, last: l, kind, ctx } = units[u]!
    const node = tailNodes[f]!
    const end = tailNodes[l]!
    const isLastVisUnit = u === units.length - 1
    let raw: string
    let start: number
    if (node.startLine > lineCount) {
      start = fed
      raw = visible
    } else {
      start = lineStarts[node.startLine - 1]!
      if (isLastVisUnit && (!options.settleOnComplete || l === tailNodes.length - 1)) {
        raw = joinTail(node.startLine, lineCount) + visible
      } else {
        const nextStart = !isLastVisUnit ? tailNodes[units[u + 1]!.first]!.startLine - 1 : end.endLine
        const endLine = !options.settleOnComplete ? Math.min(nextStart, lineCount) : Math.min(end.endLine, lineCount)
        raw = joinLines(node.startLine, endLine) + (end.endLine > lineCount ? visible : "")
      }
    }
    const liveRaw = heal !== null && isLastVisUnit && healTarget !== null ? applyTailHeal(raw, heal) : null
    out.push(
      makeMarkdownBlock(-1, start, raw, "streaming", kind, ctx.used, fork.refmap, liveRaw, lineStarts, fed, options),
    )
  }
  return { blocks: out, refmap: fork.refmap, refsAdded: fork.refsAdded }
}
