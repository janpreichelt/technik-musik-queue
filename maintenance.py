"""Housekeeping in a daemon thread (like the Auto-DJ), once at start and then every few minutes:

- deletes wishes and votes after DATA_RETENTION_DAYS (data minimisation, see /datenschutz)
- purges parties the host deleted once the undo window is over
"""
import threading
import time
from datetime import timedelta

from app import app, db
from models import Party, SongRequest, Vote, utcnow
from spotify_service import invalidate_all_party_states

CLEANUP_INTERVAL = 300
PARTY_PURGE_MINUTES = 10  # longer than the undo toast lives (host_routes.UNDO_SECONDS)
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


def purge_deleted_parties(now=None):
    """Really delete parties (with wishes and votes) that were deleted before the undo window."""
    cutoff = (now or utcnow()) - timedelta(minutes=PARTY_PURGE_MINUTES)
    parties = Party.query.filter(Party.deleted_at.isnot(None), Party.deleted_at < cutoff).all()
    for party in parties:
        request_ids = db.session.query(SongRequest.id).filter(SongRequest.party_id == party.id)
        Vote.query.filter(Vote.request_id.in_(request_ids.scalar_subquery())).delete(synchronize_session=False)
        db.session.delete(party)  # wishes and config go with it (cascade)
    db.session.commit()
    return len(parties)


def _loop():
    while True:
        with app.app_context():
            try:
                delete_old_wishes()
                purge_deleted_parties()
            except Exception:
                app.logger.exception('Cleaning up old wishes failed')
                db.session.rollback()
            finally:
                db.session.remove()
        time.sleep(CLEANUP_INTERVAL)


def start():
    global _started
    if not app.config['MAINTENANCE_ENABLED']:
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name='maintenance', daemon=True).start()
