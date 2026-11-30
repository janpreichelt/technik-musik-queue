import secrets
import string
import time
from datetime import datetime, timezone

from flask_login import UserMixin
from sqlalchemy.exc import OperationalError
from werkzeug.security import generate_password_hash, check_password_hash

from app import app, db
from app import login

PARTY_KEY_LENGTH = 6
PARTY_KEY_CHARACTERS = string.ascii_uppercase + string.digits

# pbkdf2 keeps the hash below 128 characters, so it fits the existing `user.password` column.
# (Werkzeug's default scrypt hashes are longer and would not fit in databases created by older versions.)
PASSWORD_HASH_METHOD = 'pbkdf2:sha256:1000000'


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
    oauth_token = db.relationship('OAuthToken', backref='user', uselist=False)
    parties = db.relationship('Party', back_populates='owner')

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
    created_at = db.Column(db.DateTime, default=utcnow)
    config = db.relationship('PartyConfig', backref='party', uselist=False)

    def __init__(self, config, owner):
        self.config = config
        self.owner = owner


class PartyConfig(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    party_id = db.Column(db.Integer, db.ForeignKey('party.id'))

    allow_voting = db.Column(db.Boolean)
    allow_moving = db.Column(db.Boolean)
    enqueue_cooldown = db.Column(db.Integer)

    def __init__(self, allow_voting, allow_moving, enqueue_cooldown):
        self.allow_voting = allow_voting
        self.allow_moving = allow_moving
        self.enqueue_cooldown = enqueue_cooldown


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


def init_database(retries=30, delay=2):
    """Create tables and the initial admin user on first start.

    Replaces the old unauthenticated /init route. Waits for the database,
    because in docker compose the app usually starts before MariaDB is ready.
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

        party_config = PartyConfig(allow_voting=False, allow_moving=False, enqueue_cooldown=60)
        db.session.add(party_config)
        db.session.add(Party(party_config, user))

        db.session.commit()

        if generated:
            app.logger.warning('Created initial user "%s" with generated password: %s  '
                               '(shown only once, change it or set ADMIN_PASSWORD)', username, password)
        else:
            app.logger.warning('Created initial user "%s" with the password from ADMIN_PASSWORD', username)
