import re
import secrets
import time
from urllib.parse import urlsplit

import spotipy
from flask import render_template, url_for, request, redirect, flash, session
from flask_limiter.util import get_remote_address
from flask_login import login_user, current_user, logout_user, login_required
from flask_wtf.csrf import CSRFError
from spotipy.exceptions import SpotifyException
from spotipy.oauth2 import SpotifyOAuth, SpotifyOauthError
from werkzeug.security import check_password_hash, generate_password_hash

from app import app, limiter
from cache import DbCacheHandler
from forms import LoginForm
from models import User, Party, PARTY_KEY_LENGTH, PASSWORD_HASH_METHOD

TRACK_ID_PATTERN = re.compile(r'^[0-9A-Za-z]{22}$')
PARTY_KEY_PATTERN = re.compile(r'^[A-Z0-9]{%d}$' % PARTY_KEY_LENGTH)
MAX_SEARCH_LENGTH = 100
OAUTH_STATE_SESSION_KEY = 'spotify_oauth_state'
ENQUEUE_SESSION_KEY = 'last_enqueue'

# Used to make failed logins for unknown usernames take as long as for known ones
# (otherwise usernames can be guessed by timing the response).
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_hex(16), method=PASSWORD_HASH_METHOD)

PARTY_NOT_FOUND = 'Party konnte nicht gefunden werden'
PARTY_NOT_STARTED = 'Party wurde noch nicht gestartet, bitte versuche es später erneut'


def normalize_party_key(party_key):
    party_key = (party_key or '').strip().upper()
    return party_key if PARTY_KEY_PATTERN.match(party_key) else None


def party_rate_limit_key():
    return '{}:{}'.format(get_remote_address(), request.view_args.get('party_key', ''))


def is_safe_redirect_target(target):
    """Only allow relative redirects to this site (prevents open redirects via ?next=)."""
    if not target:
        return False
    target = target.replace('\\', '/')
    parts = urlsplit(target)
    return not parts.scheme and not parts.netloc and target.startswith('/') and not target.startswith('//')


@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    flash('Deine Sitzung ist abgelaufen, bitte versuche es erneut.')
    referrer = request.referrer
    if referrer and urlsplit(referrer).netloc == request.host:
        return redirect(referrer)
    return redirect(url_for('index'))


@app.errorhandler(429)
def handle_rate_limit(error):
    return render_template('error.html', title='Zu viele Anfragen',
                           message='Zu viele Anfragen, bitte warte kurz.'), 429


@app.route('/', methods=['GET'])
def index():
    if 'party_key' in request.args:
        party_key = normalize_party_key(request.args.get('party_key'))
        if party_key is None:
            flash(PARTY_NOT_FOUND)
            return redirect(url_for('index'))
        return redirect(url_for('party_view', party_key=party_key))

    return render_template('index.html', title='Musikwünsche')


@app.route('/party/<party_key>', methods=['GET', 'POST'])
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_VIEW'], key_func=party_rate_limit_key, methods=['GET'])
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_ENQUEUE'], key_func=party_rate_limit_key, methods=['POST'])
def party_view(party_key):
    normalized_key = normalize_party_key(party_key)
    party = Party.query.filter_by(party_key=normalized_key).first() if normalized_key else None

    if party is None:
        flash(PARTY_NOT_FOUND)
        return redirect(url_for('index'))

    if normalized_key != party_key:
        return redirect(url_for('party_view', party_key=normalized_key))

    auth_manager = get_auth_manager(party.owner)

    try:
        if not auth_manager.validate_token(auth_manager.get_cached_token()):
            flash(PARTY_NOT_STARTED)
            return redirect(url_for('index'))

        spotify = spotipy.Spotify(auth_manager=auth_manager)
        current = spotify.currently_playing()
    except (SpotifyException, SpotifyOauthError):
        app.logger.exception('Spotify request failed for party %s', party.id)
        flash(PARTY_NOT_STARTED)
        return redirect(url_for('index'))

    if current is None:
        flash(PARTY_NOT_STARTED)
        return redirect(url_for('index'))

    # item is None while e.g. an ad or some podcasts are playing
    current_track = get_formatted_track(current.get('item'))

    if request.method == 'POST':
        return enqueue_track(party, spotify)

    search = (request.args.get('search') or '').strip()[:MAX_SEARCH_LENGTH]
    if search:
        try:
            items = spotify.search(q=search, limit=10, type='track')['tracks']['items']
        except SpotifyException:
            app.logger.exception('Spotify search failed for party %s', party.id)
            items = []
        formatted_results = [track for track in map(get_formatted_track, items) if track is not None]
        return render_template('party.html',
                               title="Musikwünsche",
                               party=party,
                               current_track=current_track,
                               results=formatted_results,
                               search=search)

    return render_template('party.html',
                           title="Musikwünsche",
                           party=party,
                           current_track=current_track,
                           added='added' in request.args)


