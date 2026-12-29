// Pure view-state precedence helper shared by Empty / Loading / Error UI components.

export type ViewStateKind = 'loading' | 'error' | 'empty' | 'ready';

export function resolveViewState(input: {
  loading?: boolean;
  error?: string | null;
  empty?: boolean;
}): ViewStateKind {
  if (input.loading) return 'loading';
  if (input.error && input.error.trim().length > 0) return 'error';
  if (input.empty) return 'empty';
  return 'ready';
}
