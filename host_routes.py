"""Routes for logged-in hosts: dashboard, Spotify connection, party management."""
import secrets
import time
from datetime import datetime

from flask import render_template, url_for, request, redirect, flash, session, abort, g
from flask_login import current_user, login_required
from spotipy.oauth2 import SpotifyOauthError

from app import app, db
from idempotency import idempotent
from routes import live_version
from forms import PartyForm, NewPartyForm, PasswordForm, SpotifyConnectionForm, ThemeForm
from models import Party, SongRequest, SpotifyConnection, create_party, utcnow
from spotify_service import (SPOTIFY_DASHBOARD_URL, SPOTIFY_ERRORS, check_app_credentials, format_track,
                             get_auth_manager, get_party_state, get_spotify, invalidate_all_party_states,
                             invalidate_party_state, queue_track, server_app_available, upcoming_tracks)

OAUTH_STATE_SESSION_KEY = 'spotify_oauth_state'


def own_party_or_404(party_key):
    party = Party.query.filter_by(party_key=party_key, owner_id=current_user.id, deleted_at=None).first()
    if party is None:
        abort(404)
    return party


# ---------------------------------------------------------------------------
# undo: reversible actions happen right away and show an "Rückgängig" toast (no confirm dialog).
# What to undo is kept in the session, not in the form, so a request can only undo the
# user's own last action.
# ---------------------------------------------------------------------------
UNDO_SESSION_KEY = 'undo'
UNDO_SECONDS = 300  # deleted parties are purged after PARTY_PURGE_MINUTES, which is longer


def remember_undo(message, **data):
    session[UNDO_SESSION_KEY] = dict(data, message=message, user_id=current_user.id,
                                     expires=time.time() + UNDO_SECONDS)
    session['undo_show'] = True


@app.context_processor
def undo_helpers():
    def undo_toast():
        # shown once, on the next full page (live refresh requests don't call this)
        if session.pop('undo_show', None):
            undo = session.get(UNDO_SESSION_KEY)
            if undo and current_user.is_authenticated and undo.get('user_id') == current_user.id:
                return undo
        return None
    return {'undo_toast': undo_toast}


@app.route('/undo', methods=['POST'])
@login_required
def undo():
    data = session.pop(UNDO_SESSION_KEY, None)
    if not data or data.get('user_id') != current_user.id or data.get('expires', 0) < time.time():
        flash('Das lässt sich nicht mehr rückgängig machen.', 'error')
        return redirect(url_for('user_view'))

    party = Party.query.filter_by(id=data.get('party_id'), owner_id=current_user.id).first()
    if party is None:
        flash('Das lässt sich nicht mehr rückgängig machen.', 'error')
        return redirect(url_for('user_view'))

    if data['kind'] == 'party':
        party.deleted_at = None
        db.session.commit()
        flash('„{}“ ist wieder da.'.format(party.display_name), 'success')
        return redirect(url_for('user_view'))

    wish = party.requests.filter_by(id=data.get('request_id')).first()
    if party.deleted_at is None and wish is not None and wish.status == data.get('done_status'):
        wish.status = data['status']
        wish.handled_at = datetime.fromisoformat(data['handled_at']) if data.get('handled_at') else None
        db.session.commit()
        invalidate_party_state(party)
    return redirect(manage_url(party) + data.get('anchor', ''))


def manage_url(party):
    return url_for('party_manage', party_key=party.party_key)


def party_form(party, formdata=None):
    form = PartyForm(formdata=formdata, obj=None if formdata else party.config, prefix='party')
    default = current_user.default_connection
    default_label = 'Standard ({})'.format(default.name) if default else 'Standard (noch keins verbunden)'
    form.spotify_connection.choices = [(0, default_label)] + [
        (connection.id, connection.name + (' · ' + connection.spotify_user if connection.spotify_user else ''))
        for connection in current_user.spotify_connections]
    return form


# ---------------------------------------------------------------------------
# dashboard
# ---------------------------------------------------------------------------

