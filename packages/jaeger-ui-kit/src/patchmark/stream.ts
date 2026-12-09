import { BlockParser, BNode } from "./blocks"
import type { RefMap } from "./inline"
import {
  buildTailBlocks,
  collectTouchedRefBlocks,
  groupEndIndex,
  holdTailMarker,
  reconcileTailBlocks,
  registerWaitingLabels,
  splitPendingMarker,
  type SettledMeta,
} from "./blockScanner"
import {
  BlockConverter,
  makeMarkdownBlock,
  type ConvertContext,
  type ResolvedStreamOptions,
} from "./streamHelpers"
import type { BlockPatch, MarkdownBlock, StreamFrame, StreamOptions } from "./types"

export { splitPendingMarker }

export class PatchmarkStream {
  private readonly options: ResolvedStreamOptions
  private readonly converter: BlockConverter
  private text = ""
  private parser!: BlockParser
  /** offset just past the last complete line */
  private fed = 0
  /** text after the last complete line */
  private partial = ""
  private lineStarts: number[] = []
  /** complete lines, without and with their terminators */
  private lines: string[] = []
  private lineRaw: string[] = []
  private tailRaw: { startLine: number; upTo: number; text: string } | null = null
  private finished = false
  private blocks: MarkdownBlock[] = []
  private settledCount = 0
  private settledNodes = 0
  private settledMeta: SettledMeta[] = []
  private waiting = new Map<string, Set<number>>()
  private refsSeen = 0
  private provisionalRefs: string[] = []
  private nextIdRef = { n: 0 }
  private disallowMath = new Set<number>()

  constructor(options: StreamOptions = {}) {
    this.options = {
      gfm: options.gfm ?? true,
      math: options.math ?? true,
      heal: options.heal ?? true,
      holdPendingMarkers: options.holdPendingMarkers ?? true,
      settleOnComplete: options.settleOnComplete ?? true,
      groupHtmlBlocks: options.groupHtmlBlocks ?? false,
      renderHtml: options.renderHtml ?? false,
    }
    this.converter = new BlockConverter(this.options)
    this.resetState()
  }

  private resetState() {
    this.text = ""
    this.disallowMath = new Set()
    this.parser = new BlockParser({ gfm: this.options.gfm, math: this.options.math }, this.disallowMath)
    this.fed = 0
    this.partial = ""
    this.lineStarts = []
    this.lines = []
    this.lineRaw = []
    this.tailRaw = null
    this.finished = false
    this.blocks = []
    this.settledCount = 0
    this.settledNodes = 0
    this.settledMeta = []
    this.waiting = new Map()
    this.refsSeen = 0
    this.provisionalRefs = []
    this.converter.clearCaches()
  }

  /** Reset the stream to empty state */
  reset(): void {
    this.resetState()
    this.nextIdRef.n = 0
  }

  getBlocks(): ReadonlyArray<MarkdownBlock> {
    return this.blocks
  }

  getText(): string {
    return this.text
  }

  /** Append a streaming delta chunk */
  append(delta: string): StreamFrame {
    if (!delta) return this.emptyFrame()
    if (this.finished) return this.update(this.text + delta, { streaming: true })
    this.text += delta
    this.partial += delta
    return this.step(true)
  }

  /** Finalize the stream: flush held markers and settle every block */
  finalize(): StreamFrame {
    return this.update(this.text, { streaming: false })
  }

  /** Declarative update: prefix appends are incremental; anything else re-parses and patches the difference */
  update(text: string, opts: { streaming?: boolean } = {}): StreamFrame {
    const streaming = opts.streaming ?? true
    if (this.finished || !text.startsWith(this.text)) {
      if (this.finished && text === this.text) return this.emptyFrame()
      return this.rebuild(text, streaming)
    }
    if (text.length === this.text.length && streaming && this.blocks.length > 0) return this.emptyFrame()
    this.partial += text.slice(this.text.length)
    this.text = text
    return this.step(streaming)
  }

