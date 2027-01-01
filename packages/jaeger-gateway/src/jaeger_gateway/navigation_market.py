from pathlib import Path

from jaeger_skills import STARTER_SKILLS, parse_frontmatter

from .workflow_catalog import LEGACY_ALIASES


def read_market(store, params, *, extensions=None, plugin_runtime=None, runtime=None):
    if set(params) != {'kind'}:
        raise ValueError
    if params['kind'] == 'plugins' and (extensions is not None or plugin_runtime is not None):
        items = []
        if extensions is not None:
            items.extend(
                dict(id=row['id'], label=row['label'], description=row['description'],
                     installed=row['installed'], installable=False)
                for row in extensions.snapshot()
                if not (plugin_runtime is not None and row["id"] in LEGACY_ALIASES)
            )
        if plugin_runtime is not None:
            for entry in plugin_runtime.list_catalog():
                items.append(dict(
                    id=entry['id'],
                    label=entry['label'],
                    description=entry['description'],
                    installed=entry['installed'],
                    installable=entry['installable'],
                    source='catalog',
                    category=entry['category'],
                    version=entry['version'],
                ))
        scope = 'gateway_extensions_and_catalog' if plugin_runtime is not None else 'gateway_extensions'
        return {'scope': scope, 'catalog_available': plugin_runtime is not None, 'items': items}
    if params['kind'] != 'skills':
        raise NotImplementedError
    if runtime is not None and callable(getattr(runtime, '_discover_skills', None)):
        discovered = runtime._discover_skills() or []
        items = []
        seen: set[str] = set()
        for sk in discovered:
            if not isinstance(sk, dict):
                continue
            sid = str(sk.get('name') or sk.get('id') or '').strip()
            if not sid or sid in seen:
                continue
            seen.add(sid)
            desc = str(sk.get('description') or '').strip() or 'Installed Jaeger skill.'
            items.append(dict(
                id=sid,
                label=sid.replace('-', ' ').replace('_', ' ').title(),
                description=desc[:260],
                installed=True,
                installable=False,
            ))
        items.sort(key=lambda row: row['id'].lower())
        return dict(scope='installed_skills_catalog', catalog_available=False, items=items)
    root = Path(store.db_path).parent / 'skills'
    if root.is_symlink() or not root.is_dir():
        raise NotImplementedError
    items = []
    for name, source in sorted(STARTER_SKILLS.items()):
        path = root / name / 'SKILL.md'
        if path.parent.is_symlink() or path.is_symlink() or not path.is_file():
            continue
        from jaeger_skills import validate_skill_markdown
        expected = validate_skill_markdown(name, source).encode()
        with path.open('rb') as stream:
            if stream.read(len(expected) + 1) != expected:
                continue
        items.append(dict(id=name, label=name.replace('-', ' ').title(),
                          description=parse_frontmatter(source)['description'], installed=True, installable=False))
    return dict(scope='installed_starter_skills', catalog_available=False, items=items)
