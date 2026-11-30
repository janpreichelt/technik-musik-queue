import secrets
import string
import time
from datetime import datetime, timedelta, timezone

from flask_login import UserMixin
from sqlalchemy import func, text
from sqlalchemy.exc import OperationalError
from werkzeug.security import generate_password_hash, check_password_hash

from app import app, db
from app import login

PARTY_KEY_LENGTH = 6
PARTY_KEY_CHARACTERS = string.ascii_uppercase + string.digits

# pbkdf2 keeps the hash below 128 characters, so it fits the `user.password` column of
# databases created by older versions. (Werkzeug's default scrypt hashes are longer.)
PASSWORD_HASH_METHOD = 'pbkdf2:sha256:1000000'

DEFAULT_ENQUEUE_COOLDOWN = 60

# Selectable looks. Per party (guest page, beamer, party management) and per user (own pages).
THEMES = {'spotify': 'Spotify-Grün', 'dark': 'Dark Dashboard', 'synthwave': 'Synthwave'}
THEME_COLORS = {'spotify': '#1DB954', 'dark': '#121213', 'synthwave': '#14002e'}  # browser bar colour
DEFAULT_THEME = 'spotify'
UPCOMING_MAX_AGE_HOURS = 3
DEFAULT_TRACK_MS = 4 * 60 * 1000  # for wishes stored before durations were saved
PLAYED_BUFFER_SECONDS = 10 * 60  # the song that was running when the wish was queued


def id_generator(length=PARTY_KEY_LENGTH, characters=PARTY_KEY_CHARACTERS):
    # secrets instead of random: party keys are the only thing protecting a party
    return ''.join(secrets.choice(characters) for _ in range(length))


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


@login.user_loader
def load_user(identifier):
    try:
        return db.session.get(User, int(identifier))
    except (TypeError, ValueError):
        return None


class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)

    username = db.Column(db.String(32), index=True, unique=True)
    password = db.Column(db.String(255))
    is_admin = db.Column(db.Boolean, nullable=False, default=False)
    theme = db.Column(db.String(32), nullable=False, default=DEFAULT_THEME)
    # legacy, only read once to migrate old tokens into SpotifyConnection
    oauth_token = db.relationship('OAuthToken', backref='user', uselist=False, cascade='all, delete-orphan')
    parties = db.relationship('Party', back_populates='owner', order_by='Party.created_at.desc()',
                              cascade='all, delete-orphan')
    spotify_connections = db.relationship('SpotifyConnection', back_populates='owner',
                                          order_by='SpotifyConnection.created_at.asc()',
                                          cascade='all, delete-orphan')

    @property
    def default_connection(self):
        for connection in self.spotify_connections:
            if connection.is_default:
                return connection
        return self.spotify_connections[0] if self.spotify_connections else None

    def set_password(self, password):
        self.password = generate_password_hash(password, method=PASSWORD_HASH_METHOD)

    def check_password(self, password):
        if not self.password:
            return False
        return check_password_hash(self.password, password)

    def __init__(self, username, is_admin=False):
        self.username = username
        self.is_admin = is_admin


class SpotifyConnection(db.Model):
    """A Spotify developer app (client id/secret) plus the account that logged in with it.

    Everyone in the Technik-AG has their own Spotify app, and a different account is used
    depending on the event. A user can have several connections, one is the default for
    their parties, and each party can pick another one.
    """
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False, index=True)
    owner = db.relationship('User', back_populates='spotify_connections')

    name = db.Column(db.String(64), nullable=False)
    is_default = db.Column(db.Boolean, nullable=False, default=False)
    # empty: use the app from the server config (SPOTIPY_CLIENT_ID / SPOTIPY_CLIENT_SECRET)
    client_id = db.Column(db.String(64))
    client_secret = db.Column(db.String(64))
    spotify_user = db.Column(db.String(255))  # display name of the connected Spotify account

    access_token = db.Column(db.Text)
    token_type = db.Column(db.String(32))
    expires_in = db.Column(db.Integer)
    expires_at = db.Column(db.Integer)
    refresh_token = db.Column(db.Text)
    created_at = db.Column(db.DateTime, default=utcnow)

    def __init__(self, owner, name, client_id=None, client_secret=None):
        self.owner = owner
        self.name = name
        self.client_id = client_id or None
        self.client_secret = client_secret or None
        self.is_default = False

    @property
    def uses_server_app(self):
        return not self.client_id

    @property
    def is_connected(self):
        return bool(self.refresh_token or self.access_token)

    def clear_token(self):
        self.access_token = None
        self.token_type = None
        self.expires_in = None
        self.expires_at = None
        self.refresh_token = None
        self.spotify_user = None

    def set_token(self, token_info):
        self.access_token = token_info.get('access_token')
        self.token_type = token_info.get('token_type')
        self.expires_in = token_info.get('expires_in')
        self.expires_at = token_info.get('expires_at')
        # Spotify does not always send a new refresh token, keep the old one then
        self.refresh_token = token_info.get('refresh_token') or self.refresh_token

    def token_dict(self):
        if not self.is_connected:
            return None
        return {'access_token': self.access_token, 'token_type': self.token_type,
                'expires_in': self.expires_in, 'expires_at': self.expires_at,
                'refresh_token': self.refresh_token}