@app.route('/user')
@login_required
def user_view():
    connection = current_user.default_connection
    current_track = None
    spotify = get_spotify(connection)
    if spotify is not None:
        try:
            current = spotify.currently_playing()
            current_track = format_track(current.get('item')) if current else None
        except SPOTIFY_ERRORS:
            app.logger.exception('Spotify request failed for connection %s', connection.id)

    return render_template('user.html', title='Veranstalter',
                           connections=current_user.spotify_connections,
                           default_connection=connection,
                           current_track=current_track,
                           parties=[party for party in current_user.parties if party.deleted_at is None],
                           new_party_form=NewPartyForm(prefix='new'),
                           connection_form=SpotifyConnectionForm(prefix='sp'),
                           password_form=PasswordForm(prefix='pw'),
                           theme_form=ThemeForm(prefix='th', theme=current_user.theme),
                           redirect_uri=app.config['SPOTIPY_REDIRECT_URI'],
                           dashboard_url=SPOTIFY_DASHBOARD_URL,
                           server_app=server_app_available())


# ---------------------------------------------------------------------------
# spotify connections
# ---------------------------------------------------------------------------

def own_connection_or_404(connection_id):
    connection = SpotifyConnection.query.filter_by(id=connection_id, user_id=current_user.id).first()
    if connection is None:
        abort(404)
    return connection


@app.route('/spotify/new', methods=['POST'])
@login_required
@idempotent
def spotify_new():
    form = SpotifyConnectionForm(prefix='sp')
    if not form.validate_on_submit():
        flash_form_errors(form)
        return redirect(url_for('user_view') + '#spotify')

    client_id = (form.client_id.data or '').strip().lower()
    client_secret = (form.client_secret.data or '').strip().lower()

    if bool(client_id) != bool(client_secret):
        flash('Bitte Client ID und Client Secret angeben.', 'error')
        return redirect(url_for('user_view') + '#spotify')
    if not client_id and not server_app_available():
        flash('Bitte Client ID und Client Secret deiner Spotify-App angeben.', 'error')
        return redirect(url_for('user_view') + '#spotify')

    if client_id:
        valid = check_app_credentials(client_id, client_secret)
        if valid is False:
            flash('Spotify kennt diese Client ID oder dieses Secret nicht. Bitte nochmal kopieren.', 'error')
            return redirect(url_for('user_view') + '#spotify')
        if valid is None:
            flash('Spotify war nicht erreichbar, die Zugangsdaten konnten nicht geprüft werden.', 'info')

    first_connection = current_user.default_connection is None  # check before the new one is attached
    connection = SpotifyConnection(current_user, form.name.data.strip(), client_id, client_secret)
    connection.is_default = first_connection
    db.session.add(connection)
    db.session.commit()
    # straight on to the Spotify login
    return redirect(url_for('spotify_connect', connection_id=connection.id))


@app.route('/spotify/<int:connection_id>/connect')
@login_required
def spotify_connect(connection_id):
    connection = own_connection_or_404(connection_id)
    # OAuth state protects against login CSRF: without it, anyone could make a logged-in
    # host open /authorize?code=... and link the attacker's Spotify account.
    state = secrets.token_urlsafe(32)
    session[OAUTH_STATE_SESSION_KEY] = {'state': state, 'connection_id': connection.id}
    try:
        return redirect(get_auth_manager(connection, state=state).get_authorize_url())
    except SpotifyOauthError:
        flash('Für diese Verbindung ist keine Spotify-App hinterlegt.', 'error')
        return redirect(url_for('user_view') + '#spotify')


@app.route('/authorize')
@login_required
def authorize():
    pending = session.pop(OAUTH_STATE_SESSION_KEY, None) or {}
    expected_state = pending.get('state') if isinstance(pending, dict) else None
    state = request.args.get('state', '')

    if not expected_state or not secrets.compare_digest(expected_state, state):
        flash('Spotify Verbindung fehlgeschlagen, bitte versuche es erneut.', 'error')
        return redirect(url_for('user_view') + '#spotify')

    connection = own_connection_or_404(pending.get('connection_id'))
    code = request.args.get('code')
    if not code:
        # e.g. "access_denied", or the Spotify account is not allowed in the app (development mode)
        flash('Spotify Verbindung wurde abgebrochen ({}).'.format(request.args.get('error', 'unbekannt')), 'error')
        return redirect(url_for('user_view') + '#spotify')

    try:
        get_auth_manager(connection).get_access_token(code, as_dict=False, check_cache=False)
    except SpotifyOauthError:
        app.logger.exception('Spotify token exchange failed for connection %s', connection.id)
        flash('Spotify Verbindung fehlgeschlagen. Stimmt die Redirect URI in deiner Spotify-App?', 'error')
        return redirect(url_for('user_view') + '#spotify')

    spotify = get_spotify(connection)
    try:
        me = spotify.me() if spotify else None
        connection.spotify_user = ((me or {}).get('display_name') or (me or {}).get('id') or '')[:255] or None
        db.session.commit()
    except SPOTIFY_ERRORS:
        app.logger.exception('Reading the Spotify profile failed for connection %s', connection.id)

    invalidate_all_party_states()
    flash('„{}“ ist mit Spotify verbunden.'.format(connection.name), 'success')
    return redirect(url_for('user_view') + '#spotify')


