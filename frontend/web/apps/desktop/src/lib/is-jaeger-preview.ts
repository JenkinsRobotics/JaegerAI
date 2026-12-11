export function isJaegerPreview(): boolean {
  return typeof window !== 'undefined' &&
    (window as Window & { __JAEGER_CLEANROOM__?: boolean }).__JAEGER_CLEANROOM__ === true
}
