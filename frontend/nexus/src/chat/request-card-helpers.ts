// Pure helpers for the scoped approval card (Allow once / Allow for session / Allow always / Deny).
import type { RequestApprovalChoice } from '../gateway/index.ts';
import type { OpenRequest } from './state.ts';

const CANONICAL_CHOICE_ORDER: readonly RequestApprovalChoice[] = ['approve', 'allow_session', 'allow_always', 'deny'];

export const APPROVAL_SCOPE_META: Record<RequestApprovalChoice, { label: string; hint: string }> = {
  approve: { label: 'Allow once', hint: 'Approve this single action only.' },
  allow_session: { label: 'Allow for session', hint: 'Auto-approve matching actions until this session ends.' },
  allow_always: { label: 'Allow always', hint: 'Save a persistent allow rule for matching actions.' },
  deny: { label: 'Deny', hint: 'Reject this action.' },
};

/** Resolves the ordered list of approval choices offered for a pending request. */
export function approvalChoicesFor(request: OpenRequest): RequestApprovalChoice[] {
  if (!request.choices || request.choices.length === 0) return [...CANONICAL_CHOICE_ORDER];
  const allowed = new Set<RequestApprovalChoice>(request.choices);
  const ordered = CANONICAL_CHOICE_ORDER.filter((choice) => allowed.has(choice));
  return ordered.length > 0 ? ordered : ['approve', 'deny'];
}
