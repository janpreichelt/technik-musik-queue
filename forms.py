from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField, IntegerField
from wtforms.validators import DataRequired, Length, NumberRange, EqualTo, Optional


class LoginForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired(), Length(max=32)], render_kw={'autofocus': True})
    password = PasswordField('Password', validators=[DataRequired(), Length(max=256)])
    remember_me = BooleanField('Remember Me')


class PartyForm(FlaskForm):
    name = StringField('Name', validators=[Optional(), Length(max=64)])
    active = BooleanField('Wünsche erlaubt')
    enqueue_cooldown = IntegerField('Wartezeit pro Gast (Sekunden)', default=60,
                                    validators=[NumberRange(min=0, max=3600)])
    block_explicit = BooleanField('Keine Explicit-Songs')
    require_approval = BooleanField('Wünsche erst freigeben')
    allow_voting = BooleanField('Gäste dürfen abstimmen')


class NewPartyForm(FlaskForm):
    name = StringField('Name', validators=[Optional(), Length(max=64)])


class PasswordForm(FlaskForm):
    current_password = PasswordField('Aktuelles Passwort', validators=[DataRequired(), Length(max=256)])
    new_password = PasswordField('Neues Passwort', validators=[DataRequired(), Length(min=10, max=256)])
    confirm_password = PasswordField('Neues Passwort wiederholen',
                                     validators=[DataRequired(), EqualTo('new_password',
                                                                         message='Passwörter stimmen nicht überein')])
