// P2-6: Pure model for the Diff / Turn Review Pane (unified diff parsing, file filtering,
// find-in-diff matching, large-diff folding, and inline line-comment prompt formatting).

export type ReviewFileStatus = 'added' | 'deleted' | 'modified' | 'renamed';

export type ReviewDiffLineKind = 'context' | 'add' | 'del' | 'meta';

export type ReviewDiffLine = {
  kind: ReviewDiffLineKind;
  oldLine: number | null;
  newLine: number | null;
  text: string;
};

export type ReviewHunk = {
  id: string;
  header: string;
  oldStart: number;
  newStart: number;
  lines: ReviewDiffLine[];
};

export type ReviewFileDiff = {
  path: string;
  oldPath?: string;
  status: ReviewFileStatus;
  added: number;
  removed: number;
  hunks: ReviewHunk[];
  totalLines: number;
  tooLarge: boolean;
  /** True when the file appeared in changedFiles but had no unified diff body (e.g. binary or untracked). */
  noInlineDiff?: boolean;
};

export type ReviewDiffSummary = {
  fileCount: number;
  added: number;
  removed: number;
};

export type ReviewCommentSide = 'new' | 'old';

export type ReviewLineComment = {
  id: string;
  path: string;
  line: number;
  side: ReviewCommentSide;
  body: string;
  createdAt: number;
};

export const LARGE_DIFF_LINE_THRESHOLD = 600;

const HUNK_HEADER_RE = /^@@\s+-(\d+)(?:,(\d+))?\s+\+(\d+)(?:,(\d+))?\s+@@(.*)$/;

