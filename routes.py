"""Public routes: start page, login/logout and everything guests see."""
import hashlib
import json
import re
import secrets
import time
from functools import lru_cache
from urllib.parse import urlsplit

import segno
from flask import render_template, url_for, request, redirect, flash, session, abort, jsonify, send_from_directory, g
from flask_limiter.util import get_remote_address
from flask_login import login_user, current_user, logout_user
from flask_wtf.csrf import CSRFError
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from app import app, db, limiter
from covers import with_cover
from idempotency import idempotent
from forms import LoginForm
from models import User, Party, SongRequest, Vote, PARTY_KEY_LENGTH, PASSWORD_HASH_METHOD, THEMES, THEME_COLORS, DEFAULT_THEME
from spotify_service import (SPOTIFY_ERRORS, get_party_state, get_party_spotify, format_track, queue_track,
                             upcoming_tracks)

TRACK_ID_PATTERN = re.compile(r'^[0-9A-Za-z]{22}$')
PARTY_KEY_PATTERN = re.compile(r'^[A-Z0-9]{%d}$' % PARTY_KEY_LENGTH)
MAX_SEARCH_LENGTH = 100
SEARCH_RESULTS = 10
QUEUE_DISPLAY = 10
ENQUEUE_SESSION_KEY = 'last_enqueue'
GUEST_SESSION_KEY = 'guest_id'

# Used to make failed logins for unknown usernames take as long as for known ones
# (otherwise usernames can be guessed by timing the response).
_DUMMY_PASSWORD_HASH = generate_password_hash(secrets.token_hex(16), method=PASSWORD_HASH_METHOD)

PARTY_NOT_FOUND = 'Party konnte nicht gefunden werden'
PARTY_NOT_STARTED = 'Party wurde noch nicht gestartet, bitte versuche es später erneut'


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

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


def get_guest_id():
    """Anonymous per-browser id, used for votes and the request cooldown."""
    guest_id = session.get(GUEST_SESSION_KEY)
    if not guest_id:
        guest_id = secrets.token_hex(16)
        session[GUEST_SESSION_KEY] = guest_id
    return guest_id


def load_party(party_key):
    """Party for a key from the URL, or None. Lowercase keys are accepted.

    Misses are counted per IP (see unknown_party_limit), so keys can't be guessed by trying."""
    normalized_key = normalize_party_key(party_key)
    party = (Party.query.filter_by(party_key=normalized_key, deleted_at=None).first()
             if normalized_key else None)
    if party is None:
        g.unknown_party = True
    return party


# The normal party limits count per IP *and* key, so every guessed key would start with a fresh
# budget. This one counts only requests for keys that don't exist, per IP. Typos at a party
# (everyone behind one school IP) stay far below it, trying out keys becomes hopeless.
unknown_party_limit = limiter.limit(lambda: app.config['RATELIMIT_UNKNOWN_PARTY'], key_func=get_remote_address,
                                    scope='unknown-party', deduct_when=lambda response: g.get('unknown_party', False))


def public_party_url(party):
    base = app.config.get('PUBLIC_URL')
    if base:
        return base.rstrip('/') + url_for('party_view', party_key=party.party_key)
    return url_for('party_view', party_key=party.party_key, _external=True)


@lru_cache(maxsize=128)
def qr_data_uri(url):
    return segno.make(url, error='m').svg_data_uri(scale=10, border=2, dark='#191414', light='#ffffff')


@app.context_processor
def template_helpers():
    return {'public_party_url': public_party_url, 'qr_data_uri': qr_data_uri, 'page_theme': page_theme(),
            'theme_colors': THEME_COLORS, 'privacy_link': privacy_link(), 'imprint_link': legal_url('IMPRINT_URL')}


def legal_url(setting):
    """An imprint or privacy URL from the config, only http(s) so a typo can't become a script link."""
    url = app.config.get(setting) or ''
    return url if urlsplit(url).scheme in ('http', 'https') and urlsplit(url).netloc else None


def privacy_link():
    return legal_url('PRIVACY_URL') or url_for('privacy')


def page_theme():
    """Look of the current page: the party's on party pages (g.theme), else the user's own."""
    theme = g.get('theme') or (current_user.theme if current_user.is_authenticated else None)
    return theme if theme in THEMES else DEFAULT_THEME


def cooldown_remaining(party):
    cooldown = party.config.enqueue_cooldown or 0
    last = (session.get(ENQUEUE_SESSION_KEY) or {}).get(party.party_key, 0)
    return max(0, int(last + cooldown - time.time()))


