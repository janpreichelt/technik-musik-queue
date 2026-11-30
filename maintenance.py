"""Housekeeping: deletes wishes and votes after DATA_RETENTION_DAYS (data minimisation, see /datenschutz).

Runs once at start and then every hour in a daemon thread, like the Auto-DJ.
"""
import threading
import time
from datetime import timedelta

from app import app, db
from models import SongRequest, Vote, utcnow
from spotify_service import invalidate_all_party_states

CLEANUP_INTERVAL = 3600
_started = False
_start_lock = threading.Lock()


def delete_old_wishes(now=None):
    """Delete wishes (any status) and their votes older than the retention time. Returns the count."""
    days = app.config['DATA_RETENTION_DAYS']
    if not days:
        return 0
    cutoff = (now or utcnow()) - timedelta(days=days)
    old_ids = db.session.query(SongRequest.id).filter(SongRequest.created_at < cutoff)
    Vote.query.filter(Vote.request_id.in_(old_ids.scalar_subquery())).delete(synchronize_session=False)
    deleted = SongRequest.query.filter(SongRequest.created_at < cutoff).delete(synchronize_session=False)
    db.session.commit()
    if deleted:
        invalidate_all_party_states()
        app.logger.info('Deleted %s wishes older than %s days', deleted, days)
    return deleted


def _loop():
    while True:
        with app.app_context():
            try:
                delete_old_wishes()
            except Exception:
                app.logger.exception('Cleaning up old wishes failed')
                db.session.rollback()
            finally:
                db.session.remove()
        time.sleep(CLEANUP_INTERVAL)


def start():
    global _started
    if not app.config['DATA_RETENTION_DAYS']:
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name='maintenance', daemon=True).start()
