"""Everything that talks to Spotify: auth, a short-lived cache and track formatting."""
import threading
import time

import requests
import spotipy
from spotipy.cache_handler import MemoryCacheHandler
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyClientCredentials, SpotifyOAuth, SpotifyOauthError

from app import app, db
from cache import DbCacheHandler

SPOTIFY_ERRORS = (SpotifyException, SpotifyOauthError, requests.exceptions.RequestException)

# Guests, the host and the beamer screen all poll the same data. Caching it for a few seconds
# (STATE_CACHE_SECONDS in the config) keeps us far away from Spotify's rate limits,
# even with a hundred phones at a party.


SPOTIFY_DASHBOARD_URL = 'https://developer.spotify.com/dashboard'


def server_app_available():
    """A server-wide Spotify app is configured (SPOTIPY_CLIENT_ID / SECRET)."""
    return bool(app.config.get('SPOTIPY_CLIENT_ID') and app.config.get('SPOTIPY_CLIENT_SECRET'))


def app_credentials(connection):
    if connection.client_id:
        return connection.client_id, connection.client_secret
    return app.config.get('SPOTIPY_CLIENT_ID'), app.config.get('SPOTIPY_CLIENT_SECRET')


def get_auth_manager(connection, state=None):
    client_id, client_secret = app_credentials(connection)
    return SpotifyOAuth(client_id=client_id,
                        client_secret=client_secret,
                        redirect_uri=app.config.get('SPOTIPY_REDIRECT_URI'),
                        scope=app.config.get('SPOTIPY_PERMISSION_SCOPE'),
                        cache_handler=DbCacheHandler(connection),
                        state=state,
                        show_dialog=True)


def check_app_credentials(client_id, client_secret):
    """Ask Spotify whether client id + secret are valid.

    Returns True (valid), False (rejected by Spotify) or None (Spotify not reachable, unknown).
    """
    try:
        SpotifyClientCredentials(client_id=client_id, client_secret=client_secret, requests_timeout=5,
                                 cache_handler=MemoryCacheHandler()
                                 ).get_access_token(as_dict=False, check_cache=False)
        return True
    except SpotifyOauthError:
        return False
    except (SpotifyException, requests.exceptions.RequestException):
        return None


def get_spotify(connection):
    """Spotify client for a connection, or None if it has no (valid) token."""
    if connection is None or not connection.is_connected:
        return None
    try:
        auth_manager = get_auth_manager(connection)  # raises if no app credentials are available
        if not auth_manager.validate_token(auth_manager.get_cached_token()):
            return None
    except SPOTIFY_ERRORS:
        app.logger.exception('Spotify token refresh failed for connection %s', connection.id)
        return None
    # few retries: a guest should get an error message, not a request hanging for a minute
    return spotipy.Spotify(auth_manager=auth_manager, requests_timeout=5, retries=1)


def get_party_spotify(party):
    return get_spotify(party.active_connection)


def format_track(track):
    """Reduce a Spotify track object to what the templates need. None for non-tracks (ads, episodes)."""
    if not track or track.get('type', 'track') != 'track' or not track.get('id'):
        return None

    artists = track.get('artists') or []
    images = (track.get('album') or {}).get('images') or []
    return {
        'id': track['id'],
        'name': track.get('name', ''),
        'artist': ', '.join(artist.get('name', '') for artist in artists[:3]),
        'coverart': images[0].get('url') if images else None,
        'explicit': bool(track.get('explicit')),
        'duration_ms': track.get('duration_ms') or 0,
    }


class _TTLCache:
    def __init__(self):
        self._data = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            entry = self._data.get(key)
            if entry and entry[0] > time.monotonic():
                return entry[1]
            return None

    def set(self, key, value, ttl):
        with self._lock:
            self._data[key] = (time.monotonic() + ttl, value)

    def delete(self, key):
        with self._lock:
            self._data.pop(key, None)

    def clear(self):
        with self._lock:
            self._data.clear()


_state_cache = _TTLCache()


def get_party_state(party):
    """Current track and upcoming Spotify queue of the party's Spotify connection, cached for a few seconds.

    connected: host has a valid Spotify connection
    current:   formatted current track or None (nothing playing, ad, podcast)
    queue:     formatted upcoming tracks (includes Spotify's autoplay / playlist tracks)
    """
    state = _state_cache.get(party.id)
    if state is not None:
        return state

    state = {'connected': False, 'current': None, 'queue': []}
    spotify = get_party_spotify(party)
    if spotify is not None:
        state['connected'] = True
        try:
            data = spotify.queue() or {}
        except SPOTIFY_ERRORS:
            app.logger.exception('Reading the queue failed for party %s', party.id)
            data = {}
        state['current'] = format_track(data.get('currently_playing'))
        state['queue'] = [track for track in map(format_track, data.get('queue') or []) if track]
        if state['current'] and party.mark_played(state['current']):
            db.session.commit()

    _state_cache.set(party.id, state, app.config['STATE_CACHE_SECONDS'])
    return state


def invalidate_party_state(party):
    _state_cache.delete(party.id)


def invalidate_all_party_states():
    """After connection changes: which parties use which connection is not worth tracking here."""
    _state_cache.clear()


def upcoming_tracks(party, state, limit):
    """What plays next: our own queued wishes first (Spotify's queue endpoint often doesn't show them),
    then what Spotify reports, without duplicates."""
    wishes = [dict(wish.as_track(), wished=True, request_id=wish.id) for wish in party.upcoming_requests()]
    seen = {wish['id'] for wish in wishes}
    if state['current']:
        seen.add(state['current']['id'])
    rest = []
    for track in state['queue']:
        if track['id'] not in seen:
            seen.add(track['id'])
            rest.append(track)
    return (wishes + rest)[:limit]


def queue_track(party, track_id):
    """Add a track to the party's Spotify queue. Returns True on success."""
    spotify = get_party_spotify(party)
    if spotify is None:
        return False
    try:
        spotify.add_to_queue('spotify:track:' + track_id)
    except SPOTIFY_ERRORS:
        # usually: no active device (Spotify paused for too long or closed)
        app.logger.exception('Adding track to queue failed for party %s', party.id)
        return False
    invalidate_party_state(party)
    return True
