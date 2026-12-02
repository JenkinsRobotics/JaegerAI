"""Translate shared UI contracts to Gateway-owned memory and approval state."""
from urllib.parse import quote


def answer(app, method, path, body):
    gateway = app.gateway
    if (path == '/api/updates' and method == 'GET') or (path == '/api/updates/check' and method == 'POST'):
        from .updates import info
        return 200, info(check=method == 'POST')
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
        mode = gateway.call('GET', '/v1/execution-mode')
        approvals = gateway.call('GET', '/v1/approvals')['approvals']
        return 200, {'host_mode': mode.get('autonomy_mode', 'Gateway'),
                     'tools_enabled': app.settings.agent.tools_enabled,
                     'read_only': app.settings.agent.read_only_tools,
                     'pending': [{'id': row['approval_id'], 'skill': 'Jaeger AI',
                                  'operation': row['tool_name'], 'summary': row.get('prompt', ''),
                                  'tier': 'Gateway approval'} for row in approvals]}
    if path == '/api/permissions/answer' and method == 'POST':
        if not isinstance(body.get('id'), str) or type(body.get('approved')) is not bool:
            raise ValueError('An approval ID and boolean decision are required')
        return 200, gateway.call('POST', '/v1/approvals/' + quote(body['id'], safe='') + '/resolve',
                                {'decision': 'approve' if body['approved'] else 'deny'})
    if path == '/api/history' and method == 'GET':
        return 200, app.conversation()['history']
    return None
