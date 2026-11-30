import os
from datetime import timedelta
from urllib.parse import quote_plus


def _env_bool(name, default=False):
    value = os.environ.get(name)
    if value is None:
        return default
    return value.strip().lower() in ('1', 'true', 'yes', 'on')


def _env_int(name, default):
    try:
        return int(os.environ.get(name, default))
    except ValueError:
        return default


class Config(object):
    # Flask
    # Must be set via environment, otherwise sessions break on every restart.
    # app.py falls back to a random key and logs a warning if it is missing.
    SECRET_KEY = os.environ.get('SECRET_KEY')
    MAX_CONTENT_LENGTH = 16 * 1024  # the app only receives tiny forms

    # Cookies
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = 'Lax'
    SESSION_COOKIE_SECURE = _env_bool('COOKIE_SECURE')
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = 'Lax'
    REMEMBER_COOKIE_SECURE = _env_bool('COOKIE_SECURE')
    REMEMBER_COOKIE_DURATION = timedelta(days=14)

    # CSRF: tokens stay bound to the session, but do not expire after an hour,
    # otherwise guests with a party page open on their phone get errors.
    WTF_CSRF_TIME_LIMIT = None

    # Number of reverse proxies in front of the app (e.g. 1 for Caddy/nginx).
    # Only set this if a proxy is actually in front, otherwise clients can spoof their IP.
    TRUSTED_PROXIES = _env_int('TRUSTED_PROXIES', 0)

    # Live updates: how often pages check for changes, and how long Spotify data is cached.
    # Worst case until a song change shows up: poll + cache. Spotify gets at most one request
    # per party per cache period, no matter how many phones are watching.
    LIVE_POLL_SECONDS = max(2, _env_int('LIVE_POLL_SECONDS', 4))
    STATE_CACHE_SECONDS = max(1, _env_int('STATE_CACHE_SECONDS', 3))

    # Public address guests use, e.g. https://musik.example.de. Used for the QR code.
    # If empty, the address of the current request is used.
    PUBLIC_URL = os.environ.get('PUBLIC_URL', '')

    # Auto-DJ: queues the most voted wish shortly before the current song ends (voting parties only)
    # legal pages: who runs this instance (shown on /datenschutz, line breaks allowed with \n),
    # optional links to an existing imprint and privacy policy (e.g. the school's)
    PRIVACY_CONTACT = os.environ.get('PRIVACY_CONTACT', '').replace('\\n', '\n').strip()
    PRIVACY_URL = os.environ.get('PRIVACY_URL', '').strip()
    IMPRINT_URL = os.environ.get('IMPRINT_URL', '').strip()
    # wishes and votes are deleted this many days after they were made, 0 keeps them forever
    DATA_RETENTION_DAYS = max(_env_int('DATA_RETENTION_DAYS', 30), 0)
    MAINTENANCE_ENABLED = _env_bool('MAINTENANCE_ENABLED', True)  # cleanup thread (tests turn it off)

    # cover images are fetched by the server and cached here (default: a folder in the temp directory)
    COVER_CACHE_DIR = os.environ.get('COVER_CACHE_DIR', '')
    COVER_CACHE_MB = max(_env_int('COVER_CACHE_MB', 200), 10)

    AUTO_DJ_ENABLED = _env_bool('AUTO_DJ_ENABLED', True)
    AUTO_DJ_INTERVAL = _env_int('AUTO_DJ_INTERVAL', 10)  # seconds between checks
    AUTO_DJ_LEAD_TIME = _env_int('AUTO_DJ_LEAD_TIME', 30)  # queue the wish this many seconds before the end

    # Rate limiting
    RATELIMIT_STORAGE_URI = os.environ.get('RATELIMIT_STORAGE_URI', 'memory://')
    RATELIMIT_LOGIN = os.environ.get('RATELIMIT_LOGIN', '10 per minute;50 per hour')
    # Guests at a party often share one IP (school WiFi / NAT), so these are generous.
    RATELIMIT_PARTY_VIEW = os.environ.get('RATELIMIT_PARTY_VIEW', '600 per minute')
    RATELIMIT_PARTY_ENQUEUE = os.environ.get('RATELIMIT_PARTY_ENQUEUE', '60 per minute')
    # requests for party keys that don't exist, per IP (protects against guessing keys)
    RATELIMIT_UNKNOWN_PARTY = os.environ.get('RATELIMIT_UNKNOWN_PARTY', '30 per minute')
    # cheap change check every page polls (LIVE_POLL_SECONDS, paused in background tabs)
    RATELIMIT_PARTY_LIVE = os.environ.get('RATELIMIT_PARTY_LIVE', '3000 per minute')  # ~200 phones at 4 s

    # Login
    # only used on first run, every new database will have this user.
    # If ADMIN_PASSWORD is not set, a random one is generated and printed to the log once.
    ADMIN_USER = os.environ.get('ADMIN_USER', 'admin')
    ADMIN_PASSWORD = os.environ.get('ADMIN_PASSWORD') or None

    # Database
    SQLALCHEMY_DATABASE_URI = os.environ.get('DATABASE_URL') or \
        "mariadb+mariadbconnector://{}:{}@{}:{}/{}".format(
            quote_plus(os.environ.get('DATABASE_USER', 'spotipy')),
            quote_plus(os.environ.get('DATABASE_PASSWORD', 'spotipy')),
            os.environ.get('DATABASE_SERVER', '127.0.0.1'),
            os.environ.get('DATABASE_PORT', '3307'),
            os.environ.get('DATABASE_PATH', 'spotipy'))
    SQLALCHEMY_ENGINE_OPTIONS = {'pool_pre_ping': True}
    SQLALCHEMY_TRACK_MODIFICATIONS = False

    # Spotipy
    # Optional server-wide Spotify app. Usually every host adds their own app in the dashboard instead.
    SPOTIPY_CLIENT_ID = os.environ.get('SPOTIPY_CLIENT_ID', '')
    SPOTIPY_CLIENT_SECRET = os.environ.get('SPOTIPY_CLIENT_SECRET', '')
    # Must be registered exactly like this in every Spotify app.
    # Default: PUBLIC_URL + /authorize, or the local address.
    SPOTIPY_REDIRECT_URI = os.environ.get('SPOTIPY_REDIRECT_URI') or \
        (os.environ.get('PUBLIC_URL', '').rstrip('/') + '/authorize' if os.environ.get('PUBLIC_URL')
         else 'http://127.0.0.1:5000/authorize')
    # Country for search and track lookups, so only tracks playable there are offered.
    # A fixed code instead of market=from_token: that needs the extra scope user-read-private.
    SPOTIFY_MARKET = os.environ.get('SPOTIFY_MARKET', 'DE').strip().upper() or 'DE'

    # Least privilege: only what the app actually uses
    # (read current track / playback state, add to queue).
    SPOTIPY_PERMISSION_SCOPE = os.environ.get(
        'SPOTIPY_PERMISSION_SCOPE',
        "user-read-currently-playing user-read-playback-state user-modify-playback-state")
