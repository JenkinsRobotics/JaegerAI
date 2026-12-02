"""Reproducible frontend builds, with every generated artifact outside the checkout."""
from pathlib import Path
import hashlib
import os
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
CACHE = Path(os.environ.get('JAEGER_STUDIO_CACHE', Path.home() / '.cache/jaeger/studio-ui'))
DIST = CACHE / 'dist'
FEATURES = CACHE / 'features'


def fingerprint(source):
    files = [p for p in source.rglob('*') if p.is_file() and not
             {'node_modules', 'dist', 'test-results', 'playwright-report'} & set(p.relative_to(source).parts)]
    # The feature bundle imports standalone workspace packages outside its folder.
    if source == HERE.parent / 'ui':
        files += sorted((HERE.parents[2] / 'packages').glob('jaeger-ui-*/src/**/*.*'))
    digest = hashlib.sha256()
    for path in sorted(p for p in files if p.is_file()):
        digest.update(str(path).encode())
        digest.update(path.read_bytes())
    return digest.hexdigest()


def build(force=False):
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
