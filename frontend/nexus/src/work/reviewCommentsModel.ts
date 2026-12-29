// Line-anchored code diff review model for WorkReview.
// Parses unified diffs, anchors comments to { file, line, side }, and serializes
// structured feedback for the gateway adapter or agent follow-up prompt.

export type DiffLineSide = 'add' | 'del' | 'context';

export interface ParsedDiffLine {
  kind: DiffLineSide | 'meta';
  oldLine: number | null;
  newLine: number | null;
  /** Primary line number used when anchoring comments. */
  anchorLine: number | null;
  text: string;
}

export interface ParsedDiffHunk {
  id: string;
  header: string;
  lines: ParsedDiffLine[];
}

export interface ParsedDiffFile {
  path: string;
  additions: number;
  deletions: number;
  hunks: ParsedDiffHunk[];
}

export interface AnchoredReviewComment {
  id: string;
  file: string;
  line: number;
  side: DiffLineSide;
  body: string;
  createdAt: number;
  updatedAt?: number;
}

export interface StructuredReviewComment {
  file: string;
  line: number;
  side: DiffLineSide;
  body: string;
}

export interface StructuredReviewFeedback {
  sessionId?: string;
  summary: string;
  comments: StructuredReviewComment[];
  formattedPrompt: string;
}

const HUNK_RE = /^@@\s+-(\d+)(?:,\d+)?\s+\+(\d+)(?:,\d+)?\s+@@(.*)$/;

const HUNK_COUNTS_RE = /^@@\s+-\d+(?:,(\d+))?\s+\+\d+(?:,(\d+))?\s+@@/;

function stripDiffPrefix(raw: string): string {
  const trimmed = raw.trim();
  if (trimmed.startsWith('a/') || trimmed.startsWith('b/')) return trimmed.slice(2);
  return trimmed;
}

export function parseUnifiedReviewDiff(unifiedDiff: string): ParsedDiffFile[] {
  const text = (unifiedDiff || '').replace(/\r\n/g, '\n');
  if (!text.trim()) return [];

  const lines = text.split('\n');
  const files: ParsedDiffFile[] = [];
  let currentFile: ParsedDiffFile | null = null;
  let currentHunk: ParsedDiffHunk | null = null;
  let oldLine = 0;
  let newLine = 0;
  let hunkSeq = 0;
  let oldRemaining = 0;
  let newRemaining = 0;

  const ensureFile = (path: string): ParsedDiffFile => {
    const clean = stripDiffPrefix(path) || 'untitled';
    if (!currentFile || currentFile.path !== clean) {
      currentFile = { path: clean, additions: 0, deletions: 0, hunks: [] };
      files.push(currentFile);
      currentHunk = null;
    }
    return currentFile;
  };

  for (const raw of lines) {
    if (raw.startsWith('diff --git ')) {
      const parts = raw.split(/\s+/);
      const bPath = parts[3] ? stripDiffPrefix(parts[3]) : '';
      currentFile = { path: bPath || 'untitled', additions: 0, deletions: 0, hunks: [] };
      files.push(currentFile);
      currentHunk = null;
      continue;
    }
    if (raw.startsWith('--- ')) {
      continue;
    }
    if (raw.startsWith('+++ ')) {
      const p = raw.slice(4).trim();
      if (p && p !== '/dev/null') {
        if (currentFile && currentFile.hunks.length === 0) {
          currentFile.path = stripDiffPrefix(p);
        } else {
          ensureFile(p);
        }
      }
      continue;
    }

    const hunkMatch = HUNK_RE.exec(raw);
    if (hunkMatch) {
      const file = currentFile ?? ensureFile('patch');
      oldLine = Number(hunkMatch[1]);
      newLine = Number(hunkMatch[2]);
      const counts = HUNK_COUNTS_RE.exec(raw);
      oldRemaining = counts?.[1] !== undefined ? Number(counts[1]) : 1;
      newRemaining = counts?.[2] !== undefined ? Number(counts[2]) : 1;
      hunkSeq += 1;
      currentHunk = { id: 'hunk-' + hunkSeq, header: raw, lines: [] };
      file.hunks.push(currentHunk);
      continue;
    }

    if (!currentHunk || !currentFile) continue;

    if (raw.startsWith('+')) {
      newRemaining -= 1;
      currentFile.additions += 1;
      currentHunk.lines.push({
        kind: 'add',
        oldLine: null,
        newLine,
        anchorLine: newLine,
        text: raw.slice(1),
      });
      newLine += 1;
    } else if (raw.startsWith('-')) {
      oldRemaining -= 1;
      currentFile.deletions += 1;
      currentHunk.lines.push({
        kind: 'del',
        oldLine,
        newLine: null,
        anchorLine: oldLine,
        text: raw.slice(1),
      });
      oldLine += 1;
    } else if (raw.startsWith(' ') || (raw === '' && (oldRemaining > 0 || newRemaining > 0))) {
      // Empty physical lines inside a hunk are blank context lines. Once the hunk's
      // declared line counts are exhausted, newlines only terminate or separate hunks.
      oldRemaining -= 1;
      newRemaining -= 1;
      currentHunk.lines.push({
        kind: 'context',
        oldLine,
        newLine,
        anchorLine: newLine,
        text: raw.slice(1),
      });
      oldLine += 1;
      newLine += 1;
    } else if (raw.startsWith('\\')) {
      currentHunk.lines.push({
        kind: 'meta',
        oldLine: null,
        newLine: null,
        anchorLine: null,
        text: raw,
      });
    }
  }

  return files.filter((f) => f.hunks.length > 0);
}