@app.route('/spotify/<int:connection_id>/default', methods=['POST'])
@login_required
def spotify_default(connection_id):
    connection = own_connection_or_404(connection_id)
    for other in current_user.spotify_connections:
        other.is_default = other.id == connection.id
    db.session.commit()
    invalidate_all_party_states()
    flash('„{}“ ist jetzt dein Standard.'.format(connection.name), 'success')
    return redirect(url_for('user_view') + '#spotify')


@app.route('/spotify/<int:connection_id>/delete', methods=['POST'])
@login_required
def spotify_delete(connection_id):
    connection = own_connection_or_404(connection_id)
    name = connection.name
    Party.query.filter_by(spotify_connection_id=connection.id).update({'spotify_connection_id': None})
    was_default = connection.is_default
    db.session.delete(connection)
    db.session.flush()
    if was_default:
        remaining = SpotifyConnection.query.filter_by(user_id=current_user.id).order_by(
            SpotifyConnection.created_at).first()
        if remaining is not None:
            remaining.is_default = True
    db.session.commit()
    invalidate_all_party_states()
    flash('„{}“ wurde entfernt. Den Zugriff ganz entziehen kannst du in deinem Spotify Konto unter Apps.'
          .format(name), 'success')
    return redirect(url_for('user_view') + '#spotify')


def flash_form_errors(form):
    for errors in form.errors.values():
        for error in errors:
            flash(error, 'error')


@app.route('/user/theme', methods=['POST'])
@login_required
def change_theme():
    form = ThemeForm(prefix='th')
    if form.validate_on_submit():
        current_user.theme = form.theme.data
        db.session.commit()
        flash('Design gespeichert.', 'success')
    else:
        flash_form_errors(form)
    return redirect(url_for('user_view'))


@app.route('/user/password', methods=['POST'])
@login_required
def change_password():
    form = PasswordForm(prefix='pw')
    if not form.validate_on_submit():
        flash_form_errors(form)
        return redirect(url_for('user_view'))

    if not current_user.check_password(form.current_password.data):
        flash('Aktuelles Passwort ist falsch.', 'error')
        return redirect(url_for('user_view'))

    current_user.set_password(form.new_password.data)
    db.session.commit()
    flash('Passwort wurde geändert.', 'success')
    return redirect(url_for('user_view'))


# ---------------------------------------------------------------------------
# party management
# ---------------------------------------------------------------------------

@app.route('/party/new', methods=['POST'])
@login_required
@idempotent
def party_new():
    form = NewPartyForm(prefix='new')
    if not form.validate_on_submit():
        flash('Name ist zu lang.', 'error')
        return redirect(url_for('user_view'))

    party = create_party(current_user, name=(form.name.data or '').strip() or None)
    db.session.commit()
    flash('Party wurde angelegt.', 'success')
    return redirect(manage_url(party))


@app.route('/manage/<party_key>')
@login_required
def party_manage(party_key):
    party = own_party_or_404(party_key)
    g.theme = party.theme
    form = party_form(party)
    form.name.data = party.name
    form.theme.data = party.theme
    form.active.data = party.active
    form.spotify_connection.data = party.spotify_connection_id or 0
    state = get_party_state(party)

    recent = (party.requests.filter(SongRequest.status.in_([SongRequest.REJECTED, SongRequest.PLAYED]))
              .order_by(SongRequest.handled_at.desc()).limit(10).all())
    return render_template('manage.html', title=party.display_name, party=party, form=form,
                           state=state, upcoming=upcoming_tracks(party, state, 10),
                           wishes=party.pending_requests(), recent=recent,
                           live_version=live_version(party, state),
                           live_page=url_for('party_manage', party_key=party.party_key, partial=1))