def start_cooldown(party):
    last_enqueues = session.get(ENQUEUE_SESSION_KEY) or {}
    last_enqueues[party.party_key] = time.time()
    session[ENQUEUE_SESSION_KEY] = last_enqueues


def wishes_with_votes(party, guest_id=None):
    """Pending wishes as dicts for templates/JSON: track info, vote count, voted by this guest."""
    pending = party.pending_requests()
    voted = set()
    if guest_id and pending:
        voted = {vote.request_id for vote in Vote.query.filter(
            Vote.guest_id == guest_id, Vote.request_id.in_([wish.id for wish, _ in pending]))}
    return [dict(wish.as_track(), request_id=wish.id, votes=votes, voted=wish.id in voted)
            for wish, votes in pending]


def add_vote(song_request, guest_id):
    """Returns False if the guest already voted for this request."""
    db.session.add(Vote(request_id=song_request.id, guest_id=guest_id))
    try:
        db.session.commit()
        return True
    except IntegrityError:
        db.session.rollback()
        return False


# ---------------------------------------------------------------------------
# errors
# ---------------------------------------------------------------------------

@app.errorhandler(CSRFError)
def handle_csrf_error(error):
    flash('Deine Sitzung ist abgelaufen, bitte versuche es erneut.', 'error')
    referrer = request.referrer
    if referrer and urlsplit(referrer).netloc == request.host:
        return redirect(referrer)
    return redirect(url_for('index'))


@app.errorhandler(404)
def handle_not_found(error):
    return render_template('error.html', title='Nicht gefunden', message='Seite nicht gefunden'), 404


@app.errorhandler(429)
def handle_rate_limit(error):
    if request.path.endswith(('.json', '/live')):
        return jsonify(error='rate limited'), 429
    return render_template('error.html', title='Zu viele Anfragen',
                           message='Zu viele Anfragen, bitte warte kurz.'), 429


# ---------------------------------------------------------------------------
# start page, login
# ---------------------------------------------------------------------------

@app.route('/favicon.ico')
def favicon():
    # some browsers ask for /favicon.ico regardless of the <link rel="icon">
    return send_from_directory(app.static_folder, 'favicon-32.png', mimetype='image/png', max_age=86400)


@app.route('/', methods=['GET'])
def index():
    if 'party_key' in request.args:
        party_key = normalize_party_key(request.args.get('party_key'))
        if party_key is None:
            flash(PARTY_NOT_FOUND, 'error')
            return redirect(url_for('index'))
        return redirect(url_for('party_view', party_key=party_key))

    return render_template('index.html', title='Musikwünsche')


@app.route('/datenschutz')
def privacy():
    external = legal_url('PRIVACY_URL')
    if external:
        return redirect(external)
    return render_template('privacy.html', title='Datenschutz', contact=app.config['PRIVACY_CONTACT'],
                           retention_days=app.config['DATA_RETENTION_DAYS'],
                           imprint=legal_url('IMPRINT_URL'))


@app.route('/login', methods=['GET', 'POST'])
@limiter.limit(lambda: app.config['RATELIMIT_LOGIN'], methods=['POST'])
def login():
    if current_user.is_authenticated:
        return redirect(url_for('user_view'))

    form = LoginForm()

    if form.validate_on_submit():
        user = User.query.filter_by(username=form.username.data).first()
        if user is None:
            check_password_hash(_DUMMY_PASSWORD_HASH, form.password.data)
            password_ok = False
        else:
            password_ok = user.check_password(form.password.data)

        if not password_ok:
            flash('Falscher Benutzername oder falsches Passwort', 'error')
            return redirect(url_for('login'))

        login_user(user, remember=form.remember_me.data)
        next_uri = request.args.get('next')
        if not is_safe_redirect_target(next_uri):
            next_uri = None
        return redirect(next_uri or url_for('user_view'))

    return render_template('login.html', title="Login", form=form)


@app.route('/logout', methods=['POST'])
def logout():
    logout_user()
    return redirect(url_for('index'))


# ---------------------------------------------------------------------------
# guest pages
# ---------------------------------------------------------------------------

