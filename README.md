# Musikwünsche

Guests at a party scan a QR code (or enter the party key) and wish songs, which end up in the host's Spotify queue.

## Features

- **Multiple parties** per host, each with its own key, name and settings
- **Three modes** per party:
  - *direct*: wishes go straight into the Spotify queue
  - *approval*: the host approves or rejects every wish
  - *voting*: guests vote on the wishlist, the **Auto-DJ** queues the most voted wish shortly before the current song ends
    (voting + approval: votes only help the host decide)
- **Explicit filter**, checked server side
- **Cooldown** per guest, pause wishes with one click
- Guests see what's playing and what's **up next**, songs already in the queue can't be wished again
- **Beamer view** (`/party/<key>/screen`) with QR code, current song, queue and wishlist, updates live
- **Own login per host**, admins create users and reset passwords
- **Spotify connections** in the dashboard: everyone adds their own Spotify app (client id + secret) and
  account, with a step by step guide. One is the default, each party can use another one.
- Host: change password, regenerate a leaked party key

The host needs Spotify Premium (adding to the queue is a Premium feature) and an active Spotify device.

# Setup

1. create `.env` file
```environment
# random secret, e.g. generated with: python -c "import secrets; print(secrets.token_hex(32))"
SECRET_KEY=change-me

# initial user, only used on the very first start (empty database).
# If ADMIN_PASSWORD is empty, a random password is generated and printed once in the server log.
ADMIN_USER=admin
ADMIN_PASSWORD=

DATABASE_PASSWORD=change-me
DATABASE_ROOT_PASSWORD=change-me

# Redirect URI that every Spotify app must have registered. Default: PUBLIC_URL + /authorize,
# otherwise http://127.0.0.1:5000/authorize
# SPOTIPY_REDIRECT_URI=https://musik.example.de/authorize

# optional server-wide Spotify app. Normally every host adds their own app in the dashboard.
# SPOTIPY_CLIENT_ID=
# SPOTIPY_CLIENT_SECRET=

# when running behind HTTPS + a reverse proxy (Caddy, nginx, ...):
# COOKIE_SECURE=true
# TRUSTED_PROXIES=1

# address guests use, for the QR code (default: address of the current request)
# PUBLIC_URL=https://musik.example.de

# AUTO_DJ_ENABLED=true

# live updates: check interval of the pages and Spotify cache, in seconds (defaults 4 and 3)
# LIVE_POLL_SECONDS=4
# STATE_CACHE_SECONDS=3

# country for search results (only tracks playable there), default DE
# SPOTIFY_MARKET=DE
```
2. run compose.yml
```bash
docker compose up -d --build
```
3. The database is initialized automatically on the first start. Without `ADMIN_PASSWORD`, get the generated password with `docker compose logs server`
4. Login as initial user
5. Change the password under 'Konto'
6. Under 'Spotify-Verbindungen', follow the guide: create an app in the Spotify developer dashboard,
   paste client id + secret, log in with Spotify. Other members get their own login via 'Benutzer verwalten'.
7. Open a party via 'Verwalten', open the 'Beamer-Ansicht' on a screen and let the guests scan the QR code

## Upgrading an existing installation

- Back up `db-data/` first.
- MariaDB is upgraded from 10.5 to 11.4, `MARIADB_AUTO_UPGRADE` takes care of the data on start.
- The database user keeps its old password (`spotipy`) in an existing database, so either set
  `DATABASE_PASSWORD=spotipy` or change it in MariaDB first:
  `ALTER USER 'spotipy'@'%' IDENTIFIED BY '<new password>';`
- The `/init` route is gone, initialization happens on startup.
- New database columns and tables are added automatically on startup.
- An existing Spotify login is moved into a connection called 'Spotify' that uses the server app
  (`SPOTIPY_CLIENT_ID`/`SECRET`). Keep those in `.env` until you've added your own app in the dashboard.
- The first user becomes admin.
- The Spotify permission scope was reduced to what the app needs. Remove `SPOTIPY_PERMISSION_SCOPE`
  from your `.env` and reconnect Spotify ('Verbinden') to get a token with the smaller scope.

## Notes

- The app runs as **one gunicorn worker with threads** on purpose: rate limits and the Auto-DJ live in memory.
  Don't scale it to multiple workers or containers.
- Spotify data is cached for 5 seconds, so a full party doesn't run into Spotify's rate limits.

## Local development

```bash
pip install -r requirements.txt
DATABASE_URL=sqlite:///dev.db SECRET_KEY=dev flask --app app run --debug
```
