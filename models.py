import secrets
import string
import time
from datetime import datetime, timezone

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
    oauth_token = db.relationship('OAuthToken', backref='user', uselist=False, cascade='all, delete-orphan')
    parties = db.relationship('Party', back_populates='owner', order_by='Party.created_at.desc()')

    def set_password(self, password):
        self.password = generate_password_hash(password, method=PASSWORD_HASH_METHOD)

    def check_password(self, password):
        if not self.password:
            return False
        return check_password_hash(self.password, password)

    def __init__(self, username):
        self.username = username


class Party(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    owner_id = db.Column(db.Integer, db.ForeignKey('user.id'))

    owner = db.relationship('User', back_populates='parties')
    party_key = db.Column(db.String(PARTY_KEY_LENGTH), unique=True, default=id_generator, index=True)
    name = db.Column(db.String(64))
    # guests can only send requests while the party is active
    active = db.Column(db.Boolean, nullable=False, default=True)
    created_at = db.Column(db.DateTime, default=utcnow)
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
    QUEUED = 'queued'
    REJECTED = 'rejected'

    id = db.Column(db.Integer, primary_key=True)
    party_id = db.Column(db.Integer, db.ForeignKey('party.id'), index=True, nullable=False)
    party = db.relationship('Party', back_populates='requests')

    track_id = db.Column(db.String(32), nullable=False)
    name = db.Column(db.String(255))
    artist = db.Column(db.String(255))
    coverart = db.Column(db.String(255))
    explicit = db.Column(db.Boolean, nullable=False, default=False)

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
    'party': {
        'name': 'VARCHAR(64)',
        'active': 'BOOLEAN NOT NULL DEFAULT 1',
    },
    'party_config': {
        'block_explicit': 'BOOLEAN NOT NULL DEFAULT 0',
        'require_approval': 'BOOLEAN NOT NULL DEFAULT 0',
    },
}


def _add_missing_columns():
    inspector = db.inspect(db.engine)
    for table, columns in _ADDED_COLUMNS.items():
        existing = {column['name'] for column in inspector.get_columns(table)}
        for column, ddl in columns.items():
            if column not in existing:
                app.logger.warning('Migrating database: adding column %s.%s', table, column)
                with db.engine.begin() as connection:
                    connection.execute(text('ALTER TABLE {} ADD COLUMN {} {}'.format(table, column, ddl)))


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
        db.session.commit()

        if db.session.query(User.id).first() is not None:
            return

        username = app.config.get('ADMIN_USER') or 'admin'
        password = app.config.get('ADMIN_PASSWORD')
        generated = password is None
        if generated:
            password = secrets.token_urlsafe(16)

        user = User(username=username)
        user.set_password(password)
        db.session.add(user)
        create_party(user, name='Meine Party')
        db.session.commit()

        if generated:
            app.logger.warning('Created initial user "%s" with generated password: %s  '
                               '(shown only once, change it in the user panel)', username, password)
        else:
            app.logger.warning('Created initial user "%s" with the password from ADMIN_PASSWORD', username)
