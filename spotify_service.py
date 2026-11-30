"""Everything that talks to Spotify: auth, a short-lived cache and track formatting."""
import threading
import time

import requests
import spotipy
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth, SpotifyOauthError

from app import app
from cache import DbCacheHandler

SPOTIFY_ERRORS = (SpotifyException, SpotifyOauthError, requests.exceptions.RequestException)

# Guests, the host and the beamer screen all poll the same data. Caching it for a few seconds
# keeps us far away from Spotify's rate limits, even with a hundred phones at a party.
STATE_CACHE_SECONDS = 5


def get_auth_manager(owner, state=None):
    return SpotifyOAuth(client_id=app.config.get('SPOTIPY_CLIENT_ID'),
                        client_secret=app.config.get('SPOTIPY_CLIENT_SECRET'),
                        redirect_uri=app.config.get('SPOTIPY_REDIRECT_URI'),
                        scope=app.config.get('SPOTIPY_PERMISSION_SCOPE'),
                        cache_handler=DbCacheHandler(owner=owner),
                        state=state,
                        show_dialog=True)


def is_connected(owner):
    return DbCacheHandler(owner=owner).get_cached_token() is not None


def get_spotify(owner):
    """Spotify client for the owner, or None if no (valid) Spotify account is connected."""
    auth_manager = get_auth_manager(owner)
    try:
        if not auth_manager.validate_token(auth_manager.get_cached_token()):
            return None
    except SPOTIFY_ERRORS:
        app.logger.exception('Spotify token refresh failed for user %s', owner.id)
        return None
    # few retries: a guest should get an error message, not a request hanging for a minute
    return spotipy.Spotify(auth_manager=auth_manager, requests_timeout=5, retries=1)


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


_state_cache = _TTLCache()


def get_party_state(party):
    """Current track and upcoming Spotify queue of the party owner, cached for a few seconds.

    connected: host has a valid Spotify connection
    current:   formatted current track or None (nothing playing, ad, podcast)
    queue:     formatted upcoming tracks (includes Spotify's autoplay / playlist tracks)
    """
    state = _state_cache.get(party.id)
    if state is not None:
        return state

    state = {'connected': False, 'current': None, 'queue': []}
    spotify = get_spotify(party.owner)
    if spotify is not None:
        state['connected'] = True
        try:
            data = spotify.queue() or {}
        except SPOTIFY_ERRORS:
            app.logger.exception('Reading the queue failed for party %s', party.id)
            data = {}
        state['current'] = format_track(data.get('currently_playing'))
        state['queue'] = [track for track in map(format_track, data.get('queue') or []) if track]

    _state_cache.set(party.id, state, STATE_CACHE_SECONDS)
    return state


def invalidate_party_state(party):
    _state_cache.delete(party.id)


def queue_track(party, track_id):
    """Add a track to the owner's Spotify queue. Returns True on success."""
    spotify = get_spotify(party.owner)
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
