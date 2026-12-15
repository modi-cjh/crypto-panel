"""Fail-closed master switch shared by the live trader and read API."""
import json
import os
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_FILE = '/var/lib/modi-okx-control/master_switch.json'
MODULE_NAMES = ('ai_gate', 'signal_quality', 'anomaly', 'news', 'strategy_evolution', 'entries')


def switch_path(env=None):
    env = os.environ if env is None else env
    return Path(env.get('OKX_MASTER_SWITCH_FILE') or DEFAULT_FILE)


def read(path):
    """Return (value, error). Missing is distinct from invalid to preserve legacy behavior."""
    try:
        value = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None, 'missing'
    except (OSError, ValueError, TypeError) as exc:
        return None, f'unreadable: {type(exc).__name__}'
    if (not isinstance(value, dict) or value.get('master') not in ('on', 'off')
            or isinstance(value.get('rev'), bool) or not isinstance(value.get('rev'), int) or value['rev'] < 0
            or not isinstance(value.get('changed_at'), str) or not value['changed_at']
            or not isinstance(value.get('source'), str) or not value['source']):
        return None, 'invalid content'
    try:
        stamp = datetime.fromisoformat(value['changed_at'].replace('Z', '+00:00'))
        if stamp.tzinfo is None:
            raise ValueError('timezone required')
    except ValueError:
        return None, 'invalid content'
    return {k: value[k] for k in ('master', 'rev', 'changed_at', 'source')}, None


def apply(state, control, error=None, now=None):
    """Apply a valid revision once; invalid files are OFF-safe, missing files are legacy no-op."""
    status = dict(control or {})
    status.update(configured=control is not None or error not in (None, 'missing'), valid=control is not None,
                  error=error)
    if control is None and error not in (None, 'missing'):
        status.update(master='off', rev=None, changed_at=None, source='invalid', fail_closed=True)
    elif control is None:
        status.update(master=None, rev=None, changed_at=None, source=None, fail_closed=False)
    if control is not None:
        same = state.get('master_switch_applied_rev') == control['rev']
        status['transition'] = not same
        status['master'] = control['master']
        if control['master'] == 'off':
            state['paused'] = True
        if not same:
            if control['master'] == 'on':
                state['paused'] = False
            state['master_switch_applied_rev'] = control['rev']
            state['master_switch_applied'] = control['master']
            state['master_switch_applied_at'] = (now or datetime.now(timezone.utc)).isoformat(timespec='seconds').replace('+00:00', 'Z')
        status.update(applied_rev=state.get('master_switch_applied_rev'), applied=state.get('master_switch_applied'),
                      applied_at=state.get('master_switch_applied_at'))
    elif status['fail_closed']:
        state['paused'] = True
        status.update(transition=False, applied_rev=state.get('master_switch_applied_rev'),
                      applied=state.get('master_switch_applied'), applied_at=state.get('master_switch_applied_at'))
    else:
        status.update(transition=False, applied_rev=state.get('master_switch_applied_rev'),
                      applied=state.get('master_switch_applied'), applied_at=state.get('master_switch_applied_at'))
    enabled = (status.get('master') == 'on') if status['configured'] else None
    status['modules'] = {name: (enabled if name != 'entries' else bool(enabled and not state.get('paused') and not state.get('halted')))
                         for name in MODULE_NAMES}
    status['modules']['entries'] = bool(status['modules']['entries']) if enabled is not None else None
    return status