@app.route('/manage/<party_key>/settings', methods=['POST'])
@login_required
def party_settings(party_key):
    party = own_party_or_404(party_key)
    form = party_form(party, formdata=request.form)
    if not form.validate_on_submit():
        flash_form_errors(form)
        return redirect(manage_url(party))

    party.name = (form.name.data or '').strip() or None
    party.active = form.active.data
    party.theme = form.theme.data
    config = party.config
    config.enqueue_cooldown = form.enqueue_cooldown.data or 0  # empty field = no wait
    config.block_explicit = form.block_explicit.data
    config.require_approval = form.require_approval.data
    config.allow_voting = form.allow_voting.data
    # choices only contain the user's own connections, so this can't point to someone else's account
    party.spotify_connection_id = form.spotify_connection.data or None
    invalidate_party_state(party)

    if not party.uses_wishlist:
        # Wishlist switched off: open wishes would hang around forever otherwise
        for wish in party.requests.filter_by(status=SongRequest.PENDING):
            wish.mark(SongRequest.REJECTED)

    db.session.commit()
    flash('Einstellungen gespeichert.', 'success')
    return redirect(manage_url(party))


@app.route('/manage/<party_key>/toggle', methods=['POST'])
@login_required
def party_toggle_active(party_key):
    party = own_party_or_404(party_key)
    party.active = not party.active
    db.session.commit()
    flash('Wünsche sind jetzt offen.' if party.active else 'Wünsche sind pausiert.', 'success')
    return redirect(manage_url(party))


@app.route('/manage/<party_key>/wish/<int:request_id>/<action>', methods=['POST'])
@login_required
def party_wish_action(party_key, request_id, action):
    party = own_party_or_404(party_key)
    wish = party.requests.filter_by(id=request_id).first()
    allowed = {SongRequest.PENDING: ('approve', 'reject'), SongRequest.QUEUED: ('remove',)}
    if wish is None or action not in allowed.get(wish.status, ()):
        abort(404)

    if action in ('remove', 'reject'):
        # remove: e.g. skipped or removed in Spotify, only takes it off our "Als Nächstes" list
        done_status = SongRequest.PLAYED if action == 'remove' else SongRequest.REJECTED
        anchor = '#upcoming' if action == 'remove' else '#wishes'
        remember_undo('„{}“ {}.'.format(wish.name, 'entfernt' if action == 'remove' else 'abgelehnt'),
                      kind='wish', party_id=party.id, request_id=wish.id, status=wish.status,
                      handled_at=wish.handled_at.isoformat() if wish.handled_at else None,
                      done_status=done_status, anchor=anchor)
        wish.mark(done_status)
        db.session.commit()
        invalidate_party_state(party)
        return redirect(manage_url(party) + anchor)

    if not queue_track(party, wish.track_id):
        flash('Song konnte nicht zur Warteschlange hinzugefügt werden. Läuft Spotify auf einem Gerät?', 'error')
        return redirect(manage_url(party) + '#wishes')

    wish.mark(SongRequest.QUEUED)
    db.session.commit()
    flash('„{}“ ist in der Warteschlange.'.format(wish.name), 'success')
    return redirect(manage_url(party) + '#wishes')


@app.route('/manage/<party_key>/key', methods=['POST'])
@login_required
def party_regenerate_key(party_key):
    party = own_party_or_404(party_key)
    invalidate_party_state(party)
    party.regenerate_key()
    db.session.commit()
    flash('Neuer Party-Schlüssel: {}. Der alte funktioniert nicht mehr.'.format(party.party_key), 'success')
    return redirect(manage_url(party))


@app.route('/manage/<party_key>/delete', methods=['POST'])
@login_required
def party_delete(party_key):
    party = own_party_or_404(party_key)
    invalidate_party_state(party)
    party.deleted_at = utcnow()  # hidden now, purged by the maintenance thread later
    db.session.commit()
    remember_undo('„{}“ gelöscht.'.format(party.display_name), kind='party', party_id=party.id)
    return redirect(url_for('user_view'))
