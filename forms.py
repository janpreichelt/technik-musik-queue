from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField, IntegerField, SelectField
from models import THEMES, DEFAULT_THEME
from wtforms.validators import DataRequired, Length, NumberRange, EqualTo, Optional, Regexp


class LoginForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired(), Length(max=32)], render_kw={'autofocus': True})
    password = PasswordField('Password', validators=[DataRequired(), Length(max=256)])
    remember_me = BooleanField('Remember Me')


class PartyForm(FlaskForm):
    name = StringField('Name', validators=[Optional(), Length(max=64)])
    active = BooleanField('Wünsche erlaubt')
    enqueue_cooldown = IntegerField('Wartezeit pro Gast (Sekunden)', default=60,
                                    validators=[Optional(), NumberRange(min=0, max=3600,
                                                                        message='Wartezeit: 0 bis 3600 Sekunden')])
    block_explicit = BooleanField('Keine Explicit-Songs')
    require_approval = BooleanField('Wünsche erst freigeben')
    allow_voting = BooleanField('Gäste dürfen abstimmen')
    # choices are set per request: 0 = owner's default connection
    spotify_connection = SelectField('Spotify-Konto', coerce=int, default=0)
    theme = SelectField('Design', choices=list(THEMES.items()), default=DEFAULT_THEME)


class NewPartyForm(FlaskForm):
    name = StringField('Name', validators=[Optional(), Length(max=64)])


class PasswordForm(FlaskForm):
    current_password = PasswordField('Aktuelles Passwort', validators=[DataRequired(), Length(max=256)])
    new_password = PasswordField('Neues Passwort', validators=[DataRequired(), Length(min=10, max=256)])
    confirm_password = PasswordField('Neues Passwort wiederholen',
                                     validators=[DataRequired(), EqualTo('new_password',
                                                                         message='Passwörter stimmen nicht überein')])


SPOTIFY_ID_VALIDATOR = Regexp(r'^[0-9a-fA-F]{32}$', message='Client ID und Secret sind 32 Zeichen lang (0-9, a-f).')


class SpotifyConnectionForm(FlaskForm):
    name = StringField('Name', validators=[DataRequired(), Length(max=64)])
    client_id = StringField('Client ID', validators=[Optional(), SPOTIFY_ID_VALIDATOR])
    client_secret = PasswordField('Client Secret', validators=[Optional(), SPOTIFY_ID_VALIDATOR])


class NewUserForm(FlaskForm):
    username = StringField('Benutzername', validators=[DataRequired(), Length(max=32),
                                                        Regexp(r'^[A-Za-z0-9._-]+$',
                                                               message='Nur Buchstaben, Zahlen, . _ -')])
    is_admin = BooleanField('Admin (darf Benutzer verwalten)')


class ThemeForm(FlaskForm):
    theme = SelectField('Design', choices=list(THEMES.items()), default=DEFAULT_THEME)
