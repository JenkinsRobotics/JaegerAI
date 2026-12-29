import { describe, it } from 'node:test';
import assert from 'node:assert/strict';
import {
  buildReviewFeedbackPayload,
  countCommentsByFile,
  deleteReviewComment,
  parseUnifiedReviewDiff,
  upsertReviewComment,
} from './reviewCommentsModel.ts';
import { fetchReviewDiff, submitReviewFeedback } from '../gateway/reviewFeedback.ts';

const SAMPLE_DIFF = [
  'diff --git a/src/app.ts b/src/app.ts',
  '--- a/src/app.ts',
  '+++ b/src/app.ts',
  '@@ -10,3 +10,4 @@ export function run() {',
  ' const a = 1;',
  '-const b = 2;',
  '+const b = 3;',
  '+const c = a + b;',
  ' return c;',
].join('\n');

describe('reviewCommentsModel', () => {
  it('parses unified diff hunks and anchors line numbers by side', () => {
    const files = parseUnifiedReviewDiff(SAMPLE_DIFF);
    assert.equal(files.length, 1);
    assert.equal(files[0].path, 'src/app.ts');
    assert.equal(files[0].additions, 2);
    assert.equal(files[0].deletions, 1);
    const lines = files[0].hunks[0].lines;
    assert.equal(lines[0].kind, 'context');
    assert.equal(lines[0].anchorLine, 10);
    assert.equal(lines[1].kind, 'del');
    assert.equal(lines[1].anchorLine, 11);
    assert.equal(lines[2].kind, 'add');
    assert.equal(lines[2].anchorLine, 11);
    assert.equal(lines[3].kind, 'add');
    assert.equal(lines[3].anchorLine, 12);
  });

  it('adds, edits, deletes, counts, and serializes structured feedback', () => {
    let comments = upsertReviewComment([], {
      file: 'src/app.ts',
      line: 11,
      side: 'add',
      body: 'Use a named constant instead of magic number 3.',
    }, 1000);
    assert.equal(comments.length, 1);
    const id = comments[0].id;

    comments = upsertReviewComment(comments, {
      id,
      file: 'src/app.ts',
      line: 11,
      side: 'add',
      body: 'Extract 3 into DEFAULT_RETRY_COUNT.',
    }, 2000);
    assert.equal(comments.length, 1);
    assert.equal(comments[0].body, 'Extract 3 into DEFAULT_RETRY_COUNT.');
    assert.equal(comments[0].updatedAt, 2000);

    comments = upsertReviewComment(comments, {
      file: 'src/other.ts',
      line: 4,
      side: 'del',
      body: 'Keep this guard.',
    }, 3000);
    assert.deepEqual(countCommentsByFile(comments), { 'src/app.ts': 1, 'src/other.ts': 1 });

    const payload = buildReviewFeedbackPayload(comments, 'Two quick cleanups before merge.', {
      sessionId: 'sess-42',
    });
    assert.equal(payload.sessionId, 'sess-42');
    assert.equal(payload.summary, 'Two quick cleanups before merge.');
    assert.deepEqual(payload.comments, [
      { file: 'src/app.ts', line: 11, side: 'add', body: 'Extract 3 into DEFAULT_RETRY_COUNT.' },
      { file: 'src/other.ts', line: 4, side: 'del', body: 'Keep this guard.' },
    ]);
    assert.ok(payload.formattedPrompt.includes('src/app.ts:11 (+new)'));
    assert.ok(payload.formattedPrompt.includes('src/other.ts:4 (-old)'));

    const remaining = deleteReviewComment(comments, id);
    assert.equal(remaining.length, 1);
    assert.equal(remaining[0].file, 'src/other.ts');
  });
});

describe('reviewFeedback gateway adapter', () => {
  it('submits to primary /v1/work/review/feedback when available', async () => {
    const calls: string[] = [];
    const mockFetch: typeof fetch = async (input) => {
      calls.push(String(input));
      return new Response(JSON.stringify({ ok: true }), { status: 200 });
    };
    const payload = buildReviewFeedbackPayload(
      [{ id: '1', file: 'a.ts', line: 5, side: 'add', body: 'Fix typo', createdAt: 1 }],
      'Looks close',
      { sessionId: 's1' },
    );
    const res = await submitReviewFeedback(payload, mockFetch);
    assert.equal(res.delivered, true);
    assert.equal(res.via, 'work_review_feedback');
    assert.deepEqual(calls, ['/v1/work/review/feedback']);
  });

  it('falls back to /v1/sessions/{id}/steer when primary returns 404', async () => {
    const calls: string[] = [];
    const mockFetch: typeof fetch = async (input) => {
      const url = String(input);
      calls.push(url);
      if (url === '/v1/work/review/feedback') return new Response('{}', { status: 404 });
      return new Response(JSON.stringify({ ok: true, steered: true }), { status: 200 });
    };
    const payload = buildReviewFeedbackPayload(
      [{ id: '1', file: 'a.ts', line: 5, side: 'add', body: 'Fix typo', createdAt: 1 }],
      '',
      { sessionId: 's1' },
    );
    const res = await submitReviewFeedback(payload, mockFetch);
    assert.equal(res.delivered, true);
    assert.equal(res.via, 'session_steer');
    assert.deepEqual(calls, ['/v1/work/review/feedback', '/v1/sessions/s1/steer']);
  });

  it('degrades gracefully to draft fallback when both endpoints are unavailable', async () => {
    const mockFetch: typeof fetch = async () => new Response('{}', { status: 404 });
    const payload = buildReviewFeedbackPayload(
      [{ id: '1', file: 'a.ts', line: 5, side: 'add', body: 'Fix typo', createdAt: 1 }],
      'Summary',
    );
    const res = await submitReviewFeedback(payload, mockFetch);
    assert.equal(res.delivered, false);
    assert.equal(res.via, 'draft_fallback');
    assert.equal(res.endpointUnavailable, true);
    assert.ok(res.fallbackDraft?.includes('a.ts:5'));

    const diffRes = await fetchReviewDiff(undefined, mockFetch);
    assert.equal(diffRes.ok, false);
    assert.equal(diffRes.unavailable, true);
  });
});