@app.route('/party/<party_key>', methods=['GET'])
@unknown_party_limit
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_VIEW'], key_func=party_rate_limit_key)
def party_view(party_key):
    party = load_party(party_key)
    if party is None:
        flash(PARTY_NOT_FOUND, 'error')
        return redirect(url_for('index'))
    if party.party_key != party_key:
        return redirect(url_for('party_view', party_key=party.party_key, **request.args))
    g.theme = party.theme

    state = get_party_state(party)
    if not state['connected']:
        if not request.args.get('partial'):  # live refresh: no flash, it would show up much later
            flash(PARTY_NOT_STARTED, 'error')
        return redirect(url_for('index'))

    search = (request.args.get('search') or '').strip()[:MAX_SEARCH_LENGTH]
    results = None
    if search and party.active:
        results = search_tracks(party, search)

    guest_id = get_guest_id()  # set now, so retries of the first wish keep the same id (idempotency)
    return render_template('party.html',
                           title=party.display_name,
                           party=party,
                           current_track=state['current'],
                           queue=upcoming_tracks(party, state, QUEUE_DISPLAY),
                           wishes=wishes_with_votes(party, guest_id) if party.uses_wishlist else [],
                           results=results,
                           search=search,
                           live_version=live_version(party, state),
                           live_page=url_for('party_view', party_key=party.party_key, partial=1))


def search_tracks(party, search):
    spotify = get_party_spotify(party)
    if spotify is None:
        return []
    try:
        # market: only tracks that are playable in that country (Spotify allows max. 10 results per search)
        items = spotify.search(q=search, limit=SEARCH_RESULTS, type='track',
                               market=app.config['SPOTIFY_MARKET'])['tracks']['items']
    except SPOTIFY_ERRORS:
        app.logger.exception('Spotify search failed for party %s', party.id)
        flash('Suche ist gerade nicht möglich, bitte versuche es später erneut.', 'error')
        return []

    tracks = [track for track in map(format_track, items) if track]
    if party.config.block_explicit:
        tracks = [track for track in tracks if not track['explicit']]
    return tracks


@app.route('/party/<party_key>/request', methods=['POST'])
@unknown_party_limit
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_ENQUEUE'], key_func=party_rate_limit_key)
@idempotent
def party_request(party_key):
    party = load_party(party_key)
    if party is None:
        abort(404)
    party_url = url_for('party_view', party_key=party.party_key)

    if not party.active:
        flash('Wünsche sind gerade pausiert.', 'error')
        return redirect(party_url)

    track_id = request.form.get('id', '')
    if not TRACK_ID_PATTERN.match(track_id):
        flash('Ungültiger Song', 'error')
        return redirect(party_url)

    # Per-guest cooldown from the party config. Bound to the session cookie, because guests
    # at a party usually share one IP. The IP based rate limit is the hard ceiling against
    # scripts that drop their cookies.
    remaining = cooldown_remaining(party)
    if remaining > 0:
        flash('Bitte warte noch {} Sekunden, bevor du den nächsten Song wünschst.'.format(remaining), 'error')
        return redirect(party_url)

    # Never trust track data from the form: look it up, so the explicit filter can't be bypassed.
    spotify = get_party_spotify(party)
    try:
        track = format_track(spotify.track(track_id, market=app.config['SPOTIFY_MARKET'])) if spotify else None
    except SPOTIFY_ERRORS:
        track = None
    if track is None:
        flash('Song konnte nicht gefunden werden.', 'error')
        return redirect(party_url)

    if party.config.block_explicit and track['explicit']:
        flash('Explicit-Songs sind auf dieser Party nicht erlaubt.', 'error')
        return redirect(party_url)

    state = get_party_state(party)
    if state['current'] and state['current']['id'] == track_id:
        flash('Der Song läuft gerade schon.', 'info')
        return redirect(party_url)
    if any(upcoming['id'] == track_id for upcoming in upcoming_tracks(party, state, limit=100)):
        flash('Der Song ist schon in der Warteschlange.', 'info')
        return redirect(party_url)

    if party.uses_wishlist:
        return add_wish(party, track, party_url)

    if not queue_track(party, track_id):
        flash('Song konnte nicht hinzugefügt werden, bitte versuche es später erneut.', 'error')
        return redirect(party_url)

    # remembered, so it shows up under "Als Nächstes" (see upcoming_tracks)
    wish = SongRequest(party, track, get_guest_id())
    wish.track_id = track_id  # the id that was actually queued
    wish.mark(SongRequest.QUEUED)
    db.session.add(wish)
    db.session.commit()

    start_cooldown(party)
    flash('„{}“ wurde zur Warteschlange hinzugefügt.'.format(track['name']), 'success')
    return redirect(party_url)