class Party(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'))

    owner = db.relationship('User', back_populates='parties')
    # empty: the owner's default connection is used
    spotify_connection_id = db.Column(db.Integer, db.ForeignKey('spotify_connection.id'), nullable=True)
    spotify_connection = db.relationship('SpotifyConnection')
    party_key = db.Column(db.String(PARTY_KEY_LENGTH), unique=True, default=id_generator, index=True)
    name = db.Column(db.String(64))
    # guests can only send requests while the party is active
    active = db.Column(db.Boolean, nullable=False, default=True)
    theme = db.Column(db.String(32), nullable=False, default=DEFAULT_THEME)
    created_at = db.Column(db.DateTime, default=utcnow)
    # set when the host deletes the party: hidden right away, purged a few minutes later (undo window)
    deleted_at = db.Column(db.DateTime, nullable=True)
    config = db.relationship('PartyConfig', backref='party', uselist=False, cascade='all, delete-orphan')
    requests = db.relationship('SongRequest', back_populates='party', cascade='all, delete-orphan',
                               lazy='dynamic')

    def __init__(self, config, owner, name=None):
        self.config = config
        self.owner = owner
        self.name = name
        self.active = True

    @property
    def display_name(self):
        return self.name or 'Party {}'.format(self.party_key)

    @property
    def active_connection(self):
        """Spotify connection this party plays on: its own, or the owner's default."""
        return self.spotify_connection or self.owner.default_connection

    @property
    def uses_wishlist(self):
        """Requests are collected in a wishlist instead of going straight to the Spotify queue."""
        return self.config.require_approval or self.config.allow_voting

    @property
    def uses_auto_dj(self):
        """The most voted wish is queued automatically shortly before the current song ends."""
        return self.config.allow_voting and not self.config.require_approval

    def pending_requests(self):
        """Pending wishes, most votes first, then oldest first."""
        # correlated subquery instead of GROUP BY: works with MariaDB's ONLY_FULL_GROUP_BY mode
        vote_count = (db.select(func.count(Vote.id))
                      .where(Vote.request_id == SongRequest.id)
                      .correlate(SongRequest)
                      .scalar_subquery())
        return (db.session.query(SongRequest, vote_count)
                .filter(SongRequest.party_id == self.id, SongRequest.status == SongRequest.PENDING)
                .order_by(vote_count.desc(), SongRequest.created_at.asc())
                .all())

    def upcoming_requests(self):
        """Wishes that went into the Spotify queue and haven't played yet, in queue order.

        Spotify's queue endpoint is unreliable (sometimes only 2 entries, no difference between
        queued songs and the rest of the playlist), so we keep track of our own wishes.

        A wish is "played" when we see it as the current track (mark_played). If nobody had the
        page open at that moment (or the server was down), a time limit takes over: queued songs
        play before anything else, so a wish is surely over once all wishes up to it could have
        played completely, plus a buffer for the song that was running when it was queued.
        """
        now = utcnow()
        since = now - timedelta(hours=UPCOMING_MAX_AGE_HOURS)
        queued = (self.requests.filter(SongRequest.status == SongRequest.QUEUED, SongRequest.handled_at >= since)
                  .order_by(SongRequest.handled_at.asc(), SongRequest.id.asc()).all())
        upcoming = []
        playtime = 0  # seconds of wishes up to and including this one
        for wish in queued:
            playtime += (wish.duration_ms or DEFAULT_TRACK_MS) / 1000
            if wish.handled_at + timedelta(seconds=playtime + PLAYED_BUFFER_SECONDS) > now:
                upcoming.append(wish)
        return upcoming

    def mark_played(self, current_track):
        """The current track is a queued wish: it and every wish queued before it are done
        (the Spotify queue is first in, first out). Returns True if something changed.

        Matched by id, and by title + artist, because Spotify sometimes plays another version
        of the same song (single vs. album, other market) with a different id."""
        if not current_track:
            return False
        name = (current_track.get('name') or '').strip().lower()
        artist = (current_track.get('artist') or '').strip().lower()
        playing = None
        for wish in (self.requests.filter_by(status=SongRequest.QUEUED)
                     .order_by(SongRequest.handled_at.asc(), SongRequest.id.asc())):
            if wish.track_id == current_track.get('id') or (
                    name and (wish.name or '').strip().lower() == name
                    and (wish.artist or '').strip().lower() == artist):
                playing = wish
                break
        if playing is None:
            return False
        for wish in self.requests.filter(SongRequest.status == SongRequest.QUEUED,
                                         SongRequest.handled_at <= playing.handled_at):
            wish.mark(SongRequest.PLAYED)
        return True

    def regenerate_key(self):
        self.party_key = unique_party_key()


class PartyConfig(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    party_id = db.Column(db.Integer, db.ForeignKey('party.id'))

    allow_voting = db.Column(db.Boolean)
    allow_moving = db.Column(db.Boolean)  # unused, kept for existing databases
    enqueue_cooldown = db.Column(db.Integer)
    block_explicit = db.Column(db.Boolean, nullable=False, default=False)
    require_approval = db.Column(db.Boolean, nullable=False, default=False)

    def __init__(self, allow_voting=False, allow_moving=False, enqueue_cooldown=DEFAULT_ENQUEUE_COOLDOWN,
                 block_explicit=False, require_approval=False):
        self.allow_voting = allow_voting
        self.allow_moving = allow_moving
        self.enqueue_cooldown = enqueue_cooldown
        self.block_explicit = block_explicit
        self.require_approval = require_approval


class SongRequest(db.Model):
    """A song wished by a guest. Only stored for parties that use the wishlist (approval or voting)."""
    PENDING = 'pending'
    QUEUED = 'queued'      # in the Spotify queue, not played yet
    PLAYED = 'played'      # was seen as the current track (or a later wish played already)
    REJECTED = 'rejected'

    id = db.Column(db.Integer, primary_key=True)
    party_id = db.Column(db.Integer, db.ForeignKey('party.id'), index=True, nullable=False)
    party = db.relationship('Party', back_populates='requests')

    track_id = db.Column(db.String(32), nullable=False)
    name = db.Column(db.String(255))
    artist = db.Column(db.String(255))
    coverart = db.Column(db.String(255))
    explicit = db.Column(db.Boolean, nullable=False, default=False)
    duration_ms = db.Column(db.Integer)

    status = db.Column(db.String(16), nullable=False, default=PENDING, index=True)
    guest_id = db.Column(db.String(32))
    created_at = db.Column(db.DateTime, default=utcnow)
    handled_at = db.Column(db.DateTime)

    votes = db.relationship('Vote', backref='request', cascade='all, delete-orphan', lazy='dynamic')

    def __init__(self, party, track, guest_id):
        self.party = party
        self.track_id = track['id']
        self.name = (track.get('name') or '')[:255]
        self.artist = (track.get('artist') or '')[:255]
        coverart = track.get('coverart')
        self.coverart = coverart if coverart and len(coverart) <= 255 else None
        self.explicit = bool(track.get('explicit'))
        self.duration_ms = track.get('duration_ms') or None
        self.guest_id = guest_id
        self.status = self.PENDING

    def mark(self, status):
        self.status = status
        self.handled_at = utcnow()

    def as_track(self):
        return {'id': self.track_id, 'name': self.name, 'artist': self.artist,
                'coverart': self.coverart, 'explicit': self.explicit}


class Vote(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    request_id = db.Column(db.Integer, db.ForeignKey('song_request.id'), nullable=False, index=True)
    guest_id = db.Column(db.String(32), nullable=False)
    created_at = db.Column(db.DateTime, default=utcnow)

    __table_args__ = (db.UniqueConstraint('request_id', 'guest_id', name='uq_vote_request_guest'),)


class OAuthToken(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    user_id = db.Column(db.Integer, db.ForeignKey('user.id'))

    access_token = db.Column(db.String(250))
    token_type = db.Column(db.String(32))
    expires_in = db.Column(db.Integer)
    expires_at = db.Column(db.Integer)
    refresh_token = db.Column(db.String(250))

    def __init__(self, access_token, token_type, expires_in, expires_at, refresh_token):
        self.access_token = access_token
        self.token_type = token_type
        self.expires_in = expires_in
        self.expires_at = expires_at
        self.refresh_token = refresh_token


def unique_party_key(attempts=20):
    for _ in range(attempts):
        key = id_generator()
        if Party.query.filter_by(party_key=key).first() is None:
            return key
    raise RuntimeError('Could not generate a unique party key')


def create_party(owner, name=None):
    key = unique_party_key()  # before creating the Party, so the lookup does not autoflush a half-built object
    party = Party(PartyConfig(), owner, name=name)
    party.party_key = key
    db.session.add(party)
    return party


# Columns added after the first release. db.create_all() only creates missing tables,
# so existing databases get these via ALTER TABLE on startup.
# (Small enough that Alembic would be overkill.)
_ADDED_COLUMNS = {
    'user': {
        'is_admin': 'BOOLEAN NOT NULL DEFAULT 0',
        'theme': "VARCHAR(32) NOT NULL DEFAULT 'spotify'",
    },
    'party': {
        'theme': "VARCHAR(32) NOT NULL DEFAULT 'spotify'",
        'spotify_connection_id': 'INTEGER NULL',
        'name': 'VARCHAR(64)',
        'active': 'BOOLEAN NOT NULL DEFAULT 1',
        'deleted_at': 'DATETIME NULL',
    },
    'song_request': {
        'duration_ms': 'INTEGER NULL',
    },
    'party_config': {
        'block_explicit': 'BOOLEAN NOT NULL DEFAULT 0',
        'require_approval': 'BOOLEAN NOT NULL DEFAULT 0',
    },
}


def _add_missing_columns():
    inspector = db.inspect(db.engine)
    quote = db.engine.dialect.identifier_preparer.quote  # "user" needs quoting on some databases
    for table, columns in _ADDED_COLUMNS.items():
        existing = {column['name'] for column in inspector.get_columns(table)}
        for column, ddl in columns.items():
            if column not in existing:
                app.logger.warning('Migrating database: adding column %s.%s', table, column)
                with db.engine.begin() as connection:
                    connection.execute(text('ALTER TABLE {} ADD COLUMN {} {}'.format(quote(table), quote(column), ddl)))


def _migrate_oauth_tokens():
    """Move tokens of the old one-token-per-user model into SpotifyConnection (server app)."""
    for token in OAuthToken.query.all():
        user = token.user
        if user is not None and not user.spotify_connections:
            connection = SpotifyConnection(user, 'Spotify')
            connection.is_default = True
            connection.set_token({'access_token': token.access_token, 'token_type': token.token_type,
                                  'expires_in': token.expires_in, 'expires_at': token.expires_at,
                                  'refresh_token': token.refresh_token})
            db.session.add(connection)
            app.logger.warning('Migrated Spotify token of user %s into a connection', user.id)
        db.session.delete(token)


def init_database(retries=30, delay=2):
    """Create/migrate tables and the initial admin user on startup.

    Waits for the database, because in docker compose the app usually starts before MariaDB is ready.
    """
    with app.app_context():
        for attempt in range(1, retries + 1):
            try:
                db.create_all()
                break
            except OperationalError:
                if attempt == retries:
                    raise
                app.logger.warning('Database not reachable yet, retrying (%s/%s)', attempt, retries)
                time.sleep(delay)

        _add_missing_columns()

        # every party needs a config, the rest of the code relies on it
        for party in Party.query.filter(~Party.config.has()).all():
            party.config = PartyConfig()
        _migrate_oauth_tokens()
        # older databases had no admin flag: the first user becomes admin
        if User.query.first() is not None and User.query.filter_by(is_admin=True).first() is None:
            User.query.order_by(User.id).first().is_admin = True
        db.session.commit()

        if db.session.query(User.id).first() is not None:
            return

        username = app.config.get('ADMIN_USER') or 'admin'
        password = app.config.get('ADMIN_PASSWORD')
        generated = password is None
        if generated:
            password = secrets.token_urlsafe(16)

        user = User(username=username, is_admin=True)
        user.set_password(password)
        db.session.add(user)
        create_party(user, name='Meine Party')
        db.session.commit()

        if generated:
            app.logger.warning('Created initial user "%s" with generated password: %s  '
                               '(shown only once, change it in the user panel)', username, password)
        else:
            app.logger.warning('Created initial user "%s" with the password from ADMIN_PASSWORD', username)
