"""Native product preferences shared with the previous JaegerAI shell."""
import sys


def configure_login(enabled):
    if sys.platform != 'darwin':
        raise ValueError('Launch at login is available in the macOS app')
    from ..nexus import shell
    if shell.LOGIN_PLIST.is_symlink():
        raise ValueError('Refusing to replace a linked login item')
    return shell.login_item(enabled)