def add_wish(party, track, party_url):
    guest_id = get_guest_id()
    existing = party.requests.filter_by(track_id=track['id'], status=SongRequest.PENDING).first()

    if existing is not None:
        if party.config.allow_voting and add_vote(existing, guest_id):
            flash('Den Song hat schon jemand gewünscht, deine Stimme wurde gezählt.', 'success')
        else:
            flash('Den Song hat schon jemand gewünscht.', 'info')
        return redirect(party_url)

    wish = SongRequest(party, track, guest_id)
    db.session.add(wish)
    db.session.commit()
    if party.config.allow_voting:
        add_vote(wish, guest_id)  # the person who wished it counts as the first vote

    start_cooldown(party)
    if party.config.require_approval:
        flash('Dein Wunsch „{}“ wartet auf Freigabe.'.format(track['name']), 'success')
    else:
        flash('Dein Wunsch „{}“ ist auf der Wunschliste.'.format(track['name']), 'success')
    return redirect(party_url)


@app.route('/party/<party_key>/vote/<int:request_id>', methods=['POST'])
@unknown_party_limit
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_VIEW'], key_func=party_rate_limit_key)
def party_vote(party_key, request_id):
    party = load_party(party_key)
    if party is None:
        abort(404)
    party_url = url_for('party_view', party_key=party.party_key) + '#wishes'

    wants_json = request.accept_mimetypes.best == 'application/json'
    wish = party.requests.filter_by(id=request_id).first()
    if not party.config.allow_voting or wish is None or wish.status != SongRequest.PENDING:
        message = 'Abstimmen ist hier nicht mehr möglich.'
        if wants_json:
            return jsonify(error=message), 409
        flash(message, 'error')
        return redirect(party_url)

    guest_id = get_guest_id()
    # "want" (sent by the optimistic vote script) sets the vote explicitly, so a retried request
    # can't flip it twice; without it (plain form, no JS) a click toggles
    want = request.form.get('want')
    has_vote = Vote.query.filter_by(request_id=wish.id, guest_id=guest_id).first() is not None
    if want is None:
        want = 'off' if has_vote else 'on'
    if want == 'on' and not has_vote:
        add_vote(wish, guest_id)
    elif want == 'off' and has_vote:
        Vote.query.filter_by(request_id=wish.id, guest_id=guest_id).delete()
        db.session.commit()

    if wants_json:
        return jsonify(voted=want == 'on', votes=Vote.query.filter_by(request_id=wish.id).count())
    return redirect(party_url)


# ---------------------------------------------------------------------------
# live refresh
# ---------------------------------------------------------------------------

def live_version(party, state=None):
    """Short fingerprint of everything the live parts of the party/manage page show.
    Pages poll it and only reload those parts when it changes."""
    state = state or get_party_state(party)
    data = [
        party.active, party.config.allow_voting, party.config.require_approval,
        state['current']['id'] if state['current'] else None,
        [track['id'] for track in upcoming_tracks(party, state, QUEUE_DISPLAY)],
        [(wish.id, votes) for wish, votes in party.pending_requests()] if party.uses_wishlist else [],
    ]
    return hashlib.sha1(json.dumps(data).encode()).hexdigest()[:16]


@app.route('/party/<party_key>/live')
@unknown_party_limit
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_LIVE'], key_func=party_rate_limit_key)
def party_live(party_key):
    party = load_party(party_key)
    if party is None:
        return jsonify(error='not found'), 404
    response = jsonify(v=live_version(party))
    response.headers['Cache-Control'] = 'no-store'
    return response


# ---------------------------------------------------------------------------
# beamer screen
# ---------------------------------------------------------------------------

@app.route('/party/<party_key>/screen')
@unknown_party_limit
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_VIEW'], key_func=party_rate_limit_key)
def party_screen(party_key):
    party = load_party(party_key)
    if party is None:
        abort(404)
    if party.party_key != party_key:
        return redirect(url_for('party_screen', party_key=party.party_key))
    g.theme = party.theme
    return render_template('screen.html', title=party.display_name, party=party,
                           state=screen_state(party))


@app.route('/party/<party_key>/state.json')
@unknown_party_limit
@limiter.limit(lambda: app.config['RATELIMIT_PARTY_LIVE'], key_func=party_rate_limit_key)
def party_state(party_key):
    party = load_party(party_key)
    if party is None:
        return jsonify(error='not found'), 404
    response = jsonify(screen_state(party))
    response.headers['Cache-Control'] = 'no-store'
    return response


def screen_state(party):
    state = get_party_state(party)
    return {
        'name': party.display_name,
        'active': party.active,
        'connected': state['connected'],
        'current': with_cover(state['current']),
        'queue': [with_cover(track) for track in upcoming_tracks(party, state, 5)],
        'wishes': [with_cover(wish) for wish in wishes_with_votes(party)[:5]] if party.config.allow_voting else [],
    }
