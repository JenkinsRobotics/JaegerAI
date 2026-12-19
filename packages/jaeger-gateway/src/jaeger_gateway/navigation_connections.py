"""Owner-only projection of registered outbound channel adapters."""

from typing import Any

from jaeger_channels import SUPPORTED_CHANNELS

_PUBLIC_NAMES = {
    'imessage': 'iMessage', 'telegram': 'Telegram', 'discord': 'Discord',
    'slack': 'Slack', 'matrix': 'Matrix', 'webhook': 'Webhook', 'email': 'Email',
}


def read_connections(store: Any, params: dict, *, runtime: Any) -> dict:
    if not isinstance(params, dict) or params:
        raise ValueError('Connections accepts only an empty object')
    # ChannelHub.status() opens the outbox for writing. Check membership only;
    # never inspect adapter closures, load configuration, or query OAuth stores.
    adapters = getattr(getattr(runtime, 'channels', None), '_adapters', None)
    if not isinstance(adapters, dict):
        raise NotImplementedError('Channel inventory unavailable')
    return {'connections': [
        {
            'id': f'channel:{key}', 'name': _PUBLIC_NAMES[key], 'category': 'Channels',
            'state': 'unknown',
            'description': 'Outbound adapter registered. Connection not tested.',
        }
        for key in SUPPORTED_CHANNELS if key in _PUBLIC_NAMES and key in adapters
    ]}
