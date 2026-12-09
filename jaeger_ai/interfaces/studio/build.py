"""Reproducible frontend builds, with every generated artifact outside the checkout."""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get('JAEGER_STUDIO_CACHE', Path.home() / '.cache/jaeger/studio-ui'))
BUNDLED = HERE.parents[1] / 'assets/studio-ui'
OUTPUT = BUNDLED if (BUNDLED / 'dist/index.html').is_file() else CACHE
DIST = OUTPUT / 'dist'
FEATURES = OUTPUT / 'features'
LIVE = OUTPUT / 'live'


def fingerprint(source):
    files = [p for p in source.rglob('*') if p.is_file() and not
             {'node_modules', 'dist', 'test-results', 'playwright-report'} & set(p.relative_to(source).parts)]
    # The feature and unified studio bundles import standalone workspace packages outside their folders.
    if source == HERE / 'web':
        files += sorted((HERE.parents[2] / 'packages').glob('jaeger-ui-*/src/**/*.*'))
        files += sorted((HERE.parent / 'nexus/web/src').glob('**/*.*'))
    if source == HERE.parent / 'ui':
        files += sorted((HERE.parents[2] / 'packages').glob('jaeger-ui-*/src/**/*.*'))
    if source == HERE.parent / 'nexus/web':
        sprite_source = HERE.parents[2] / 'packages/jaeger-ui-office/src'
        files += [sprite_source / name for name in ('sprites.ts', 'types.ts')]
    digest = hashlib.sha256()
    for path in sorted(p for p in files if p.is_file()):
        digest.update(str(path).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def build(force=False):
    if OUTPUT == BUNDLED:
        if not all((BUNDLED / name / 'index.html').is_file() for name in ('dist', 'features', 'live')):
            raise RuntimeError('The installed Studio bundle is incomplete; reinstall Jaeger AI.')
        return  # Installed releases need no Node.js or source tree.
    npm = shutil.which('npm')
    for source, target, args in (
        (HERE.parent / 'nexus/web', CACHE / 'live', ['run', 'build', '--', '--base', '/experience/', '--outDir', str(CACHE / 'live'), '--emptyOutDir']),
        (HERE / 'web', DIST, ['run', 'build', '--', '--outDir', str(DIST)]),
        (HERE.parent / 'ui', FEATURES, ['exec', '--', 'vite', 'build', '--configLoader', 'runner',
                                       '--base', '/workspace-bundle/', '--outDir', str(FEATURES), '--emptyOutDir']),
    ):
        stamp = target / 'source.sha256'
        current = fingerprint(source)
        if not force and (target / 'index.html').is_file() and stamp.is_file() and stamp.read_text() == current:
            continue
        if not npm:
            raise RuntimeError('Building Jaeger AI requires Node.js and npm.')
        if not (source / 'node_modules').is_dir():
            subprocess.run([npm, 'ci', '--no-audit', '--no-fund'], cwd=source, check=True)
        subprocess.run([npm, *args], cwd=source, check=True)
        stamp.write_text(current)
