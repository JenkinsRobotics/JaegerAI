"""Launch the UI in an isolated dependency environment, retaining Gateway ownership."""
from __future__ import annotations
import os
import hashlib
from pathlib import Path
import shutil
import subprocess
import sys
import venv

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def launch(argv=None):
    arguments = list(sys.argv[1:] if argv is None else argv)
    # The caller belongs to JaegerAI's Gateway environment. Do not install Agent
    # audio/hardware packages over its standalone package workspace.
    configured = os.environ.get('JAEGER_STUDIO_PYTHON')
    env_dir = Path.home() / '.jaeger/venvs/studio-agent-1.6.1'
    python = Path(configured) if configured else env_dir / ('Scripts/python.exe' if sys.platform == 'win32' else 'bin/python')
    if not python.is_file():
        if configured:
            raise RuntimeError('JAEGER_STUDIO_PYTHON does not point to an installed Python')
        print('Installing the Jaeger AI desktop environment…', flush=True)
        uv_bin = shutil.which('uv')
        if uv_bin:
            subprocess.run([uv_bin, 'venv', '--python', sys.executable, '--seed', str(env_dir)], check=True)
        else:
            venv.EnvBuilder(with_pip=True).create(env_dir)
    stamp = env_dir / 'studio-requirements.sha256'
    digest = hashlib.sha256((HERE / 'requirements.txt').read_bytes()).hexdigest()
    if not configured and (not stamp.is_file() or stamp.read_text() != digest):
        # An interrupted bootstrap must be repairable on the next launch.
        uv_bin = shutil.which('uv')
        if uv_bin:
            subprocess.run([uv_bin, 'pip', 'install', '--python', str(python), '-r', str(HERE / 'requirements.txt')], check=True)
        else:
            subprocess.run([str(python), '-m', 'pip', 'install', '-r', str(HERE / 'requirements.txt')], check=True)
        subprocess.run([str(python), '-m', 'playwright', 'install', 'chromium'], check=True)
        stamp.write_text(digest)
    subprocess.run([str(python), '-c', "import importlib.metadata as m; assert m.version('jaeger-agent') == '1.6.1', 'Jaeger AI Studio needs Agent 1.6.1'"], check=True)
    env = {**os.environ, 'PYTHONDONTWRITEBYTECODE': '1', 'JAEGER_GATEWAY_PYTHON': sys.executable,
           'PYTHONPATH': str(ROOT)}
    env.pop('PYTHONHOME', None)
    env.pop('__PYVENV_LAUNCHER__', None)
    completed = subprocess.run([str(python), '-m', 'jaeger_ai.interfaces.studio', *arguments],
                               cwd=ROOT, env=env)
    return completed.returncode