  private emptyFrame(): StreamFrame {
    return {
      text: this.text,
      settledOffset: this.settledOffset(),
      blocks: this.blocks,
      patches: [],
      heldMarker: "",
      charsScanned: 0,
    }
  }

  private settledOffset(): number {
    if (this.settledCount === 0) return 0
    return this.blocks[this.settledCount - 1]!.end
  }

  private rebuild(text: string, streaming: boolean): StreamFrame {
    const previous = this.blocks
    this.resetState()
    this.text = text
    this.partial = text
    const frame = this.step(streaming)
    const next = this.blocks
    let keep = 0
    while (
      keep < previous.length &&
      keep < next.length &&
      previous[keep]!.status === "settled" &&
      next[keep]!.status === "settled" &&
      previous[keep]!.raw === next[keep]!.raw &&
      previous[keep]!.start === next[keep]!.start &&
      previous[keep]!.defs === next[keep]!.defs
    ) {
      next[keep] = previous[keep]!
      keep++
    }
    for (let i = keep; i < next.length; i++) next[i] = { ...next[i]!, id: this.nextIdRef.n++ }
    const patches: BlockPatch[] = []
    if (keep < previous.length) patches.push({ op: "truncate", keepCount: keep })
    for (let i = keep; i < next.length; i++) {
      patches.push({ op: "append", block: next[i]! })
      if (next[i]!.status === "settled") patches.push({ op: "finalize", id: next[i]!.id, index: i, block: next[i]! })
    }
    return { ...frame, blocks: next, patches }
  }

