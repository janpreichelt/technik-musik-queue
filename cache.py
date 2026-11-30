from spotipy import CacheHandler

from app import app, db


class DbCacheHandler(CacheHandler):
    """Stores the Spotify token of a SpotifyConnection in the database."""

    def __init__(self, connection):
        self.connection = connection

    def get_cached_token(self):
        token = self.connection.token_dict()
        if token is None:
            return None
        token['scope'] = app.config.get('SPOTIPY_PERMISSION_SCOPE')
        return token

    def save_token_to_cache(self, token_info):
        # updated in place, so two requests refreshing the token at the same time don't conflict
        self.connection.set_token(token_info)
        db.session.commit()
        return None
