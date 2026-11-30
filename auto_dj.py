"""Auto-DJ: queues the most voted wish shortly before the current song ends.

Only for parties with voting on and approval off. Runs as a daemon thread inside the app process
(gunicorn runs a single worker, see Dockerfile), so no extra container or scheduler is needed.
"""
import threading
import time

from app import app, db
from models import Party, PartyConfig, SongRequest
from spotify_service import SPOTIFY_ERRORS, get_party_spotify, queue_track

_started = False
_start_lock = threading.Lock()
# party id -> id of the track during which we already queued a wish (one wish per song)
_last_handled_track = {}


def tick():
    parties = (Party.query.join(PartyConfig)
               .filter(Party.active.is_(True), Party.deleted_at.is_(None),
                       PartyConfig.allow_voting.is_(True),
                       PartyConfig.require_approval.isnot(True))
               .all())
    for party in parties:
        try:
            handle_party(party)
        except Exception:  # one broken party must not stop the loop for the others
            app.logger.exception('Auto-DJ failed for party %s', party.id)
            db.session.rollback()


def handle_party(party):
    pending = party.pending_requests()
    if not pending:
        return

    spotify = get_party_spotify(party)
    if spotify is None:
        return
    try:
        playback = spotify.currently_playing()
    except SPOTIFY_ERRORS:
        return
    if not playback or not playback.get('is_playing') or not playback.get('item'):
        return

    item = playback['item']
    remaining_ms = (item.get('duration_ms') or 0) - (playback.get('progress_ms') or 0)
    if remaining_ms > app.config['AUTO_DJ_LEAD_TIME'] * 1000:
        return
    if _last_handled_track.get(party.id) == item.get('id'):
        return

    wish = pending[0][0]
    if queue_track(party, wish.track_id):
        wish.mark(SongRequest.QUEUED)
        db.session.commit()
        app.logger.info('Auto-DJ queued "%s" for party %s', wish.name, party.id)
    _last_handled_track[party.id] = item.get('id')


def _loop():
    interval = max(3, app.config['AUTO_DJ_INTERVAL'])
    while True:
        time.sleep(interval)
        with app.app_context():
            try:
                tick()
            except Exception:
                app.logger.exception('Auto-DJ tick failed')
            finally:
                db.session.remove()


def start():
    global _started
    if not app.config['AUTO_DJ_ENABLED']:
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name='auto-dj', daemon=True).start()
