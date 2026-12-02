"""Translate shared UI contracts to Gateway-owned memory and approval state."""
from urllib.parse import quote
from .gateway import GatewayError


def answer(app, method, path, body):
    gateway = app.gateway
    if method == 'POST' and path in {'/api/work/recovery', '/api/work/recovery/continue'}:
        from .checkpoints import recovery
        return 200, recovery(app, body.get('id'), resume=path.endswith('/continue'), review=body.get('review', ''))
    if path.startswith('/api/updates'):
        from .updates import answer as update_answer
        result = update_answer(app, method, path, body)
        if result is not None:
            return result
    if path == '/api/memory':
        if method == 'GET':
            facts = gateway.call('GET', '/v1/memory/facts')['facts']
            return 200, {f['key']: f['value'] for f in facts if f.get('subject', 'user') == 'user'}
        if method == 'POST':
            key = body.get('key')
            if not isinstance(key, str) or not key.strip():
                raise ValueError('A memory key is required')
            if body.get('delete'):
                return 200, gateway.call('DELETE', '/v1/memory/facts/' + quote(key, safe=''))
            return 200, gateway.call('POST', '/v1/memory/facts', {'key': key, 'value': body.get('value'), 'subject': 'user'})
    if path == '/api/permissions' and method == 'GET':
        warning = ''
        try:
            mode = gateway.call('GET', '/v1/execution-mode')
            approvals = gateway.call('GET', '/v1/approvals')['approvals']
        except GatewayError as exc:
            mode, approvals, warning = {}, [], str(exc)
        return 200, {'host_mode': mode.get('autonomy_mode', 'Gateway'),
                     'gateway_error': warning,
                     'tools_enabled': app.settings.agent.tools_enabled,
                     'read_only': app.settings.agent.read_only_tools,
                     'pending': app.approvals.listing() + [{'id': 'gateway:' + row['approval_id'], 'skill': 'Jaeger AI',
                                  'operation': row['tool_name'], 'summary': row.get('prompt', ''),
                                  'allow_always': row['tool_name'] != 'schedule-proposal',
                                  'tier': 'Gateway approval'} for row in approvals]}
    if path == '/api/permissions/answer' and method == 'POST':
        if not isinstance(body.get('id'), str) or type(body.get('approved')) is not bool:
            raise ValueError('An approval ID and boolean decision are required')
        if not body['id'].startswith('gateway:'):
            return 200, app.approvals.decide(body['id'], body['approved'])
        always = body.get('always') is True and body['approved']
        return 200, gateway.call('POST', '/v1/approvals/' + quote(body['id'].removeprefix('gateway:'), safe='') + '/resolve',
                                {'decision': 'allow_always' if always else 'approve' if body['approved'] else 'deny'})
    if path == '/api/history' and method == 'GET':
        return 200, app.conversation()['history']
    return None
