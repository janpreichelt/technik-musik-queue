"""Routes for logged-in hosts: dashboard, Spotify connection, party management."""
import secrets

from flask import render_template, url_for, request, redirect, flash, session, abort
from flask_login import current_user, login_required
from spotipy.oauth2 import SpotifyOauthError

from app import app, db
from forms import PartyForm, NewPartyForm, PasswordForm
from models import Party, SongRequest, create_party
from spotify_service import (SPOTIFY_ERRORS, get_auth_manager, get_party_state, get_spotify, format_track,
                             is_connected, queue_track, invalidate_party_state)

OAUTH_STATE_SESSION_KEY = 'spotify_oauth_state'


def own_party_or_404(party_key):
    party = Party.query.filter_by(party_key=party_key, owner_id=current_user.id).first()
    if party is None:
        abort(404)
    return party


def manage_url(party):
    return url_for('party_manage', party_key=party.party_key)


# ---------------------------------------------------------------------------
# dashboard + spotify connection
# ---------------------------------------------------------------------------

@app.route('/user')
@login_required
def user_view():
    connected = is_connected(current_user)
    auth_uri = None
    current_track = None

    if connected:
        spotify = get_spotify(current_user)
        if spotify is None:
            connected = False  # e.g. the app access was revoked in the Spotify account
        else:
            try:
                current = spotify.currently_playing()
                current_track = format_track(current.get('item')) if current else None
            except SPOTIFY_ERRORS:
                app.logger.exception('Spotify request failed for user %s', current_user.id)

    if not connected:
        # OAuth state protects against login CSRF: without it, anyone could make a logged-in
        # host open /authorize?code=... and link the attacker's Spotify account.
        state = secrets.token_urlsafe(32)
        session[OAUTH_STATE_SESSION_KEY] = state
        auth_uri = get_auth_manager(current_user, state=state).get_authorize_url()

    return render_template('user.html', title='Veranstalter',
                           connected=connected, auth_uri=auth_uri, current_track=current_track,
                           parties=current_user.parties,
                           new_party_form=NewPartyForm(prefix='new'),
                           password_form=PasswordForm(prefix='pw'))


@app.route('/authorize')
@login_required
def authorize():
    expected_state = session.pop(OAUTH_STATE_SESSION_KEY, None)
    state = request.args.get('state', '')

    if not expected_state or not secrets.compare_digest(expected_state, state):
        flash('Spotify Verbindung fehlgeschlagen, bitte versuche es erneut.', 'error')
        return redirect(url_for('user_view'))

    code = request.args.get('code')
    if not code:
        flash('Spotify Verbindung wurde abgebrochen.', 'error')
        return redirect(url_for('user_view'))

    try:
        get_auth_manager(current_user).get_access_token(code, as_dict=False, check_cache=False)
        flash('Spotify ist verbunden.', 'success')
    except SpotifyOauthError:
        app.logger.exception('Spotify token exchange failed for user %s', current_user.id)
        flash('Spotify Verbindung fehlgeschlagen, bitte versuche es erneut.', 'error')

    for party in current_user.parties:
        invalidate_party_state(party)
    return redirect(url_for('user_view'))


@app.route('/user/disconnect', methods=['POST'])
@login_required
def spotify_disconnect():
    if current_user.oauth_token is not None:
        db.session.delete(current_user.oauth_token)
        db.session.commit()
    for party in current_user.parties:
        invalidate_party_state(party)
    flash('Spotify wurde getrennt. Den Zugriff ganz entziehen kannst du in deinem Spotify Konto unter Apps.',
          'success')
    return redirect(url_for('user_view'))


@app.route('/user/password', methods=['POST'])
@login_required
def change_password():
    form = PasswordForm(prefix='pw')
    if not form.validate_on_submit():
        for errors in form.errors.values():
            for error in errors:
                flash(error, 'error')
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
    form = PartyForm(obj=party.config, prefix='party')
    form.name.data = party.name
    form.active.data = party.active
    state = get_party_state(party)

    recent = (party.requests.filter(SongRequest.status != SongRequest.PENDING)
              .order_by(SongRequest.handled_at.desc()).limit(10).all())
    return render_template('manage.html', title=party.display_name, party=party, form=form,
                           state=state, wishes=party.pending_requests(), recent=recent)


@app.route('/manage/<party_key>/settings', methods=['POST'])
@login_required
def party_settings(party_key):
    party = own_party_or_404(party_key)
    form = PartyForm(prefix='party')
    if not form.validate_on_submit():
        for errors in form.errors.values():
            for error in errors:
                flash(error, 'error')
        return redirect(manage_url(party))

    party.name = (form.name.data or '').strip() or None
    party.active = form.active.data
    config = party.config
    config.enqueue_cooldown = form.enqueue_cooldown.data
    config.block_explicit = form.block_explicit.data
    config.require_approval = form.require_approval.data
    config.allow_voting = form.allow_voting.data

    if not party.uses_wishlist:
        # Wishlist switched off: open wishes would hang around forever otherwise
        for wish in party.requests.filter_by(status=SongRequest.PENDING):
            wish.mark(SongRequest.REJECTED)

    db.session.commit()
    flash('Einstellungen gespeichert.', 'success')
    return redirect(manage_url(party))


@app.route('/manage/<party_key>/wish/<int:request_id>/<action>', methods=['POST'])
@login_required
def party_wish_action(party_key, request_id, action):
    party = own_party_or_404(party_key)
    wish = party.requests.filter_by(id=request_id, status=SongRequest.PENDING).first()
    if wish is None or action not in ('approve', 'reject'):
        abort(404)

    if action == 'reject':
        wish.mark(SongRequest.REJECTED)
        db.session.commit()
        return redirect(manage_url(party) + '#wishes')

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
    name = party.display_name
    invalidate_party_state(party)
    db.session.delete(party)
    db.session.commit()
    flash('„{}“ wurde gelöscht.'.format(name), 'success')
    return redirect(url_for('user_view'))
