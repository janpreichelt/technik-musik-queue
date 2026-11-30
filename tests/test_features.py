"""Run with:  python tests/test_features.py   (Spotify is mocked, uses a temporary SQLite database)"""
import os, re, sys, tempfile, logging
from unittest import mock
DB_PATH = os.path.join(tempfile.mkdtemp(), 'test.db')
os.environ.update(DATABASE_URL='sqlite:///' + DB_PATH + '', SECRET_KEY='x'*64, AUTO_DJ_ENABLED='false', DATA_RETENTION_DAYS='0', MAINTENANCE_ENABLED='false',
                  COVER_CACHE_DIR=os.path.join(os.path.dirname(DB_PATH), 'covers'), ADMIN_PASSWORD='adminpass123', RATELIMIT_LOGIN='100 per minute')
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import app, db
import auto_dj, spotify_service
from models import Party, SongRequest, Vote, User
fails = []
def ok(cond, msg):
    print(('PASS ' if cond else 'FAIL ') + msg)
    if not cond: fails.append(msg)
def csrf(html): return re.search(r'name="csrf_token"[^>]*value="([^"]+)"', html).group(1)
def tok(t): return t

def track(i, explicit=False, name=None):
    return {'type':'track','id':f'{i:0>22}','name':name or f'Song {i}','explicit':explicit,'duration_ms':200000,
            'artists':[{'name':'Artist'}],'album':{'images':[{'url':'https://i.scdn.co/image/' + 'ab67616d0000b273' + 'c' * 24}]}}
TRACKS = {t['id']: t for t in [track(1), track(2, explicit=True, name='Dirty'), track(3), track(4), track(5)]}
fake = mock.MagicMock()
fake.queue.return_value = {'currently_playing': track(5), 'queue': [track(4)]}
fake.search.return_value = {'tracks': {'items': list(TRACKS.values())}}
fake.track.side_effect = lambda tid, market=None: TRACKS[tid]
fake.currently_playing.return_value = {'is_playing': True, 'progress_ms': 190000, 'item': track(5)}

patches = [mock.patch('spotify_service.get_party_spotify', return_value=fake),
           mock.patch('routes.get_party_spotify', return_value=fake),
           mock.patch('host_routes.get_spotify', return_value=fake),
           mock.patch('auto_dj.get_party_spotify', return_value=fake)]
for p in patches: p.start()
def fresh(): spotify_service._state_cache._data.clear()

host = app.test_client()
t = csrf(host.get('/login').text)
r = host.post('/login', data={'username':'admin','password':'adminpass123','csrf_token':t})
ok(r.headers['Location'] == '/user', 'login redirects to dashboard')
html = host.get('/user').text
ok('Meine Party' in html and 'Party anlegen' in html, 'dashboard lists default party')

# create party
t = csrf(html)
r = host.post('/party/new', data={'new-name':'Abifeier','new-csrf_token':t, 'csrf_token': t})
with app.app_context():
    party = Party.query.filter_by(name='Abifeier').first(); key = party.party_key
ok(party is not None and r.headers['Location'] == f'/manage/{key}', 'create party')
m = host.get(f'/manage/{key}')
ok(m.status_code == 200 and 'data:image/svg+xml' in m.text and key in m.text, 'manage page with QR')

def settings(**kw):
    fresh()
    data = {'party-name':'Abifeier','party-enqueue_cooldown':'0','party-csrf_token':csrf(host.get(f'/manage/{key}').text)}
    for k, v in kw.items():
        if v: data[f'party-{k}'] = 'y'
    data.setdefault('party-active', 'y') if kw.get('active', True) else data.pop('party-active', None)
    return host.post(f'/manage/{key}/settings', data=data)

# other user cannot manage
with app.app_context():
    u = User('other'); u.set_password('otherpass12'); db.session.add(u); db.session.commit()
o = app.test_client(); t = csrf(o.get('/login').text)
o.post('/login', data={'username':'other','password':'otherpass12','csrf_token':t})
ok(o.get(f'/manage/{key}').status_code == 404, 'foreign party manage -> 404')
ok(o.post(f'/manage/{key}/delete', data={'csrf_token': csrf(o.get('/user').text)}).status_code == 404, 'foreign party delete -> 404')

