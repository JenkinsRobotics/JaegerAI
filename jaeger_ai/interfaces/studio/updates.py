"""Read-only release information for this product, not the Agent dependency."""
from pathlib import Path
import subprocess
from jaeger_ai import __version__

ROOT = Path(__file__).resolve().parents[3]
REPOSITORY = 'https://github.com/JenkinsRobotics/JaegerAI'


def info(check=False):
    result = {'version': __version__, 'foundation_version': '1.6.0', 'repository': REPOSITORY,
              'releases': REPOSITORY + '/releases'}
    def git(*args):
        return subprocess.run(['git', '-C', str(ROOT), *args], check=True, capture_output=True,
                              text=True, timeout=15).stdout.strip()
    try:
        result.update(branch=git('branch', '--show-current'), commit=git('rev-parse', 'HEAD'),
                      dirty=bool(git('status', '--porcelain')))
        if check:
            head = git('ls-remote', REPOSITORY + '.git', 'refs/heads/master').split()[0]
            result.update(upstream_commit=head, differs=head != result['commit'],
                          compare=REPOSITORY + '/compare/' + head + '...' + result['commit'],
                          message='Development build; compare with the published main branch before updating.')
    except (OSError, subprocess.SubprocessError, IndexError):
        result['message'] = 'Source update information is unavailable.'
    return result