export function commentAnchorKey(file: string, line: number, side: DiffLineSide): string {
  return file + ':' + side + ':' + line;
}

export function upsertReviewComment(
  comments: readonly AnchoredReviewComment[],
  input: { id?: string; file: string; line: number; side: DiffLineSide; body: string },
  now = Date.now(),
): AnchoredReviewComment[] {
  const body = input.body.trim();
  if (!body) return [...comments];
  if (input.id) {
    return comments.map((c) => (c.id === input.id ? { ...c, body, updatedAt: now } : c));
  }
  const id = 'rc-' + now.toString(36) + '-' + Math.random().toString(36).slice(2, 7);
  return [
    ...comments,
    {
      id,
      file: input.file,
      line: input.line,
      side: input.side,
      body,
      createdAt: now,
    },
  ];
}

export function deleteReviewComment(
  comments: readonly AnchoredReviewComment[],
  id: string,
): AnchoredReviewComment[] {
  return comments.filter((c) => c.id !== id);
}

export function countCommentsByFile(comments: readonly AnchoredReviewComment[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const c of comments) {
    counts[c.file] = (counts[c.file] ?? 0) + 1;
  }
  return counts;
}

export function buildReviewFeedbackPayload(
  comments: readonly AnchoredReviewComment[],
  summary: string,
  options?: { sessionId?: string },
): StructuredReviewFeedback {
  const cleanSummary = summary.trim();
  const structured: StructuredReviewComment[] = comments
    .filter((c) => c.body.trim().length > 0)
    .map((c) => ({
      file: c.file,
      line: c.line,
      side: c.side,
      body: c.body.trim(),
    }));

  const promptLines: string[] = ['Code review feedback:'];
  if (cleanSummary) {
    promptLines.push('', 'Summary: ' + cleanSummary);
  }
  if (structured.length > 0) {
    promptLines.push('', 'Line-anchored comments:');
    for (const c of structured) {
      const sideTag = c.side === 'add' ? '+new' : c.side === 'del' ? '-old' : 'ctx';
      promptLines.push('- ' + c.file + ':' + c.line + ' (' + sideTag + '): ' + c.body);
    }
  }

  return {
    ...(options?.sessionId ? { sessionId: options.sessionId } : {}),
    summary: cleanSummary,
    comments: structured,
    formattedPrompt: promptLines.join('\n'),
  };
}
