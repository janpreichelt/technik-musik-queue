"""Idempotency keys for forms that create something (wish, party, Spotify connection).

Each such form carries a fresh UUID (``idempotency_field()`` in the template). The first request
with a key runs normally and its redirect is remembered for a while; a retry with the same key
(browser "resend form" after a network error, a double tap that slipped through) gets the same
redirect instead of creating a second record. A retry that arrives while the first request is still
running waits for it. Kept in memory: the app runs as a single process (see Dockerfile).
"""
import threading
import time
import uuid
from functools import wraps

from flask import redirect, request, session
from flask_login import current_user
from markupsafe import Markup

from app import app

FIELD = 'idempotency_key'
TTL_SECONDS = 600
WAIT_SECONDS = 15
MAX_ENTRIES = 5000

_lock = threading.Lock()
_entries = {}  # (owner, key) -> {'done': Event, 'location': str | None, 'expires': float}


@app.template_global()
def idempotency_field():
    return Markup('<input type="hidden" name="{}" value="{}">').format(FIELD, uuid.uuid4())


def _owner():
    # keys are per user (hosts) or per browser session (guests), never shared
    if current_user.is_authenticated:
        return 'user:' + str(current_user.get_id())
    # the party page sets the guest id before any form is sent, so it is the same on a retry
    return 'guest:' + str(session.get('guest_id', ''))


def _clean(now):
    for entry_key in [k for k, v in _entries.items() if v['expires'] < now]:
        del _entries[entry_key]
    while len(_entries) > MAX_ENTRIES:
        del _entries[next(iter(_entries))]


def idempotent(view):
    @wraps(view)
    def wrapper(*args, **kwargs):
        key = request.form.get(FIELD, '')
        try:
            key = str(uuid.UUID(key))
        except ValueError:
            return view(*args, **kwargs)  # old form or no key: behave as before

        entry_key = (_owner(), key)
        now = time.time()
        with _lock:
            _clean(now)
            entry = _entries.get(entry_key)
            first = entry is None
            if first:
                entry = {'done': threading.Event(), 'location': None, 'expires': now + TTL_SECONDS}
                _entries[entry_key] = entry

        if not first:
            entry['done'].wait(WAIT_SECONDS)
            if entry['location']:
                return redirect(entry['location'])
            return view(*args, **kwargs)  # first attempt failed without a result: try again

        try:
            response = view(*args, **kwargs)
            if 300 <= getattr(response, 'status_code', 0) < 400:
                entry['location'] = response.headers.get('Location')
            return response
        finally:
            if not entry['location']:
                with _lock:
                    _entries.pop(entry_key, None)
            entry['done'].set()
    return wrapper