# --- direct mode with explicit filter
settings(active=True, block_explicit=True)
g = app.test_client()
p = g.get(f'/party/{key}?search=x')
ok('Song 1' in p.text and 'Dirty' not in p.text, 'explicit filtered from search')
ok(fake.search.call_args.kwargs.get('market') == 'DE', 'search uses fixed market (no extra scope needed)')
ok('Song 4' in p.text and 'Als Nächstes' in p.text, 'queue shown to guests')
t = csrf(p.text)
g.post(f'/party/{key}/request', data={'id': track(2)['id'], 'csrf_token': t})
ok(not fake.add_to_queue.called and 'nicht erlaubt' in g.get(f'/party/{key}').text, 'explicit blocked server-side')
g.post(f'/party/{key}/request', data={'id': track(4)['id'], 'csrf_token': t})
ok(not fake.add_to_queue.called and 'schon in der Warteschlange' in g.get(f'/party/{key}').text, 'duplicate in queue blocked')
g.post(f'/party/{key}/request', data={'id': track(5)['id'], 'csrf_token': t})
ok(not fake.add_to_queue.called and 'läuft gerade schon' in g.get(f'/party/{key}').text, 'currently playing blocked')
g.post(f'/party/{key}/request', data={'id': track(1)['id'], 'csrf_token': t})
ok(fake.add_to_queue.call_count == 1 and 'zur Warteschlange hinzugefügt' in g.get(f'/party/{key}').text, 'direct enqueue')
# Spotify's queue endpoint often doesn't return queued songs: our own wish must show up anyway
fresh()
up = g.get(f'/party/{key}').text
nxt = up[up.index('Als Nächstes'):]
ok('Song 1' in nxt and 'Wunsch' in nxt and nxt.index('Song 1') < nxt.index('Song 4'), 'queued wish shown first in upcoming, with badge')
g.post(f'/party/{key}/request', data={'id': track(1)['id'], 'csrf_token': t})
ok(fake.add_to_queue.call_count == 1, 'wish already queued (only known to us) blocked as duplicate')
# wish starts playing -> marked played, disappears from upcoming
fake.queue.return_value = {'currently_playing': track(1), 'queue': [track(4)]}
fresh(); up = g.get(f'/party/{key}').text
with app.app_context(): ok(SongRequest.query.filter_by(track_id=track(1)['id']).first().status == 'played', 'wish marked played once it plays')
ok('Wunsch' not in up[up.index('Als Nächstes'):], 'played wish gone from upcoming')

# other version of the same song (different id, same title + artist) counts as played
from datetime import timedelta
from models import utcnow
with app.app_context():
    p_ = Party.query.filter_by(party_key=key).first()
    w = SongRequest(p_, dict(track(3), artist='Artist'), 'g'); w.mark('queued'); db.session.add(w); db.session.commit(); wid_other = w.id
other_version = dict(track(3), id='9'*22)
fake.queue.return_value = {'currently_playing': other_version, 'queue': []}
fresh(); g.get(f'/party/{key}')
with app.app_context(): ok(db.session.get(SongRequest, wid_other).status == 'played', 'played detected by title + artist (other track id)')

# missed while nobody was watching: drops out of the list by time
with app.app_context():
    p_ = Party.query.filter_by(party_key=key).first()
    old_wish = SongRequest(p_, track(2), 'g'); old_wish.mark('queued'); old_wish.handled_at = utcnow() - timedelta(minutes=20)
    new_wish = SongRequest(p_, track(1), 'g'); new_wish.mark('queued')
    db.session.add_all([old_wish, new_wish]); db.session.commit()
    ids = [w.id for w in p_.upcoming_requests()]
    ok(old_wish.id not in ids and new_wish.id in ids, 'wish older than its possible play time is no longer upcoming')
    new_id = new_wish.id
# host removes a stuck wish by hand
ok(o.post(f'/manage/{key}/wish/{new_id}/remove', data={'csrf_token': csrf(o.get('/user').text)}).status_code == 404, 'foreign remove -> 404')
host.post(f'/manage/{key}/wish/{new_id}/remove', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
with app.app_context(): ok(db.session.get(SongRequest, new_id).status == 'played', 'host removes queued wish from list')
with app.app_context(): handled_before = db.session.get(SongRequest, new_id).handled_at
mh = host.get(f'/manage/{key}').text
ok('data-undo-toast' in mh and 'entfernt.' in mh, 'removing a queued wish offers undo')
ok(o.post('/undo', data={'csrf_token': csrf(o.get('/user').text)}, follow_redirects=True).status_code == 200, 'other user cannot use the undo')
with app.app_context(): ok(db.session.get(SongRequest, new_id).status == 'played', 'other user undo changed nothing')
host.post('/undo', data={'csrf_token': csrf(mh)})
with app.app_context():
    w_ = db.session.get(SongRequest, new_id)
    ok(w_.status == 'queued', 'undo puts the wish back into "Als Nächstes"')
host.post(f'/manage/{key}/wish/{new_id}/remove', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
ok(host.post(f'/manage/{key}/wish/{new_id}/approve', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)}).status_code == 404, 'approve only for pending wishes')
fake.queue.return_value = {'currently_playing': track(5), 'queue': [track(4)]}
fresh()

