import json
import logging
import secrets

from flask import Flask, request
from flask_limiter import Limiter
from flask_limiter.util import get_remote_address
from flask_login import LoginManager
from flask_sqlalchemy import SQLAlchemy
from flask_wtf.csrf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from config import Config

app = Flask(__name__)
app.config.from_object(Config)

if not app.config.get('SECRET_KEY'):
    app.logger.warning('SECRET_KEY is not set. Using a random key, all sessions will be lost on restart. '
                       'Set SECRET_KEY in your .env file.')
    app.config['SECRET_KEY'] = secrets.token_hex(32)

if app.config['TRUSTED_PROXIES'] > 0:
    hops = app.config['TRUSTED_PROXIES']
    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops, x_host=hops)

db = SQLAlchemy(app)
csrf = CSRFProtect(app)
# the limiter would log the rate limit key (contains the IP address) on every breach at INFO level
logging.getLogger('flask-limiter').setLevel(logging.WARNING)
limiter = Limiter(get_remote_address, app=app, storage_uri=app.config['RATELIMIT_STORAGE_URI'])
login = LoginManager(app)
login.login_view = 'login'
login.login_message = 'Bitte melde dich an, um diese Seite zu sehen.'

CONTENT_SECURITY_POLICY = '; '.join([
    "default-src 'self'",
    "img-src 'self' data:",  # covers come through /cover, see covers.py
    "style-src 'self'",
    "script-src 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
    "base-uri 'none'",
    "object-src 'none'",
])


# Prerender same-site links when the pointer rests on them (moderate eagerness, Chromium only).
# Delivered as a file via the Speculation-Rules header, inline rules would need a CSP exception.
# Left out: links that change something when opened (Spotify login start, OAuth callback),
# POST-only endpoints, files, and links that open a new tab.
SPECULATION_RULES = {
    'prerender': [{
        'where': {'and': [
            {'href_matches': '/*'},
            {'not': {'href_matches': ['/spotify/*', '/authorize', '/authorize?*', '/logout', '/undo',
                                      '/cover/*', '/static/*', '/favicon.ico']}},
            {'not': {'selector_matches': '[target=_blank], [rel~=nofollow], [download]'}},
        ]},
        'eagerness': 'moderate',
    }],
}


@app.route('/speculationrules.json')
def speculation_rules():
    response = app.response_class(json.dumps(SPECULATION_RULES), mimetype='application/speculationrules+json')
    response.headers['Cache-Control'] = 'public, max-age=3600'
    return response


@app.after_request
def set_security_headers(response):
    response.headers.setdefault('Content-Security-Policy', CONTENT_SECURITY_POLICY)
    response.headers.setdefault('X-Content-Type-Options', 'nosniff')
    response.headers.setdefault('X-Frame-Options', 'DENY')
    # Party keys are part of URLs, so do not leak them to other origins (e.g. Spotify image CDN)
    response.headers.setdefault('Referrer-Policy', 'same-origin')
    response.headers.setdefault('Permissions-Policy', 'camera=(), microphone=(), geolocation=()')
    if request.path.startswith(('/admin', '/user', '/manage')):
        # pages with passwords, tokens or private settings: never store in browser/proxy caches
        response.headers.setdefault('Cache-Control', 'no-store')
    if response.mimetype == 'text/html':
        response.headers.setdefault('Speculation-Rules', '"/speculationrules.json"')
    if request.is_secure:
        response.headers.setdefault('Strict-Transport-Security', 'max-age=31536000')
    return response


import routes  # noqa: E402,F401  (registers the guest routes)
import host_routes  # noqa: E402,F401  (registers the host routes)
import admin_routes  # noqa: E402,F401  (registers the admin routes)
import covers  # noqa: E402,F401  (cover image proxy)
import auto_dj  # noqa: E402
import maintenance  # noqa: E402
from models import init_database  # noqa: E402

init_database()
auto_dj.start()
maintenance.start()

# Run locally with:  flask --app app run
# (`python app.py` does not work, because routes.py imports this module as `app`, not `__main__`.)