def enqueue_track(party, spotify):
    party_url = url_for('party_view', party_key=party.party_key)

    track_id = request.form.get('id', '')
    if not TRACK_ID_PATTERN.match(track_id):
        flash('Ungültiger Song')
        return redirect(party_url)

    # Per-guest cooldown from the party config. Bound to the session cookie,
    # because guests at a party usually share one IP. The IP based limit above
    # is the hard ceiling against scripts that drop their cookies.
    cooldown = (party.config.enqueue_cooldown or 0) if party.config else 0
    last_enqueues = session.get(ENQUEUE_SESSION_KEY) or {}
    now = time.time()
    remaining = int(last_enqueues.get(party.party_key, 0) + cooldown - now)
    if remaining > 0:
        flash('Bitte warte noch {} Sekunden, bevor du den nächsten Song wünschst.'.format(remaining))
        return redirect(party_url)

    try:
        spotify.add_to_queue('spotify:track:' + track_id)
    except SpotifyException:
        app.logger.exception('Adding track to queue failed for party %s', party.id)
        flash('Song konnte nicht hinzugefügt werden, bitte versuche es später erneut.')
        return redirect(party_url)

    last_enqueues[party.party_key] = now
    session[ENQUEUE_SESSION_KEY] = last_enqueues
    return redirect(party_url + '?added')


@app.route('/user')
@login_required
def user_view():
    parties = Party.query.filter_by(owner_id=current_user.id).all()
    auth_manager = get_auth_manager(current_user)

    if auth_manager.cache_handler.get_cached_token() is None:
        return render_spotify_connect(parties)

    try:
        current = spotipy.Spotify(auth_manager=auth_manager).currently_playing()
    except (SpotifyException, SpotifyOauthError):
        # e.g. the app access was revoked in the Spotify account
        app.logger.exception('Spotify request failed for user %s', current_user.id)
        return render_spotify_connect(parties)

    current_track = get_formatted_track(current.get('item')) if current else None
    return render_template('user.html', title='Benutzer', parties=parties, current_track=current_track)


def render_spotify_connect(parties):
    # OAuth state protects against login CSRF: without it, anyone could make a logged-in
    # host open /authorize?code=... and link the attacker's Spotify account.
    state = secrets.token_urlsafe(32)
    session[OAUTH_STATE_SESSION_KEY] = state
    auth_uri = get_auth_manager(current_user, state=state).get_authorize_url()
    return render_template('user.html', title='Benutzer', auth_uri=auth_uri, parties=parties)


@app.route('/authorize')
@login_required
def authorize():
    expected_state = session.pop(OAUTH_STATE_SESSION_KEY, None)
    state = request.args.get('state', '')

    if not expected_state or not secrets.compare_digest(expected_state, state):
        flash('Spotify Verbindung fehlgeschlagen, bitte versuche es erneut.')
        return redirect(url_for('user_view'))

    code = request.args.get('code')
    if not code:
        flash('Spotify Verbindung wurde abgebrochen.')
        return redirect(url_for('user_view'))

    try:
        get_auth_manager(current_user).get_access_token(code, as_dict=False, check_cache=False)
    except SpotifyOauthError:
        app.logger.exception('Spotify token exchange failed for user %s', current_user.id)
        flash('Spotify Verbindung fehlgeschlagen, bitte versuche es erneut.')

    return redirect(url_for('user_view'))


@app.route('/login', methods=['GET', 'POST'])
@limiter.limit(lambda: app.config['RATELIMIT_LOGIN'], methods=['POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('index'))

    form = LoginForm()

    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user is None:
            check_password_hash(_DUMMY_PASSWORD_HASH, form.password.data)
            password_ok = False
        else:
            password_ok = user.check_password(form.password.data)

        if not password_ok:
            flash('Invalid username or password')
            return redirect(url_for('login'))

        login_user(user, remember=form.remember_me.data)
        next_uri = request.args.get('next')
        if not is_safe_redirect_target(next_uri):
            next_uri = None
        return redirect(next_uri or url_for('index'))

    return render_template('login.html', title="Login", form=form)


@app.route('/logout', methods=['POST'])
def logout():
    logout_user()
    return redirect(url_for('index'))


def get_auth_manager(owner, state=None):
    return SpotifyOAuth(client_id=app.config.get('SPOTIPY_CLIENT_ID'),
                        client_secret=app.config.get('SPOTIPY_CLIENT_SECRET'),
                        redirect_uri=app.config.get('SPOTIPY_REDIRECT_URI'),
                        scope=app.config.get('SPOTIPY_PERMISSION_SCOPE'),
                        cache_handler=DbCacheHandler(owner=owner),
                        state=state,
                        show_dialog=True)


def get_formatted_track(track):
    if not track or track.get('type', 'track') != 'track' or not track.get('id'):
        return None

    artists = track.get('artists') or []
    images = (track.get('album') or {}).get('images') or []
    return {
        'id': track['id'],
        'name': track.get('name', ''),
        'artist': artists[0].get('name', '') if artists else '',
        'coverart': images[0].get('url') if images else None,
    }
