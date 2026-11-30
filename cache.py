from spotipy import CacheHandler

from app import app, db
from models import OAuthToken


class DbCacheHandler(CacheHandler):

    def __init__(self, owner):
        self.owner = owner

    def get_cached_token(self):
        token = self.owner.oauth_token

        if token is None:
            return None

        return {"access_token": token.access_token, "token_type": token.token_type, "expires_in": token.expires_in,
                "scope": app.config.get('SPOTIPY_PERMISSION_SCOPE'), "expires_at": token.expires_at,
                "refresh_token": token.refresh_token}

    def save_token_to_cache(self, token_info):
        token = self.owner.oauth_token

        # Update in place instead of delete + insert, so two requests refreshing
        # the token at the same time do not crash each other.
        if token is None:
            token = OAuthToken(access_token=None, token_type=None, expires_in=None, expires_at=None,
                               refresh_token=None)
            db.session.add(token)
            self.owner.oauth_token = token

        token.access_token = token_info.get('access_token')
        token.token_type = token_info.get('token_type')
        token.expires_in = token_info.get('expires_in')
        token.expires_at = token_info.get('expires_at')
        # Spotify does not always send a new refresh token, keep the old one then
        token.refresh_token = token_info.get('refresh_token') or token.refresh_token

        db.session.commit()
        return None
