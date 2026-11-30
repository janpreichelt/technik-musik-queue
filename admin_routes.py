"""User management for admins: every Technik-AG member gets their own login."""
import secrets
from functools import wraps

from flask import render_template, url_for, redirect, flash, abort
from flask_login import current_user, login_required

from app import app, db
from forms import NewUserForm
from models import User
from spotify_service import invalidate_all_party_states


def admin_required(view):
    @wraps(view)
    @login_required
    def wrapper(*args, **kwargs):
        if not current_user.is_admin:
            abort(404)  # don't reveal that the page exists
        return view(*args, **kwargs)
    return wrapper


def new_password():
    return secrets.token_urlsafe(12)


def render_users(form=None, created=None):
    """created: (username, password) to show exactly once, rendered directly instead of flashed,
    so the password never ends up in the session cookie."""
    return render_template('admin.html', title='Benutzer',
                           users=User.query.order_by(User.username).all(),
                           form=form or NewUserForm(formdata=None, prefix='user'),
                           created=created)


@app.route('/admin/users')
@admin_required
def admin_users():
    return render_users()


@app.route('/admin/users/new', methods=['POST'])
@admin_required
def admin_user_new():
    form = NewUserForm(prefix='user')
    if not form.validate_on_submit():
        return render_users(form), 400

    username = form.username.data.strip()
    if User.query.filter_by(username=username).first() is not None:
        form.username.errors.append('Den Benutzernamen gibt es schon.')
        return render_users(form), 400

    password = new_password()
    user = User(username=username, is_admin=form.is_admin.data)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return render_users(created=(username, password))


@app.route('/admin/users/<int:user_id>/reset', methods=['POST'])
@admin_required
def admin_user_reset(user_id):
    user = db.session.get(User, user_id) or abort(404)
    password = new_password()
    user.set_password(password)
    db.session.commit()
    return render_users(created=(user.username, password))


@app.route('/admin/users/<int:user_id>/admin', methods=['POST'])
@admin_required
def admin_user_toggle_admin(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if user.id == current_user.id:
        flash('Du kannst dir die Admin-Rechte nicht selbst entziehen.', 'error')
    else:
        user.is_admin = not user.is_admin
        db.session.commit()
    return redirect(url_for('admin_users'))


@app.route('/admin/users/<int:user_id>/delete', methods=['POST'])
@admin_required
def admin_user_delete(user_id):
    user = db.session.get(User, user_id) or abort(404)
    if user.id == current_user.id:
        flash('Du kannst dich nicht selbst löschen.', 'error')
        return redirect(url_for('admin_users'))

    name = user.username
    db.session.delete(user)  # parties and Spotify connections go with it
    db.session.commit()
    invalidate_all_party_states()
    flash('„{}“ wurde gelöscht, inklusive Partys und Spotify-Verbindungen.'.format(name), 'success')
    return redirect(url_for('admin_users'))
