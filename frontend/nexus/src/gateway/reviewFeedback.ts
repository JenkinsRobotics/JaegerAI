// Typed gateway adapter for line-anchored code review diff & feedback submission.
// Lives in src/gateway/ to keep all backend HTTP calls behind the gateway boundary.

import type { StructuredReviewFeedback } from '../work/reviewCommentsModel.ts';

export interface ReviewDiffResult {
  ok: boolean;
  unifiedDiff: string;
  source: 'session' | 'work_review' | 'none';
  unavailable?: boolean;
  error?: string;
}

export interface SubmitReviewFeedbackResult {
  delivered: boolean;
  via: 'work_review_feedback' | 'session_steer' | 'draft_fallback';
  endpointUnavailable?: boolean;
  message: string;
  fallbackDraft?: string;
}

export async function fetchReviewDiff(
  sessionId?: string,
  fetchImpl: typeof fetch = fetch,
): Promise<ReviewDiffResult> {
  const cleanSid = (sessionId || '').trim();
  const url = cleanSid
    ? '/v1/sessions/' + encodeURIComponent(cleanSid) + '/diff'
    : '/v1/work/review/diff';

  try {
    const res = await fetchImpl(url, { cache: 'no-store' });
    if (res.status === 404 || res.status === 405 || res.status === 501) {
      return {
        ok: false,
        unifiedDiff: '',
        source: 'none',
        unavailable: true,
        error: cleanSid
          ? 'Session diff endpoint is unavailable for this session.'
          : 'Work review diff endpoint is not yet enabled on this gateway (paste a unified diff or enter a session ID).',
      };
    }
    const body = (await res.json().catch(() => ({}))) as Record<string, unknown>;
    if (!res.ok) {
      return {
        ok: false,
        unifiedDiff: '',
        source: 'none',
        error: typeof body.error === 'string' ? body.error : 'Failed to load diff (' + res.status + ').',
      };
    }
    const rawDiff =
      (typeof body.unified_diff === 'string' && body.unified_diff) ||
      (typeof body.unifiedDiff === 'string' && body.unifiedDiff) ||
      (typeof body.shadow_diff === 'string' && body.shadow_diff) ||
      (typeof body.diff === 'string' && body.diff) ||
      '';
    return {
      ok: true,
      unifiedDiff: rawDiff,
      source: cleanSid ? 'session' : 'work_review',
    };
  } catch (err) {
    return {
      ok: false,
      unifiedDiff: '',
      source: 'none',
      error: err instanceof Error ? err.message : 'Network error loading diff.',
    };
  }
}

async function responseBody(res: Response): Promise<Record<string, unknown>> {
  const body: unknown = await res.json().catch(() => null);
  return body && typeof body === 'object' && !Array.isArray(body) ? body as Record<string, unknown> : {};
}

export async function submitReviewFeedback(
  payload: StructuredReviewFeedback,
  fetchImpl: typeof fetch = fetch,
): Promise<SubmitReviewFeedbackResult> {
  // 1. Primary structured endpoint (proposed backend hook: POST /v1/work/review/feedback)
  try {
    const res = await fetchImpl('/v1/work/review/feedback', {
      method: 'POST',
      cache: 'no-store',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        session_id: payload.sessionId || null,
        summary: payload.summary,
        comments: payload.comments,
      }),
    });
    const body = await responseBody(res);
    if (res.ok && body.ok !== false) {
      return {
        delivered: true,
        via: 'work_review_feedback',
        message: 'Sent ' + payload.comments.length + ' review comment(s) to the agent.',
      };
    }
    if (!res.ok && res.status !== 404 && res.status !== 405 && res.status !== 501) {
      throw new Error(typeof body.error === 'string' ? body.error : 'Review feedback rejected (' + res.status + ').');
    }
  } catch (err) {
    if (!(err instanceof TypeError)) {
      throw err;
    }
  }

  // 2. Fallback to existing POST /v1/sessions/{session_id}/steer when a sessionId is provided
  if (payload.sessionId) {
    try {
      const steerRes = await fetchImpl(
        '/v1/sessions/' + encodeURIComponent(payload.sessionId) + '/steer',
        {
          method: 'POST',
          cache: 'no-store',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ prompt: payload.formattedPrompt, existing_only: false }),
        },
      );
      const body = await responseBody(steerRes);
      if (steerRes.ok && body.ok !== false) {
        return {
          delivered: true,
          via: 'session_steer',
          message: 'Delivered ' + payload.comments.length + ' comment(s) to session ' + payload.sessionId + '.',
        };
      }
    } catch (err) {
      if (!(err instanceof TypeError)) throw err;
    }
  }

  // 3. Graceful degrade: keep the structured prompt for the chat draft and copyable panel
  return {
    delivered: false,
    via: 'draft_fallback',
    endpointUnavailable: true,
    message: 'Feedback was not delivered. It is available as a chat draft and can be copied below.',
    fallbackDraft: payload.formattedPrompt,
  };
}