function stripDiffPrefix(raw: string): string {
  const trimmed = raw.trim().replace(/^"(.*)"$/, '$1');
  if (trimmed === '/dev/null') return '/dev/null';
  return trimmed.replace(/^[ab]\//, '');
}

/**
 * Parse a standard git unified diff into per-file structured hunks and line numbers.
 * Any paths present in fallbackFiles that do not appear in unifiedDiff are appended
 * as summary-only entries with noInlineDiff: true.
 */
export function parseUnifiedDiff(
  unifiedDiff: string,
  fallbackFiles: string[] = [],
  largeThreshold: number = LARGE_DIFF_LINE_THRESHOLD,
): ReviewFileDiff[] {
  const files: ReviewFileDiff[] = [];
  const seenPaths = new Set<string>();
  const raw = (unifiedDiff || '').replace(/\r\n/g, '\n');

  if (raw.trim()) {
    const lines = raw.split('\n');
    let current: ReviewFileDiff | null = null;
    let currentHunk: ReviewHunk | null = null;
    let oldLine = 0;
    let newLine = 0;
    let hunkSeq = 0;
    let sawDevNullOld = false;
    let sawDevNullNew = false;

    const finalizeFile = () => {
      if (!current) return;
      if (sawDevNullOld && !sawDevNullNew) current.status = 'added';
      else if (sawDevNullNew && !sawDevNullOld) current.status = 'deleted';
      current.totalLines = current.hunks.reduce((acc, h) => acc + h.lines.length, 0);
      current.tooLarge = current.totalLines > largeThreshold;
      if (current.path) {
        files.push(current);
        seenPaths.add(current.path);
      }
      current = null;
      currentHunk = null;
      hunkSeq = 0;
      sawDevNullOld = false;
      sawDevNullNew = false;
    };

    for (let i = 0; i < lines.length; i++) {
      const line = lines[i];

      if (line.startsWith('diff --git ')) {
        finalizeFile();
        const match = /^diff --git\s+(?:"?a\/(.+?)"?)\s+(?:"?b\/(.+?)"?)$/.exec(line);
        const oldP = match ? match[1] : '';
        const newP = match ? match[2] : line.slice('diff --git '.length).trim();
        current = {
          path: newP || oldP,
          ...(oldP && newP && oldP !== newP ? { oldPath: oldP } : {}),
          status: oldP && newP && oldP !== newP ? 'renamed' : 'modified',
          added: 0,
          removed: 0,
          hunks: [],
          totalLines: 0,
          tooLarge: false,
        };
        continue;
      }

      if (!current && line.startsWith('--- ')) {
        const oldP = stripDiffPrefix(line.slice(4));
        sawDevNullOld = oldP === '/dev/null';
        current = {
          path: sawDevNullOld ? '' : oldP,
          status: sawDevNullOld ? 'added' : 'modified',
          added: 0,
          removed: 0,
          hunks: [],
          totalLines: 0,
          tooLarge: false,
        };
        continue;
      }

      if (!current) continue;

      if (line.startsWith('new file mode ')) {
        current.status = 'added';
        continue;
      }
      if (line.startsWith('deleted file mode ')) {
        current.status = 'deleted';
        continue;
      }
      if (line.startsWith('rename from ')) {
        current.oldPath = line.slice('rename from '.length).trim();
        current.status = 'renamed';
        continue;
      }
      if (line.startsWith('rename to ')) {
        current.path = line.slice('rename to '.length).trim();
        current.status = 'renamed';
        continue;
      }
      if (line.startsWith('Binary files ') || line === 'GIT binary patch') {
        current.noInlineDiff = true;
        continue;
      }
      if (line.startsWith('--- ') && !currentHunk) {
        const oldP = stripDiffPrefix(line.slice(4));
        if (oldP === '/dev/null') sawDevNullOld = true;
        else if (!current.path) current.path = oldP;
        continue;
      }
      if (line.startsWith('+++ ') && !currentHunk) {
        const newP = stripDiffPrefix(line.slice(4));
        if (newP === '/dev/null') sawDevNullNew = true;
        else current.path = newP;
        continue;
      }

      const hunkMatch = HUNK_HEADER_RE.exec(line);
      if (hunkMatch) {
        oldLine = Number.parseInt(hunkMatch[1], 10);
        newLine = Number.parseInt(hunkMatch[3], 10);
        hunkSeq += 1;
        currentHunk = {
          id: 'hunk-' + hunkSeq,
          header: line,
          oldStart: oldLine,
          newStart: newLine,
          lines: [],
        };
        current.hunks.push(currentHunk);
        continue;
      }

      if (!currentHunk) continue;

      if (line.startsWith('+')) {
        current.added += 1;
        currentHunk.lines.push({ kind: 'add', oldLine: null, newLine, text: line.slice(1) });
        newLine += 1;
      } else if (line.startsWith('-')) {
        current.removed += 1;
        currentHunk.lines.push({ kind: 'del', oldLine, newLine: null, text: line.slice(1) });
        oldLine += 1;
      } else if (line.startsWith(' ')) {
        currentHunk.lines.push({ kind: 'context', oldLine, newLine, text: line.slice(1) });
        oldLine += 1;
        newLine += 1;
      } else if (line.startsWith('\\')) {
        currentHunk.lines.push({ kind: 'meta', oldLine: null, newLine: null, text: line });
      }
    }

    finalizeFile();
  }

  for (const rawPath of fallbackFiles) {
    const p = rawPath.trim();
    if (!p || seenPaths.has(p)) continue;
    seenPaths.add(p);
    files.push({
      path: p,
      status: 'modified',
      added: 0,
      removed: 0,
      hunks: [],
      totalLines: 0,
      tooLarge: false,
      noInlineDiff: true,
    });
  }

  return files;
}

export function summarizeReviewDiff(files: ReviewFileDiff[]): ReviewDiffSummary {
  let added = 0;
  let removed = 0;
  for (const f of files) {
    added += f.added;
    removed += f.removed;
  }
  return { fileCount: files.length, added, removed };
}

export function filterReviewFiles(files: ReviewFileDiff[], query: string): ReviewFileDiff[] {
  const q = query.trim().toLowerCase();
  if (!q) return files;
  return files.filter(
    (f) => f.path.toLowerCase().includes(q) || (f.oldPath ? f.oldPath.toLowerCase().includes(q) : false),
  );
}

export type DiffFindMatch = { hunkId: string; lineIndex: number };

export function findInDiffLines(file: ReviewFileDiff | null, query: string): DiffFindMatch[] {
  const q = query.trim().toLowerCase();
  if (!file || !q) return [];
  const matches: DiffFindMatch[] = [];
  for (const hunk of file.hunks) {
    for (let idx = 0; idx < hunk.lines.length; idx++) {
      if (hunk.lines[idx].text.toLowerCase().includes(q)) {
        matches.push({ hunkId: hunk.id, lineIndex: idx });
      }
    }
  }
  return matches;
}

export function statusBadgeLabel(status: ReviewFileStatus): string {
  switch (status) {
    case 'added': return 'A';
    case 'deleted': return 'D';
    case 'renamed': return 'R';
    default: return 'M';
  }
}

export function formatReviewCommentsPrompt(
  comments: ReviewLineComment[],
  opts?: { checkpointLabel?: string },
): string {
  const valid = comments
    .map((c) => ({ ...c, body: c.body.trim() }))
    .filter((c) => c.path.trim() !== '' && c.body !== '');
  if (valid.length === 0) return '';

  const byFile = new Map<string, ReviewLineComment[]>();
  for (const c of valid) {
    const list = byFile.get(c.path) ?? [];
    list.push(c);
    byFile.set(c.path, list);
  }

  const header = opts?.checkpointLabel
    ? 'Please address these diff review comments (checkpoint: ' + opts.checkpointLabel + '):'
    : 'Please address these diff review comments:';

  const sections: string[] = [header];
  const paths = Array.from(byFile.keys()).sort((a, b) => a.localeCompare(b));
  for (const path of paths) {
    const list = byFile.get(path)!.slice().sort((a, b) => a.line - b.line || a.createdAt - b.createdAt);
    sections.push('\n' + path + ':');
    for (const c of list) {
      const sideTag = c.side === 'old' ? 'old L' + c.line : 'L' + c.line;
      sections.push('- [' + sideTag + '] ' + c.body);
    }
  }
  return sections.join('\n');
}