  private step(streaming: boolean): StreamFrame {
    const before = this.fed
    this.feedCompleteLines(streaming)
    let partial = this.partial

    if (!streaming) {
      if (partial.length > 0) {
        this.pushLine(partial.endsWith("\r") ? partial.slice(0, -1) : partial, partial)
        this.parser.incorporateLine(this.lines[this.lines.length - 1]!)
        this.partial = ""
        partial = ""
      }
      this.parser.finish()
      while (this.parser.unclosedMathAt) this.reparse(true)
      this.finished = true
    } else if (this.parser.unclosedMathAt) {
      this.reparse(false)
    }

    const oldSettledCount = this.settledCount
    const prevTail = this.blocks.slice(oldSettledCount)
    const nextBlocks: MarkdownBlock[] = []
    const newSettledMeta: SettledMeta[] = []

    let held = ""
    let visible = ""
    let preFork: { fork: BlockParser; tip: BNode } | null = null
    if (streaming) {
      const inOpenFencedCode = this.parser.tip.type === "code_block" && this.parser.tip.isFenced
      const tailHold = holdTailMarker(partial, inOpenFencedCode, this.options.holdPendingMarkers)
      held = tailHold.held
      visible = tailHold.visible
    }
    const ensureFork = () => {
      if (!preFork) {
        const fork = this.parser.fork()
        if (visible) fork.incorporateLine(visible)
        const tip = fork.tip
        fork.finish()
        preFork = { fork, tip }
      }
      return preFork
    }

    // 1. Newly settled top-level blocks (or groups of them)
    const children = this.parser.doc.children
    while (this.settledNodes < children.length) {
      const first = this.settledNodes
      const grouped = groupEndIndex(children, first, this.options.groupHtmlBlocks)
      if (grouped < 0 && streaming) break
      const last = grouped < 0 ? children.length - 1 : grouped
      const node = children[first]!
      const isLast = last === children.length - 1
      const early =
        this.options.settleOnComplete &&
        first === last &&
        node.open &&
        isLast &&
        streaming &&
        (node.type === "heading" || node.type === "thematic_break")
      let open = false
      for (let k = first; k <= last; k++) if (children[k]!.open) open = true
      if (open && !early) break
      if (!this.options.settleOnComplete && streaming) {
        let hasVisibleAfter = false
        for (let m = last + 1; m < children.length; m++) {
          if (!children[m]!.open && !children[m]!.defsOnly) {
            hasVisibleAfter = true
            break
          }
        }
        if (!hasVisibleAfter) {
          const lastChild = children[children.length - 1]
          const openAfter = lastChild && lastChild.open && children.length - 1 > last ? lastChild : null
          if (!openAfter && !visible) break
          const mayBeDef =
            (openAfter && openAfter.type === "paragraph" && openAfter.content.charCodeAt(0) === 0x5b) ||
            (!openAfter && /^[ \t]{0,3}\[/.test(visible))
          if (mayBeDef) {
            const { fork } = ensureFork()
            if (!fork.doc.children.some((n) => !n.defsOnly)) break
          }
        }
      }
      const ctx: ConvertContext = {
        refmap: this.parser.refmap,
        cacheable: true,
        inTail: false,
        partialLine: false,
        healTarget: null,
        heal: null,
        used: new Set(),
        unresolved: new Set(),
      }
      const kind = this.converter.convertUnit(children, first, last, ctx)
      if (kind) {
        const end = children[last]!
        const rawEndLine = !this.options.settleOnComplete
          ? last + 1 < children.length
            ? children[last + 1]!.startLine - 1
            : this.lines.length
          : end.open
            ? this.lines.length
            : end.endLine
        const raw = this.joinLines(node.startLine, rawEndLine)
        nextBlocks.push(
          makeMarkdownBlock(
            -1,
            this.lineStarts[node.startLine - 1]!,
            raw,
            "settled",
            kind,
            ctx.used,
            this.parser.refmap,
            null,
            this.lineStarts,
            this.fed,
            this.options,
          ),
        )
        newSettledMeta.push({ docIndex: first, lastIndex: last, unresolved: ctx.unresolved })
      }
      this.settledNodes = last + 1
      if (early) break
    }

    // 2. The streaming tail
    let tailRefmap: RefMap | null = null
    let tailRefsAdded: string[] = []
    if (streaming) {
      const tail = buildTailBlocks({
        parser: this.parser,
        settledNodes: this.settledNodes,
        lines: this.lines,
        lineStarts: this.lineStarts,
        fed: this.fed,
        options: this.options,
        converter: this.converter,
        visible,
        preFork,
        joinLines: (from, to) => this.joinLines(from, to),
        joinTail: (from, to) => this.joinTail(from, to),
      })
      tailRefmap = tail.refmap
      tailRefsAdded = tail.refsAdded
      for (const block of tail.blocks) nextBlocks.push(block)
    }

    // 3. Reconcile against the previous tail and emit patches
    const patches = reconcileTailBlocks(this.blocks, oldSettledCount, prevTail, nextBlocks, this.nextIdRef)
    for (const meta of newSettledMeta) {
      const index = this.settledMeta.length
      this.settledMeta.push(meta)
      for (const label of meta.unresolved) {
        let set = this.waiting.get(label)
        if (!set) this.waiting.set(label, (set = new Set()))
        set.add(index)
      }
    }
    this.settledCount = oldSettledCount + newSettledMeta.length

    // 4. Reference definitions that arrived after the blocks that use them: patch those blocks
    this.backfillRefs(patches, tailRefmap, tailRefsAdded)

    return {
      text: this.text,
      settledOffset: this.settledOffset(),
      blocks: this.blocks,
      patches,
      heldMarker: held,
      charsScanned: this.fed - before + partial.length,
    }
  }

  private backfillRefs(patches: BlockPatch[], tailRefmap: RefMap | null, tailRefsAdded: string[]) {
    const provisional = this.provisionalRefs
    this.provisionalRefs = tailRefsAdded
    const { touched, nextRefsSeen } = collectTouchedRefBlocks(
      this.parser,
      this.waiting,
      this.refsSeen,
      provisional,
      tailRefsAdded,
    )
    this.refsSeen = nextRefsSeen
    if (touched.length === 0) return

    const refmap = tailRefmap ?? this.parser.refmap
    for (const idx of touched) {
      const meta = this.settledMeta[idx]!
      const ctx: ConvertContext = {
        refmap,
        cacheable: false,
        inTail: false,
        partialLine: false,
        healTarget: null,
        heal: null,
        used: new Set(),
        unresolved: new Set(),
      }
      const kind = this.converter.convertUnit(this.parser.doc.children, meta.docIndex, meta.lastIndex, ctx)
      if (!kind) continue
      const old = this.blocks[idx]!
      const updated = makeMarkdownBlock(
        old.id,
        old.start,
        old.raw,
        "settled",
        kind,
        ctx.used,
        refmap,
        null,
        this.lineStarts,
        this.fed,
        this.options,
      )
      meta.unresolved = ctx.unresolved
      registerWaitingLabels(this.waiting, idx, ctx.unresolved, ctx.used, this.parser.refmap)
      let patchedInFrame = false
      for (const p of patches) {
        if (p.op !== "truncate" && p.block.id === updated.id) {
          p.block = updated
          patchedInFrame = true
        }
      }
      if (patchedInFrame) {
        this.blocks[idx] = updated
      } else if (
        old.defs !== updated.defs ||
        old.html !== updated.html ||
        JSON.stringify(old.kind) !== JSON.stringify(updated.kind)
      ) {
        this.blocks[idx] = updated
        patches.push({ op: "replace", id: updated.id, index: idx, block: updated })
      }
    }
  }

  /** Raw source of complete lines `from`..`to` (1-based, inclusive) */
  private joinLines(from: number, to: number): string {
    if (to < from) return ""
    if (from === to) return this.lineRaw[from - 1]!
    let out = ""
    for (let i = from - 1; i < to; i++) out += this.lineRaw[i]!
    return out
  }

  private pushLine(line: string, raw: string) {
    this.lineStarts.push(this.fed)
    this.lines.push(line)
    this.lineRaw.push(raw)
    this.fed += raw.length
  }

  private feedCompleteLines(streaming: boolean) {
    const partial = this.partial
    const len = partial.length
    let pos = 0
    while (pos < len) {
      let idx = partial.indexOf("\n", pos)
      const cr = partial.indexOf("\r", pos)
      if (cr >= 0 && (idx < 0 || cr < idx)) idx = cr
      if (idx < 0) break
      let term = 1
      if (partial.charCodeAt(idx) === 0x0d) {
        if (idx + 1 < len) term = partial.charCodeAt(idx + 1) === 0x0a ? 2 : 1
        else if (streaming) break
      }
      this.pushLine(partial.slice(pos, idx), partial.slice(pos, idx + term))
      this.parser.incorporateLine(this.lines[this.lines.length - 1]!)
      pos = idx + term
      if (this.parser.unclosedMathAt) this.reparse(false)
    }
    if (pos > 0) this.partial = partial.slice(pos)
  }

  /** An unclosed `$$` block is not math after all: re-read the document with that opener disabled */
  private reparse(finish: boolean) {
    while (this.parser.unclosedMathAt) {
      this.disallowMath.add(this.parser.unclosedMathAt)
      const parser = new BlockParser({ gfm: this.options.gfm, math: this.options.math }, this.disallowMath)
      for (let i = 0; i < this.lines.length; i++) {
        parser.incorporateLine(this.lines[i]!)
        if (parser.unclosedMathAt) break
      }
      if (!parser.unclosedMathAt && finish) parser.finish()
      this.parser = parser
      this.converter.clearCaches()
    }
    this.refsSeen = Math.min(this.refsSeen, this.parser.refsAdded.length)
  }

  /** Lines `from`..`to` joined, extending the previous flush's join when the open block is the same */
  private joinTail(from: number, to: number): string {
    const cached = this.tailRaw
    if (cached && cached.startLine === from && cached.upTo <= to) {
      if (cached.upTo < to) {
        cached.text += this.joinLines(cached.upTo + 1, to)
        cached.upTo = to
      }
      return cached.text
    }
    const text = this.joinLines(from, to)
    this.tailRaw = { startLine: from, upTo: to, text }
    return text
  }
}

export function createMarkdownStream(options?: StreamOptions): PatchmarkStream {
  return new PatchmarkStream(options)
}
