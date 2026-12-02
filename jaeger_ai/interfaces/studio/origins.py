"""Explicit HTTPS reverse-proxy origins for phone/tablet access.

The listener stays on loopback. The configured proxy owns remote authentication;
arbitrary LAN hosts and cross-site writes remain refused.
"""
import os
from urllib.parse import urlsplit


def configured():
    from ..nexus.supervisor import load_tailnet_config
    origins = set(os.environ.get('JAEGER_STUDIO_ORIGINS', '').split(','))
    name = load_tailnet_config().get('NEXUS_TAILNET_NAME')
    if name:
        origins.add('https://' + name)
    result = set()
    for value in origins:
        value = value.strip().rstrip('/')
        parsed = urlsplit(value)
        if parsed.scheme == 'https' and parsed.hostname and not parsed.username and not parsed.password and not parsed.path and not parsed.query and not parsed.fragment:
            result.add(value)
    return result


def refused(headers, port, origins):
    from jaeger_agent.ui import guard
    local = {f'http://{name}' for name in guard.names(port)}
    own = local | origins
    hosts = {urlsplit(origin).netloc for origin in own}
    if headers.get('Sec-Fetch-Site') == 'cross-site':
        return 'Cross-site browser requests are not allowed'
    if headers.get('Host') not in hosts:
        return 'Unknown Studio host'
    if headers.get('Origin') and headers['Origin'] not in own:
        return 'Unknown Studio origin'
    return ''
