/** Keep owner-only entry points explicit so the Gateway route audit checks both destinations. */
export function pluginOwnerPage(id: string, page: string, loaded: boolean): string | undefined {
  if (!loaded) return undefined;
  if (id === 'avatar-production' && page === 'record') return '/v1/plugins/avatar-production/record';
  if (id === 'youtube-publisher' && page === 'studio') return '/v1/plugins/youtube-publisher/studio';
  return undefined;
}

/** Feature cards must not call a workflow endpoint until its service is available. */
export function workflowActive(plugins: unknown, id: string): boolean {
  return Array.isArray(plugins) && plugins.some(row =>
    row?.id === id && row.installed !== false && row.enabled === true && row.loaded === true);
}
