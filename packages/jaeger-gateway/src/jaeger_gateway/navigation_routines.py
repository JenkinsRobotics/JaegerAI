"""Read-only Nexus metadata for the owner's bot routines."""

from datetime import datetime, timezone

_DELIVERY = {'bot_dm': 'Bot DM', 'main_chat': 'Main chat', 'silent': 'Silent', 'room': 'Room'}


def _info(row):
    info = {
        'id': row.routine_id, 'agent': row.bot_id, 'name': row.name,
        'instruction': row.instruction,
        # The dedicated run endpoint is not a navigation action.
        'actions': [],
    }
    if row.deliver_to == 'channel':
        ch = getattr(row, 'delivery_channel', '') or ''
        rcpt = getattr(row, 'delivery_recipient', '') or ''
        info['delivery'] = f'Channel ({ch}: {rcpt})' if ch and rcpt else 'Channel'
        info['delivery_channel'] = ch
        info['delivery_recipient'] = rcpt
    elif row.deliver_to in _DELIVERY:
        info['delivery'] = _DELIVERY[row.deliver_to]
    if row.trigger_type == 'cron':
        info['cron'] = row.cron_expr
        zone = 'UTC' if row.timezone.upper() == 'UTC' else 'local'
        info['schedule'] = f'{row.cron_expr} ({zone})'
    elif row.trigger_type == 'interval' and row.interval_s is not None:
        info['schedule'] = f'Every {row.interval_s:g} seconds'
    elif row.trigger_type in ('event', 'webhook'):
        info['schedule'] = row.trigger_type.title()

    if row.last_run_at is not None:
        info['last'] = datetime.fromtimestamp(row.last_run_at, timezone.utc).isoformat()
    if row.enabled and row.next_run_at is not None:
        info['next'] = datetime.fromtimestamp(row.next_run_at, timezone.utc).isoformat()
    # The store tracks the latest outcome, not a history or series completion.
    if row.last_status in ('running', 'failed'):
        info['status'] = row.last_status
    return info


def read_routines(store, params, *, runtime) -> dict:
    if not isinstance(params, dict) or params:
        raise ValueError('Routines accepts no parameters')
    routines = getattr(runtime, 'routines', None)
    list_routines = getattr(routines, 'list_routines', None)
    if not callable(list_routines):
        raise NotImplementedError('Routines unavailable')
    return {'routines': [_info(row) for row in list_routines()]}
