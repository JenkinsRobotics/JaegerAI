// Match the scopes implemented by derive_permission_pattern and _rule_matches.
// A directory prefix is literal. Inserting a wildcard would silently change its scope.
export function ruleError(pattern: string): string {
  const separator = pattern.indexOf(':')
  const tool = pattern.slice(0, separator).toLowerCase()
  const value = pattern.slice(separator + 1)
  if (separator < 1 || /\s/.test(tool) || !value || value !== value.trim()) {
    return 'Use tool:scope, for example shell:pytest or write_file:/project/docs.'
  }
  if (pattern.length > 180) return 'Shorten the rule to 180 characters or fewer.'
  if (value === '*') return ''
  if (value.includes('*')) return 'Use a literal scope. Only a single * matches the entire tool.'
  if (['write_file', 'edit_file', 'delete_file'].includes(tool)) return ''
  if (tool === 'remote_exec') return ''
  if (tool === 'shell') {
    return /[\s/]/.test(value) || value.length > 40 ? 'Enter just the command name, up to 40 characters.' : ''
  }
  return 'This tool supports whole-tool rules only. Review the scope before using tool:*.'
}
