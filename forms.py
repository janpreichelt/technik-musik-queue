from flask_wtf import FlaskForm
from wtforms import StringField, PasswordField, BooleanField
from wtforms.validators import DataRequired, Length


class LoginForm(FlaskForm):
    username = StringField('Username', validators=[DataRequired(), Length(max=32)], render_kw={'autofocus': True})
    password = PasswordField('Password', validators=[DataRequired(), Length(max=256)])
    remember_me = BooleanField('Remember Me')
