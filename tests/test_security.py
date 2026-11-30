"""Run with:  python tests/test_security.py   (Spotify is mocked, uses a temporary SQLite database)"""
import os, re, sys, tempfile, time
from unittest import mock
DB_PATH = os.path.join(tempfile.mkdtemp(), 'test.db')
os.environ.update(AUTO_DJ_ENABLED='false', DATA_RETENTION_DAYS='0', MAINTENANCE_ENABLED='false', DATABASE_URL='sqlite:///' + DB_PATH + '', SECRET_KEY='x'*64, RATELIMIT_LOGIN='5 per minute')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import logging
logs=[]
class H(logging.Handler):
    def emit(self, r): logs.append(r.getMessage())
logging.getLogger('app').addHandler(H())
from app import app, db
import routes, spotify_service
os.environ['AUTO_DJ_ENABLED']='false'
from models import User, Party
app.config['TESTING']=False
pw = re.search(r'generated password: (\S+)', ' '.join(logs)).group(1)
c = app.test_client()
def csrf(html): return re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
fails = []
def ok(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond:
        fails.append(msg)
    return cond

r = c.get('/'); h=r.headers
ok('script-src' in h['Content-Security-Policy'] and h['X-Frame-Options']=='DENY' and h['Referrer-Policy']=='same-origin', 'security headers')
ok(c.get('/init').status_code==404, '/init removed')
with app.app_context(): key = Party.query.first().party_key; ok(re.match(r'^[A-Z0-9]{6}$', key), 'party key format')

# login CSRF
r = c.post('/login', data={'username':'admin','password':pw})
ok(r.status_code in (302,400) and '/user' not in r.headers.get('Location',''), 'login without CSRF token rejected')
# open redirect
for bad in ['https://evil.com', '//evil.com', '/\\evil.com', '\\\\evil.com']:
    cc = app.test_client(); t = csrf(cc.get('/login').text)
    r = cc.post('/login?next='+bad, data={'username':'admin','password':pw,'csrf_token':t})
    ok(r.headers['Location'] == '/user', f'open redirect blocked: {bad!r} -> {r.headers["Location"]}')
cc = app.test_client(); t = csrf(cc.get('/login').text)
r = cc.post('/login?next=/user', data={'username':'admin','password':pw,'csrf_token':t})
ok(r.headers['Location']=='/user', 'safe next works')
# logout needs csrf
r = cc.post('/logout'); ok(cc.get('/user').status_code==200, 'logout without CSRF rejected')
# authorize without/with wrong state (connection based flow)
with mock.patch('host_routes.check_app_credentials', return_value=True):
    t = csrf(cc.get('/user').text)
    r = cc.post('/spotify/new', data={'sp-name': 'Test', 'sp-client_id': 'a'*32, 'sp-client_secret': 'b'*32, 'sp-csrf_token': t})
    ok(r.headers['Location'].startswith('/spotify/') and r.headers['Location'].endswith('/connect'), 'new connection redirects to connect')
with mock.patch('spotify_service.SpotifyOAuth.get_access_token') as gat, mock.patch('host_routes.get_spotify', return_value=None):
    cc.get('/authorize?code=attacker'); cc.get('/authorize?code=attacker&state=guess')
    ok(not gat.called, 'OAuth callback without valid state ignored')
    r = cc.get(r.headers['Location'])
    st = re.search(r'state=([^&]+)', r.headers['Location']).group(1)
    ok('client_id=' + 'a'*32 in r.headers['Location'], 'connect uses the connection app credentials')
    cc.get(f'/authorize?code=good&state={st}')
    ok(gat.called, 'OAuth callback with valid state accepted')
    gat.reset_mock()
    cc.get(f'/authorize?code=good&state={st}')
    ok(not gat.called, 'OAuth state can only be used once')

# party with mocked spotify
fake = mock.MagicMock()
fake.currently_playing.return_value = {'item': None}
fake.search.return_value = {'tracks': {'items': [{'type':'track','id':'4PTG3Z6ehGkBFwjybzWkR8','name':'<script>x</script>','artists':[],'album':{'images':[]}}]}}
fake.queue.return_value = {'currently_playing': None, 'queue': []}
fake.track.return_value = {'type':'track','id':'4PTG3Z6ehGkBFwjybzWkR8','name':'x','artists':[],'album':{'images':[]}}
with mock.patch('spotify_service.get_party_spotify', return_value=fake), mock.patch('routes.get_party_spotify', return_value=fake):
    g = app.test_client()
    r = g.get(f'/party/{key.lower()}'); ok(r.status_code==302 and r.headers['Location'].endswith(key), 'lowercase key normalized')
    r = g.get(f'/party/{key}'); ok(r.status_code==200 and 'Gerade läuft kein Song' in r.text, 'item=None does not crash')
    r = g.get(f'/party/{key}?search=test'); ok('&lt;script&gt;' in r.text and '<script>x' not in r.text, 'track names escaped')
    t = csrf(r.text)
    r = g.post(f'/party/{key}/request', data={'id':'4PTG3Z6ehGkBFwjybzWkR8'}); ok(not fake.add_to_queue.called, 'enqueue without CSRF rejected')
    r = g.post(f'/party/{key}/request', data={'id':'spotify:episode:x','csrf_token':t}); ok(not fake.add_to_queue.called, 'invalid track id rejected')
    r = g.post(f'/party/{key}/request', data={'id':'4PTG3Z6ehGkBFwjybzWkR8','csrf_token':t}); ok(fake.add_to_queue.call_count==1 and r.headers['Location'].endswith(key), 'valid enqueue works')
    r = g.post(f'/party/{key}/request', data={'id':'4PTG3Z6ehGkBFwjybzWkR8','csrf_token':t}); ok(fake.add_to_queue.call_count==1, 'cooldown blocks 2nd enqueue')
    ok('Sekunden' in g.get(f'/party/{key}').text, 'cooldown message shown')
    ok(g.get('/party/XXXXXX').headers['Location']=='/', 'unknown party redirects')

# guessing party keys: misses are limited per IP, independent of the key
gk = app.test_client()
codes = [gk.get('/party/%06d' % i).status_code for i in range(32)]
first = codes.index(429) if 429 in codes else None
# earlier tests in this file already used a few unknown keys from the same IP
ok(first is not None and first >= 25 and codes[-1] == 429, f'guessing party keys is rate limited (blocked from try {first})')

# login rate limit
cc = app.test_client(); codes=[]
for i in range(7):
    t = csrf(cc.get('/login').text); codes.append(cc.post('/login', data={'username':'admin','password':'wrong','csrf_token':t}).status_code)
ok(codes[-1]==429, f'login rate limit {codes}')
with app.app_context(): ok(len(db.session.get(User,1).password) < 128, 'password hash fits old column')

print('\nFAILED:', fails or 'none')

sys.exit(1 if 'fails' in globals() and fails else 0)