# --- live refresh
fresh(); v1 = g.get(f'/party/{key}/live').get_json()['v']
fresh(); ok(g.get(f'/party/{key}/live').get_json()['v'] == v1, 'live version stable without changes')
fake.queue.return_value = {'currently_playing': track(3), 'queue': [track(4)]}
fresh(); v2 = g.get(f'/party/{key}/live').get_json()['v']
ok(v2 != v1, 'live version changes when the song changes')
fake.queue.return_value = {'currently_playing': track(5), 'queue': [track(4)]}
fresh()
with g.session_transaction() as sess: sess['_flashes'] = [('info', 'Testflash')]
part = g.get(f'/party/{key}?partial=1').text
ok('Testflash' not in part and 'data-live' in part, 'partial fetch does not consume flash messages')
ok('Testflash' in g.get(f'/party/{key}').text, 'flash still shown on the next real page load')

# --- paused
settings(active=False)
p = g.get(f'/party/{key}?search=x')
ok('pausiert' in p.text and 'Suchergebnisse' not in p.text, 'paused party hides search')
g.post(f'/party/{key}/request', data={'id': track(3)['id'], 'csrf_token': t})
ok(fake.add_to_queue.call_count == 1, 'paused party rejects request')

# --- one click toggle + empty cooldown field
settings(active=True)
host.post(f'/manage/{key}/toggle', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
with app.app_context(): ok(Party.query.filter_by(party_key=key).first().active is False, 'toggle pauses wishes')
ok('Wünsche öffnen' in host.get(f'/manage/{key}').text, 'toggle button shows "Wünsche öffnen"')
host.post(f'/manage/{key}/toggle', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
with app.app_context(): ok(Party.query.filter_by(party_key=key).first().active is True, 'toggle opens wishes again')
ok(o.post(f'/manage/{key}/toggle', data={'csrf_token': csrf(o.get('/user').text)}).status_code == 404, 'foreign toggle -> 404')
fresh()
r = host.post(f'/manage/{key}/settings', data={'party-name': 'Abifeier', 'party-enqueue_cooldown': '',
              'party-csrf_token': csrf(host.get(f'/manage/{key}').text)})
with app.app_context():
    pp = Party.query.filter_by(party_key=key).first()
    ok(pp.active is False and pp.config.enqueue_cooldown == 0, 'empty cooldown saves (as 0), pause via checkbox works')
settings(active=True)

# --- approval mode
fake.add_to_queue.reset_mock()
settings(require_approval=True)
g.post(f'/party/{key}/request', data={'id': track(3)['id'], 'csrf_token': t})
with app.app_context(): wish = SongRequest.query.filter_by(track_id=track(3)['id'], status='pending').first(); wid = wish.id
ok(wish is not None and wish.status == 'pending' and not fake.add_to_queue.called, 'approval: wish stored, not queued')
ok('wartet auf Freigabe' in g.get(f'/party/{key}').text, 'approval flash')
ok('Offene Wünsche (1)' in host.get(f'/manage/{key}').text, 'host sees wish')
host.post(f'/manage/{key}/wish/{wid}/approve', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
with app.app_context(): ok(db.session.get(SongRequest, wid).status == 'queued' and fake.add_to_queue.call_count == 1, 'approve queues track')
g.post(f'/party/{key}/request', data={'id': track(1)['id'], 'csrf_token': t})
with app.app_context(): wid2 = SongRequest.query.filter_by(track_id=track(1)['id'], status='pending').first().id
host.post(f'/manage/{key}/wish/{wid2}/reject', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
with app.app_context(): ok(db.session.get(SongRequest, wid2).status == 'rejected', 'reject wish')
host.post('/undo', data={'csrf_token': csrf(host.get('/user').text)})
with app.app_context(): ok(db.session.get(SongRequest, wid2).status == 'pending', 'undo reject brings the wish back')
host.post(f'/manage/{key}/wish/{wid2}/reject', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
ok(o.post(f'/manage/{key}/wish/{wid2}/approve', data={'csrf_token': csrf(o.get('/user').text)}).status_code == 404, 'foreign approve -> 404')

# --- voting + auto dj
# the approved wishes play first, so they can be wished again below
fake.queue.return_value = {'currently_playing': track(3), 'queue': [track(4)]}
fresh(); g.get(f'/party/{key}')
fake.queue.return_value = {'currently_playing': track(5), 'queue': [track(4)]}
fake.add_to_queue.reset_mock()
settings(allow_voting=True)
g.post(f'/party/{key}/request', data={'id': track(1)['id'], 'csrf_token': t})
g.post(f'/party/{key}/request', data={'id': track(3)['id'], 'csrf_token': t})
with app.app_context():
    w1 = SongRequest.query.filter_by(track_id=track(1)['id'], status='pending').first().id
    w3 = SongRequest.query.filter_by(track_id=track(3)['id'], status='pending').first().id
g2 = app.test_client(); t2 = csrf(g2.get(f'/party/{key}').text)
g2.post(f'/party/{key}/request', data={'id': track(3)['id'], 'csrf_token': t2})  # duplicate wish = vote
with app.app_context(): ok(Vote.query.filter_by(request_id=w3).count() == 2, 'duplicate wish counts as vote')
g2.post(f'/party/{key}/vote/{w3}', data={'csrf_token': t2})
with app.app_context(): ok(Vote.query.filter_by(request_id=w3).count() == 1, 'second vote click removes vote')
g2.post(f'/party/{key}/vote/{w3}', data={'csrf_token': t2})
gp = g2.get(f'/party/{key}').text
ok('vote voted' in gp, 'voted state shown')
s = g2.get(f'/party/{key}/state.json').get_json()
ok(s['wishes'][0]['name'] == 'Song 3' and s['wishes'][0]['votes'] == 2 and 'guest_id' not in str(s), 'state.json sorted by votes, no guest ids')
with app.app_context():
    auto_dj._last_handled_track.clear(); auto_dj.tick()
    ok(db.session.get(SongRequest, w3).status == 'queued' and fake.add_to_queue.call_args[0][0].endswith(track(3)['id']), 'auto-DJ queues top voted near end')
    auto_dj.tick()
    ok(fake.add_to_queue.call_count == 1, 'auto-DJ only once per song')
    fake.currently_playing.return_value = {'is_playing': True, 'progress_ms': 1000, 'item': track(4)}
    auto_dj.tick()
    ok(fake.add_to_queue.call_count == 1, 'auto-DJ waits until end of song')

# --- screen
sc = g.get(f'/party/{key}/screen')
ok(sc.status_code == 200 and 'screen.js' in sc.text and 'data:image/svg+xml' in sc.text, 'screen renders with QR')
ok(g.get('/party/ZZZZZZ/state.json').status_code == 404, 'unknown state.json -> 404')

# --- key regenerate + delete
host.post(f'/manage/{key}/key', data={'csrf_token': csrf(host.get(f'/manage/{key}').text)})
with app.app_context(): newkey = Party.query.filter_by(name='Abifeier').first().party_key
ok(newkey != key and g.get(f'/party/{key}').status_code == 302, 'regenerate key, old key dead')
manage_html = host.get(f'/manage/{newkey}').text
ok('wirklich löschen' not in manage_html, 'party delete has no confirm dialog any more')
r = host.post(f'/manage/{newkey}/delete', data={'csrf_token': csrf(manage_html)})
dash = host.get('/user').text
ok(r.headers['Location'] == '/user' and 'data-undo-toast' in dash and '„Abifeier“ gelöscht.' in dash and 'role="status"' in dash,
   'deleting a party shows an undo toast')
ok('data-undo-toast' not in host.get('/user').text, 'undo toast shows only once')
ok(g.get(f'/party/{newkey}').status_code == 302 and host.get(f'/manage/{newkey}').status_code == 404
   and f'/manage/{newkey}"' not in dash, 'deleted party is gone for guests, host and dashboard')
r = host.post('/undo', data={'csrf_token': csrf(dash)})
ok(r.headers['Location'] == '/user' and host.get(f'/manage/{newkey}').status_code == 200, 'undo brings the party back')
ok('nicht mehr rückgängig' in host.post('/undo', data={'csrf_token': csrf(dash)}, follow_redirects=True).text, 'undo works only once')
host.post(f'/manage/{newkey}/delete', data={'csrf_token': csrf(host.get(f'/manage/{newkey}').text)})
import maintenance
from datetime import timedelta
from models import utcnow
with app.app_context():
    ok(maintenance.purge_deleted_parties() == 0 and Party.query.filter_by(name='Abifeier').first() is not None, 'purge waits for the undo window')
    ok(maintenance.purge_deleted_parties(now=utcnow() + timedelta(minutes=11)) == 1, 'purge after the undo window')
    ok(Party.query.filter_by(name='Abifeier').first() is None and SongRequest.query.count() == 0 and Vote.query.count() == 0, 'delete party cascades wishes and votes')

# --- password change
h = host.get('/user').text; t = csrf(h)
r = host.post('/user/password', data={'pw-current_password':'wrong','pw-new_password':'newpassword1','pw-confirm_password':'newpassword1','pw-csrf_token':t})
ok('Aktuelles Passwort ist falsch' in host.get('/user').text, 'password change needs current password')
host.post('/user/password', data={'pw-current_password':'adminpass123','pw-new_password':'newpassword1','pw-confirm_password':'newpassword1','pw-csrf_token':t})
with app.app_context(): ok(User.query.filter_by(username='admin').first().check_password('newpassword1'), 'password changed')

# XSS in party name
with app.app_context():
    p = Party.query.first(); p.name = '<img src=x onerror=alert(1)>'; db.session.commit(); k = p.party_key
ok('<img src=x' not in g.get(f'/party/{k}').text, 'party name escaped')

# ---------------------------------------------------------------------------
# spotify connections
# ---------------------------------------------------------------------------
from models import SpotifyConnection
import host_routes
def connect_new(client, name, valid=True):
    t = csrf(client.get('/user').text)
    with mock.patch('host_routes.check_app_credentials', return_value=valid):
        return client.post('/spotify/new', data={'sp-name': name, 'sp-client_id': 'c'*32, 'sp-client_secret': 'd'*32, 'sp-csrf_token': t})
r = connect_new(host, 'Falsch', valid=False)
with app.app_context(): ok(SpotifyConnection.query.filter_by(name='Falsch').first() is None, 'invalid app credentials rejected')
t = csrf(host.get('/user').text)
r = host.post('/spotify/new', data={'sp-name': 'Ohne', 'sp-csrf_token': t})
with app.app_context(): ok(SpotifyConnection.query.filter_by(name='Ohne').first() is None, 'no credentials and no server app rejected')
t = csrf(host.get('/user').text)
r = host.post('/spotify/new', data={'sp-name': 'Kaputt', 'sp-client_id': 'xyz', 'sp-client_secret': 'd'*32, 'sp-csrf_token': t})
with app.app_context(): ok(SpotifyConnection.query.filter_by(name='Kaputt').first() is None, 'malformed client id rejected')
connect_new(host, 'Jans Spotify'); connect_new(host, 'AG Spotify')
with app.app_context():
    admin = User.query.filter_by(username='admin').first()
    jan = SpotifyConnection.query.filter_by(name='Jans Spotify').first(); ag = SpotifyConnection.query.filter_by(name='AG Spotify').first()
    jan_id, ag_id = jan.id, ag.id
    ok(jan.is_default and not ag.is_default and admin.default_connection.id == jan_id, 'first connection becomes default')
    ok(jan.client_secret == 'd'*32 and 'd'*32 not in host.get('/user').text, 'client secret is never shown again')
host.post(f'/spotify/{ag_id}/default', data={'csrf_token': csrf(host.get('/user').text)})
with app.app_context(): ok(db.session.get(SpotifyConnection, ag_id).is_default and not db.session.get(SpotifyConnection, jan_id).is_default, 'switch default connection')

# per party connection
with app.app_context(): pk = Party.query.filter_by(owner_id=admin.id).first().party_key
mp = host.get(f'/manage/{pk}').text
ok('Standard (AG Spotify)' in mp and 'Jans Spotify' in mp, 'party settings offer own connections')
def save_party(conn_id, client=host, key=None):
    key = key or pk
    t = csrf(client.get(f'/manage/{key}').text) if client is host else csrf(client.get('/user').text)
    return client.post(f'/manage/{key}/settings', data={'party-enqueue_cooldown': '0', 'party-active': 'y',
                       'party-spotify_connection': str(conn_id), 'party-csrf_token': t})
save_party(jan_id)
with app.app_context():
    party = Party.query.filter_by(party_key=pk).first()
    ok(party.spotify_connection_id == jan_id and party.active_connection.name == 'Jans Spotify', 'party uses selected connection')
# someone else's connection id must be refused
with app.app_context():
    other_user = User.query.filter_by(username='other').first()
    foreign = SpotifyConnection(other_user, 'Fremd', 'e'*32, 'f'*32); db.session.add(foreign); db.session.commit(); foreign_id = foreign.id
save_party(foreign_id)
with app.app_context(): ok(Party.query.filter_by(party_key=pk).first().spotify_connection_id == jan_id, 'foreign connection id refused')
ok(o.get(f'/spotify/{jan_id}/connect').status_code == 404, 'foreign connect -> 404')
ok(o.post(f'/spotify/{jan_id}/delete', data={'csrf_token': csrf(o.get('/user').text)}).status_code == 404, 'foreign connection delete -> 404')
# delete used connection -> party falls back to default
host.post(f'/spotify/{jan_id}/delete', data={'csrf_token': csrf(host.get('/user').text)})
with app.app_context():
    party = Party.query.filter_by(party_key=pk).first()
    ok(party.spotify_connection_id is None and party.active_connection.name == 'AG Spotify', 'deleted connection falls back to default')
host.post(f'/spotify/{ag_id}/delete', data={'csrf_token': csrf(host.get('/user').text)})
with app.app_context(): ok(User.query.filter_by(username='admin').first().default_connection is None, 'last connection deleted, no default')

# guide
up = host.get('/user').text
ok('developer.spotify.com/dashboard' in up and 'http://127.0.0.1:5000/authorize' in up, 'guide with dashboard link and redirect URI')

# ---------------------------------------------------------------------------
# admin user management
# ---------------------------------------------------------------------------
ok(o.get('/admin/users').status_code == 404, 'non-admin cannot see user admin')
ok(o.post('/admin/users/new', data={'user-username': 'x', 'user-csrf_token': csrf(o.get('/user').text)}).status_code == 404, 'non-admin cannot create users')
a = host.get('/admin/users')
ok(a.status_code == 200 and a.headers.get('Cache-Control') == 'no-store', 'admin page, not cached')
r = host.post('/admin/users/new', data={'user-username': 'lena', 'user-csrf_token': csrf(a.text)})
pw = re.search(r'name="?[^"]*"? ?value="([A-Za-z0-9_-]{16})" readonly', r.text) or re.search(r'value="([A-Za-z0-9_-]{16})" readonly', r.text)
ok(r.status_code == 200 and pw is not None, 'new user, password shown once')
lena = app.test_client(); t = csrf(lena.get('/login').text)
ok(lena.post('/login', data={'username': 'lena', 'password': pw.group(1), 'csrf_token': t}).headers['Location'] == '/user', 'new user can log in')
r = host.post('/admin/users/new', data={'user-username': 'lena', 'user-csrf_token': csrf(host.get('/admin/users').text)})
ok(r.status_code == 400 and 'gibt es schon' in r.text, 'duplicate username refused')
with app.app_context(): lena_id = User.query.filter_by(username='lena').first().id; admin_id = User.query.filter_by(username='admin').first().id
r = host.post(f'/admin/users/{lena_id}/reset', data={'csrf_token': csrf(host.get('/admin/users').text)})
pw2 = re.search(r'value="([A-Za-z0-9_-]{16})" readonly', r.text).group(1)
with app.app_context(): ok(db.session.get(User, lena_id).check_password(pw2) and not db.session.get(User, lena_id).check_password(pw.group(1)), 'password reset')
host.post(f'/admin/users/{admin_id}/delete', data={'csrf_token': csrf(host.get('/admin/users').text)})
with app.app_context(): ok(db.session.get(User, admin_id) is not None, 'admin cannot delete themselves')
# lena gets a party + connection, then is deleted
t = csrf(lena.get('/user').text); lena.post('/party/new', data={'new-name': 'Lenas Party', 'new-csrf_token': t})
connect_new(lena, 'Lenas Spotify')
host.post(f'/admin/users/{lena_id}/delete', data={'csrf_token': csrf(host.get('/admin/users').text)})
with app.app_context():
    ok(db.session.get(User, lena_id) is None and Party.query.filter_by(name='Lenas Party').first() is None
       and SpotifyConnection.query.filter_by(name='Lenas Spotify').first() is None, 'delete user cascades parties and connections')
ok(host.get('/favicon.ico').status_code == 200, 'favicon.ico served')


# ---------------------------------------------------------------------------
# themes
# ---------------------------------------------------------------------------
with app.app_context():
    tp = Party.query.filter(Party.owner.has(username='admin')).first(); tkey = tp.party_key
ok('themes/dark.css' not in g.get(f'/party/{tkey}').text, 'default theme: no dark stylesheet')
mt = host.get(f'/manage/{tkey}').text
ok('Dark Dashboard' in mt, 'theme select in party settings')
host.post(f'/manage/{tkey}/settings', data={'party-enqueue_cooldown': '0', 'party-active': 'y', 'party-theme': 'dark',
          'party-spotify_connection': '0', 'party-csrf_token': csrf(mt)})
with app.app_context(): ok(Party.query.filter_by(party_key=tkey).first().theme == 'dark', 'party theme saved')
gp = g.get(f'/party/{tkey}').text
ok('themes/dark.css' in gp and 'theme-dark' in gp, 'guest page uses the party theme')
ok('themes/dark.css' in g.get(f'/party/{tkey}/screen').text, 'beamer uses the party theme')
ok('themes/dark.css' in host.get(f'/manage/{tkey}').text, 'manage page uses the party theme')
ok('themes/dark.css' not in host.get('/user').text, 'dashboard uses the user theme, not the party theme')
host.post(f'/manage/{tkey}/settings', data={'party-enqueue_cooldown': '0', 'party-active': 'y', 'party-theme': 'evil"><script>',
          'party-spotify_connection': '0', 'party-csrf_token': csrf(host.get(f'/manage/{tkey}').text)})
with app.app_context(): ok(Party.query.filter_by(party_key=tkey).first().theme == 'dark', 'unknown theme rejected')
host.post('/user/theme', data={'th-theme': 'dark', 'th-csrf_token': csrf(host.get('/user').text)})
ok('themes/dark.css' in host.get('/user').text, 'user theme for own pages')
ok(g.get('/static/themes/dark.css').status_code == 200 and g.get('/static/fonts/Geist-Variable.woff2').status_code == 200,
   'theme stylesheet and self-hosted font served')
with app.app_context():
    db.session.execute(db.text("UPDATE party SET theme='gone' WHERE party_key=:k"), {'k': tkey}); db.session.commit()
ok('themes/gone.css' not in g.get(f'/party/{tkey}').text, 'unknown theme in the database falls back to default')
host.post(f'/manage/{tkey}/settings', data={'party-enqueue_cooldown': '0', 'party-active': 'y', 'party-theme': 'synthwave',
          'party-spotify_connection': '0', 'party-csrf_token': csrf(host.get(f'/manage/{tkey}').text)})
gp = g.get(f'/party/{tkey}').text
ok('themes/synthwave.css' in gp and 'theme-synthwave' in gp and '#14002e' in gp, 'synthwave theme served')
ok(g.get('/static/fonts/Monoton-Regular.woff2').status_code == 200, 'synthwave font served')

# --- optimistic votes: explicit state + JSON ---
fresh()
with app.app_context():
    p = Party.query.filter_by(party_key=tkey).first()
    p.config.allow_voting = True; p.config.require_approval = False; p.active = True
    vw = SongRequest(p, track(2), 'someoneelse'); db.session.add(vw); db.session.commit(); vwid = vw.id
vtok = csrf(g.get(f'/party/{tkey}').text)
J = {'Accept': 'application/json'}
r = g.post(f'/party/{tkey}/vote/{vwid}', data={'csrf_token': vtok, 'want': 'on'}, headers=J)
ok(r.status_code == 200 and r.get_json() == {'voted': True, 'votes': 1}, 'JSON vote on')
r = g.post(f'/party/{tkey}/vote/{vwid}', data={'csrf_token': vtok, 'want': 'on'}, headers=J)
ok(r.get_json() == {'voted': True, 'votes': 1}, 'retried vote with want=on does not flip it')
r = g.post(f'/party/{tkey}/vote/{vwid}', data={'csrf_token': vtok, 'want': 'off'}, headers=J)
ok(r.get_json() == {'voted': False, 'votes': 0}, 'JSON vote off')
r = g.post(f'/party/{tkey}/vote/{vwid}', data={'csrf_token': vtok})
ok(r.status_code == 302, 'plain form vote still redirects (no JS)')
with app.app_context(): ok(Vote.query.filter_by(request_id=vwid).count() == 1, 'plain form vote toggles')
r = g.post(f'/party/{tkey}/vote/999999', data={'csrf_token': vtok, 'want': 'on'}, headers=J)
ok(r.status_code == 409 and 'nicht mehr' in r.get_json()['error'], 'JSON vote on a gone wish gives an error to roll back')
ok('data-optimistic-vote' in g.get(f'/party/{tkey}').text, 'vote forms are marked for the optimistic script')

# --- idempotency keys ---
import uuid as _uuid
ik = str(_uuid.uuid4())
dtok = csrf(host.get('/user').text)
with app.app_context(): before = Party.query.count()
r1 = host.post('/party/new', data={'new-name': 'Retry-Party', 'new-csrf_token': dtok, 'csrf_token': dtok, 'idempotency_key': ik})
r2 = host.post('/party/new', data={'new-name': 'Retry-Party', 'new-csrf_token': dtok, 'csrf_token': dtok, 'idempotency_key': ik})
with app.app_context(): after = Party.query.count()
ok(after == before + 1 and r1.headers['Location'] == r2.headers['Location'], 'retried "Party anlegen" with the same key creates one party')
r3 = host.post('/party/new', data={'new-name': 'Retry-Party', 'new-csrf_token': dtok, 'csrf_token': dtok, 'idempotency_key': str(_uuid.uuid4())})
with app.app_context(): ok(Party.query.count() == before + 2, 'a new key creates a new party')
ok(o.post('/party/new', data={'new-name': 'X', 'new-csrf_token': csrf(o.get('/user').text), 'csrf_token': csrf(o.get('/user').text), 'idempotency_key': ik}).headers['Location'] != r1.headers['Location'],
   'keys are per user')
pv = g.get(f'/party/{tkey}?search=song').text
ok(pv.count('name="idempotency_key"') >= 1, 'wish forms carry an idempotency key')
g2 = app.test_client(); g2.get(f'/party/{tkey}'); wtok = csrf(g2.get(f'/party/{tkey}').text)
wk = str(_uuid.uuid4())
fresh()
with app.app_context(): n_before = SongRequest.query.count(); v_before = Vote.query.count()
w1 = g2.post(f'/party/{tkey}/request', data={'id': track(4)['id'], 'csrf_token': wtok, 'idempotency_key': wk})
w2 = g2.post(f'/party/{tkey}/request', data={'id': track(4)['id'], 'csrf_token': wtok, 'idempotency_key': wk})
with app.app_context(): n_after = SongRequest.query.count(); v_after = Vote.query.count()
ok(w1.status_code == 302 and w1.headers['Location'] == w2.headers['Location'] and n_after - n_before <= 1 and v_after - v_before <= 1,
   'retried wish with the same key neither creates a second wish nor an extra vote')

# --- privacy: cover proxy ---
COVER_ID = 'ab67616d0000b273' + 'c' * 24
JPEG = b'\xff\xd8\xff\xe0' + b'0' * 100
gp = g.get(f'/party/{tkey}')
ok(f'/cover/{COVER_ID}' in gp.text and 'i.scdn.co' not in gp.text, 'covers on the guest page go through our server')
ok("img-src 'self' data:" in gp.headers['Content-Security-Policy'] and 'scdn' not in gp.headers['Content-Security-Policy'],
   'CSP no longer allows Spotify image hosts')
fresh()
state = g.get(f'/party/{tkey}/state.json').get_json()
ok(state['current']['coverart'] == f'/cover/{COVER_ID}' and all(t['coverart'] in (None, f'/cover/{COVER_ID}') for t in state['queue']),
   'beamer JSON uses proxied covers')
upstream = mock.MagicMock(status_code=200); upstream.iter_content.return_value = [JPEG]
upstream.__enter__ = lambda self: self; upstream.__exit__ = lambda *a: None
with mock.patch('covers.requests.get', return_value=upstream) as get:
    r1 = g.get(f'/cover/{COVER_ID}'); r2 = g.get(f'/cover/{COVER_ID}')
ok(r1.status_code == 200 and r1.mimetype == 'image/jpeg' and r1.data == JPEG and 'immutable' in r1.headers['Cache-Control'],
   'cover proxied with long cache headers')
ok(get.call_count == 1 and get.call_args[0][0] == f'https://i.scdn.co/image/{COVER_ID}' and r2.data == JPEG,
   'cover fetched once from the fixed Spotify host, then from the disk cache')
ok(g.get('/cover/..%2F..%2Fetc%2Fpasswd').status_code == 404 and g.get('/cover/' + 'g' * 40).status_code == 404,
   'cover ids are validated')
html_page = mock.MagicMock(status_code=200); html_page.iter_content.return_value = [b'<html>no image</html>']
html_page.__enter__ = lambda self: self; html_page.__exit__ = lambda *a: None
with mock.patch('covers.requests.get', return_value=html_page):
    ok(g.get('/cover/' + 'd' * 40).status_code == 404, 'non-image responses are not passed on')
import covers
with app.test_request_context():
    ok(covers.cover_url('https://evil.example/image/' + 'a' * 40) is None and covers.cover_url(None) is None,
       'only Spotify cover URLs are mapped')

# --- privacy: legal pages ---
pp = g.get('/datenschutz')
ok(pp.status_code == 200 and 'PRIVACY_CONTACT' in pp.text and 'Gast-Kennung' in pp.text, 'privacy page without contact shows hint')
ok('href="/datenschutz"' in g.get('/').text and 'Impressum' not in g.get('/').text, 'footer links the privacy page')
app.config.update(PRIVACY_CONTACT='Technik-AG\nMusterschule', IMPRINT_URL='https://schule.example/impressum')
pp = g.get('/datenschutz').text
ok('Technik-AG<br>Musterschule' in pp and 'https://schule.example/impressum' in g.get('/').text, 'contact and imprint link shown')
app.config.update(IMPRINT_URL='javascript:alert(1)', PRIVACY_URL='https://schule.example/datenschutz')
home = g.get('/').text
ok('javascript:' not in home and 'https://schule.example/datenschutz' in home, 'only http(s) legal links, external privacy URL used')
ok(g.get('/datenschutz').headers.get('Location') == 'https://schule.example/datenschutz', 'privacy page redirects to external policy')
app.config.update(PRIVACY_CONTACT='', IMPRINT_URL='', PRIVACY_URL='')

# --- privacy: retention ---
import maintenance
from datetime import timedelta
from models import utcnow
with app.app_context():
    p = Party.query.filter_by(party_key=tkey).first()
    old = SongRequest(p, track(1), 'oldguest'); new = SongRequest(p, track(3), 'newguest')
    db.session.add_all([old, new]); db.session.flush()
    old.created_at = utcnow() - timedelta(days=31)
    db.session.add(Vote(request_id=old.id, guest_id='oldguest')); db.session.add(Vote(request_id=new.id, guest_id='newguest'))
    db.session.commit(); old_id, new_id = old.id, new.id
    ok(maintenance.delete_old_wishes() == 0 and db.session.get(SongRequest, old_id) is not None, 'retention 0 keeps everything')
    app.config['DATA_RETENTION_DAYS'] = 30
    n = maintenance.delete_old_wishes()
    ok(n >= 1 and db.session.get(SongRequest, old_id) is None and Vote.query.filter_by(guest_id='oldguest').count() == 0,
       'old wishes and their votes are deleted')
    ok(db.session.get(SongRequest, new_id) is not None and Vote.query.filter_by(guest_id='newguest').count() == 1,
       'recent wishes stay')
    app.config['DATA_RETENTION_DAYS'] = 0

print('\nFAILED:', fails if fails else 'none')

sys.exit(1 if 'fails' in globals() and fails else 0)

