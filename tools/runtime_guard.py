"""Local runtime stop latch. Unconfigured GitHub jobs retain their existing behavior."""
import json
import os
import tempfile
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

# AI SUPERVISOR (tools/ai_supervisor.py, docs/llm-supervisor-plan.md): an optional latch the DeepSeek supervisor writes.
# Read only when OKX_AI_LATCH names the file (set on the live server only; GitHub jobs / demo never set it = unchanged).
# It can only make trading MORE conservative: block new entries until `paused_until`, or scale the risk of new entries
# by `risk_scale` (0.5 / 0.25) until `risk_until`. Missing, unreadable or malformed = no effect (fail-open: the supervisor
# is an extra layer, every hard rule stays in code). Times further ahead than the caps below are ignored as invalid.
AI_LATCH_ENV = 'OKX_AI_LATCH'
AI_MAX_PAUSE = timedelta(hours=6, minutes=10)
AI_MAX_RISK = timedelta(hours=12, minutes=10)
AI_RISK_SCALES = (.5, .25)


def atomic_json(path, data):
    path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix='.' + path.name, dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
            f.flush(); os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp): os.unlink(tmp)


def latch():
    path = os.environ.get('PANEL_RUNTIME_CONTROL_FILE')
    if not path:
        return None
    try:
        value = json.loads(Path(path).read_text())
        if not isinstance(value.get('paused'), bool): raise ValueError('invalid latch')
        return value
    except (OSError, ValueError, TypeError):
        return dict(paused=True, cancel_scan=True)


def _until(value):
    if not isinstance(value, str):
        return None
    try:
        t = datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError:
        return None
    return t if t.tzinfo else None


def ai_latch(now=None, env=None):
    """{'paused': bool, 'risk_scale': float, 'reason': str} from the AI supervisor latch, or None when not configured /
    unreadable. Expired or out-of-range entries count as no effect."""
    path = (os.environ if env is None else env).get(AI_LATCH_ENV)
    if not path:
        return None
    try:
        value = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    if not isinstance(value, dict):
        return None
    now = now or datetime.now(timezone.utc)
    pause = _until(value.get('paused_until'))
    paused = pause is not None and now < pause <= now + AI_MAX_PAUSE
    scale, until = value.get('risk_scale'), _until(value.get('risk_until'))
    ok_scale = isinstance(scale, float) and scale in AI_RISK_SCALES and until is not None and now < until <= now + AI_MAX_RISK
    reason = value.get('reason') if isinstance(value.get('reason'), str) else ''
    return dict(paused=paused, risk_scale=scale if ok_scale else 1.0, reason=reason[:200])


def ai_entries_allowed(now=None, env=None):
    state = ai_latch(now, env)
    return not (state and state['paused'])


def ai_risk_scale(now=None, env=None):
    state = ai_latch(now, env)
    return state['risk_scale'] if state else 1.0


def entries_allowed():
    if not ai_entries_allowed():
        return False
    state = latch()
    if state is not None and state['paused'] is not False:
        return False
    database = os.environ.get('PANEL_RUNTIME_DB')
    if database:
        try:
            with sqlite3.connect('file:'+database+'?mode=ro',uri=True,timeout=1) as db:
                row = db.execute("SELECT value FROM meta WHERE key='paused'").fetchone()
            return bool(row and json.loads(row[0]) is False)
        except (sqlite3.Error,OSError,ValueError):
            return False
    return True


def check_scan():
    state = latch()
    if state and state.get('cancel_scan'):
        raise RuntimeError('Scan canceled by the runtime stop request')
