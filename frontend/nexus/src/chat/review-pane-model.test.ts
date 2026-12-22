import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  parseUnifiedDiff,
  summarizeReviewDiff,
  filterReviewFiles,
  findInDiffLines,
  formatReviewCommentsPrompt,
  statusBadgeLabel,
  type ReviewLineComment,
} from './review-pane-model.ts';

const SAMPLE_DIFF = [
  'diff --git a/src/app.ts b/src/app.ts',
  'index 1111111..2222222 100644',
  '--- a/src/app.ts',
  '+++ b/src/app.ts',
  '@@ -10,4 +10,5 @@ export function run() {',
  '   const a = 1;',
  '-  const b = 2;',
  '+  const b = 3;',
  '+  const c = 4;',
  '   return a + b;',
  'diff --git a/src/new-file.ts b/src/new-file.ts',
  'new file mode 100644',
  '--- /dev/null',
  '+++ b/src/new-file.ts',
  '@@ -0,0 +1,2 @@',
  '+export const created = true;',
  '+export const version = 1;',
  'diff --git a/src/old.ts b/src/old.ts',
  'deleted file mode 100644',
  '--- a/src/old.ts',
  '+++ /dev/null',
  '@@ -1,2 +0,0 @@',
  '-export const legacy = true;',
  '-export const unused = 0;',
].join('\n');

test('parseUnifiedDiff extracts files, statuses, counts, and old/new line numbers', () => {
  const files = parseUnifiedDiff(SAMPLE_DIFF);
  assert.equal(files.length, 3);

  const [mod, added, del] = files;
  assert.equal(mod.path, 'src/app.ts');
  assert.equal(mod.status, 'modified');
  assert.equal(mod.added, 2);
  assert.equal(mod.removed, 1);
  assert.equal(mod.hunks.length, 1);
  assert.deepEqual(
    mod.hunks[0].lines.map((l) => [l.kind, l.oldLine, l.newLine, l.text]),
    [
      ['context', 10, 10, '  const a = 1;'],
      ['del', 11, null, '  const b = 2;'],
      ['add', null, 11, '  const b = 3;'],
      ['add', null, 12, '  const c = 4;'],
      ['context', 12, 13, '  return a + b;'],
    ],
  );

  assert.equal(added.path, 'src/new-file.ts');
  assert.equal(added.status, 'added');
  assert.equal(added.added, 2);
  assert.equal(added.removed, 0);

  assert.equal(del.path, 'src/old.ts');
  assert.equal(del.status, 'deleted');
  assert.equal(del.added, 0);
  assert.equal(del.removed, 2);

  assert.deepEqual(summarizeReviewDiff(files), { fileCount: 3, added: 4, removed: 3 });
  assert.equal(statusBadgeLabel('added'), 'A');
  assert.equal(statusBadgeLabel('deleted'), 'D');
  assert.equal(statusBadgeLabel('renamed'), 'R');
  assert.equal(statusBadgeLabel('modified'), 'M');
});

test('parseUnifiedDiff appends fallback changedFiles without duplicating parsed files', () => {
  const files = parseUnifiedDiff(SAMPLE_DIFF, ['src/app.ts', 'assets/logo.png', '']);
  assert.equal(files.length, 4);
  const extra = files[3];
  assert.equal(extra.path, 'assets/logo.png');
  assert.equal(extra.noInlineDiff, true);
  assert.equal(extra.hunks.length, 0);
});

test('parseUnifiedDiff flags files exceeding the large diff line threshold', () => {
  const files = parseUnifiedDiff(SAMPLE_DIFF, [], 3);
  assert.equal(files[0].tooLarge, true);
  assert.equal(files[1].tooLarge, false);
});

test('filterReviewFiles and findInDiffLines match case-insensitively', () => {
  const files = parseUnifiedDiff(SAMPLE_DIFF);
  assert.deepEqual(filterReviewFiles(files, 'NEW').map((f) => f.path), ['src/new-file.ts']);
  assert.equal(filterReviewFiles(files, '').length, 3);

  const matches = findInDiffLines(files[0], 'CONST B');
  assert.equal(matches.length, 2);
  assert.deepEqual(matches, [
    { hunkId: 'hunk-1', lineIndex: 1 },
    { hunkId: 'hunk-1', lineIndex: 2 },
  ]);
  assert.deepEqual(findInDiffLines(files[0], '   '), []);
});

test('formatReviewCommentsPrompt groups comments by file and sorts by line number', () => {
  const comments: ReviewLineComment[] = [
    { id: 'c1', path: 'src/b.ts', line: 42, side: 'new', body: 'Check null guard here', createdAt: 2 },
    { id: 'c2', path: 'src/a.ts', line: 12, side: 'old', body: 'Why was this removed?', createdAt: 3 },
    { id: 'c3', path: 'src/a.ts', line: 5, side: 'new', body: 'Prefer const', createdAt: 1 },
    { id: 'c4', path: 'src/a.ts', line: 9, side: 'new', body: '   ', createdAt: 4 },
  ];
  const prompt = formatReviewCommentsPrompt(comments, { checkpointLabel: 'turn-3' });
  assert.equal(
    prompt,
    [
      'Please address these diff review comments (checkpoint: turn-3):',
      '',
      'src/a.ts:',
      '- [L5] Prefer const',
      '- [old L12] Why was this removed?',
      '',
      'src/b.ts:',
      '- [L42] Check null guard here',
    ].join('\n'),
  );
  assert.equal(formatReviewCommentsPrompt([]), '');
});
