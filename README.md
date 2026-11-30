# Musikwünsche

Song requests for parties, running on the host's Spotify. Guests scan a QR code (or type a six character
party key), search for a song and wish it. Depending on the party settings the song goes straight into
the Spotify queue, waits for the host's approval, or lands on a wishlist where guests vote and an Auto-DJ
queues the winner.

<p>
  <img src="docs/images/guest.png" alt="Guest page on a phone" height="420">
  <img src="docs/images/beamer.png" alt="Beamer view with QR code" height="420">
</p>

## Contents

- [Features](#features)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Setting up Spotify](#setting-up-spotify)
- [Using it at a party](#using-it-at-a-party)
- [Configuration](#configuration)
- [Running behind a reverse proxy](#running-behind-a-reverse-proxy)
- [Upgrading](#upgrading)
- [Backups](#backups)
- [Development](#development)
- [Security](#security)
- [Privacy](#privacy)
- [Troubleshooting](#troubleshooting)
- [Credits and license](#credits-and-license)

More detail: [docs/architecture.md](docs/architecture.md) (how it works inside).

## Features

**For guests**

- Join with QR code or party key, no account, no app
- Search Spotify, see what's playing and what's up next, updates live every few seconds
- Wish songs, vote on the wishlist (one vote per song, tap again to take it back)
- Songs that are already playing or queued can't be wished again

**For hosts**

- Own login per person, admins create users and reset passwords
- **Spotify connections**: everyone adds their own Spotify app and account, with a step by step guide
  in the dashboard. One connection is the default, each party can use another one
- **Multiple parties**, each with its own key, name and settings:
  - *direct*: wishes go straight into the Spotify queue
  - *approval*: the host approves or rejects every wish
  - *voting*: guests vote, the **Auto-DJ** queues the most voted wish shortly before the current song ends
    (voting + approval: votes only help the host decide)
  - explicit filter, cooldown per guest, pause wishes with one click
- **Beamer view** with QR code, current song, queue and wishlist, updates live
- Regenerate a party key if it leaked, remove stuck entries from the list
- **Three designs**: Spotify green, *Dark Dashboard* or *Synthwave*, per party (guest page, beamer, party management) and per user

![Party management](docs/images/manage.png)

## Requirements

- Docker with Compose (or Python 3.11+ and a MariaDB for running without Docker)
- **Spotify Premium** for every account that plays at a party. Adding to the queue is a Premium feature,
  and Spotify requires Premium for the owner of a developer app.
- A Spotify developer app per host (free, takes two minutes, see below)

Spotify limits apps in development mode: up to **5 Spotify accounts per app**, and the API quota is shared by
all apps of one developer account. That's why every host uses their own app: one app, one account.

## Quick start

```bash
git clone https://github.com/janpreichelt/technik-musik-queue.git
cd technik-musik-queue
```

Create a `.env` file next to `compose.yml`:

```env
# random secret, e.g.: python3 -c "import secrets; print(secrets.token_hex(32))"
SECRET_KEY=change-me

DATABASE_PASSWORD=change-me
DATABASE_ROOT_PASSWORD=change-me

# first admin, only used when the database is empty.
# Leave ADMIN_PASSWORD empty to get a random one in the log.
ADMIN_USER=admin
ADMIN_PASSWORD=
```

Start it:

```bash
docker compose up -d --build
docker compose logs server | grep "Created initial user"   # password, if it was generated
```

Open <http://127.0.0.1:5000>, log in via "Veranstalter? Hier anmelden" at the bottom, change the password
under *Konto*, then set up Spotify.

> **macOS:** port 5000 is taken by the AirPlay receiver, which answers with an empty `403 Forbidden`.
> Turn it off in System Settings → General → AirDrop & Handoff → AirPlay Receiver.

## Setting up Spotify

Every host does this once, in the dashboard under **Spotify-Verbindungen**. The app shows the same steps:

![Dashboard with Spotify connections](docs/images/dashboard.png)

1. Open the [Spotify Developer Dashboard](https://developer.spotify.com/dashboard) and log in with the
   Spotify account that will play at the party.
2. **Create app**. Name and description don't matter.
3. Add the **Redirect URI** shown in the dashboard, exactly as shown. By default that's
   `http://127.0.0.1:5000/authorize`, behind a domain it's `https://your-domain/authorize`.
4. Tick **Web API** and save.
5. Copy **Client ID** and **Client Secret** from the app's settings into the form and save. The app checks
   them with Spotify right away, then sends you to the Spotify login.

Additional connections (e.g. a shared AG account) work the same way. Set one as default; in a party's
settings you can pick another one.

The redirect URI must be the same in every Spotify app and in the server config. Spotify doesn't accept
`localhost`; use `127.0.0.1` locally and open the app via `127.0.0.1` too, otherwise the login cookie
doesn't match.

## Using it at a party

1. Start Spotify on the device that plays (laptop, phone, speaker) and play something. Spotify needs an
   active device to accept queue requests.
2. Open the party via *Verwalten*, pick the mode in the settings.
3. Open the **Beamer-Ansicht** on the projector or a TV. Guests scan the QR code.
4. During the party: approve or reject wishes, pause wishes with one click, watch what's coming.

What guests see depends on the mode:

| Mode | Guest wishes a song | Then |
| --- | --- | --- |
| direct | goes into the Spotify queue | shown under "Als Nächstes" with a "Wunsch" badge |
| approval | waits on the wishlist | host approves (→ queue) or rejects |
| voting | lands on the wishlist, counts as the first vote | Auto-DJ queues the top song ~30 s before the current one ends |
| voting + approval | lands on the wishlist | guests vote, host decides |

Spotify's queue endpoint is unreliable (sometimes it returns only two entries and it can't tell queued songs
from the rest of the playlist). The app therefore remembers what it queued and shows those songs first.
A wish leaves the list when it starts playing; if nobody had a page open at that moment, it leaves once it
must have played. The host can also remove an entry by hand (✕).

## Configuration

Everything is set through environment variables (`.env` for Docker Compose).

| Variable | Default | Purpose |
| --- | --- | --- |
| `SECRET_KEY` | *(required)* | Signs sessions and CSRF tokens. Without it, everyone is logged out on restart. |
| `ADMIN_USER` | `admin` | First user, created when the database is empty |
| `ADMIN_PASSWORD` | *(random)* | Password of the first user; a random one is printed to the log once |
| `DATABASE_PASSWORD` | *(required in compose)* | Password of the MariaDB user `spotipy` |
| `DATABASE_ROOT_PASSWORD` | *(required in compose)* | MariaDB root password |
| `DATABASE_URL` | – | Full SQLAlchemy URL, overrides the `DATABASE_*` values (e.g. `sqlite:///dev.db`) |
| `DATABASE_USER` / `DATABASE_SERVER` / `DATABASE_PORT` / `DATABASE_PATH` | `spotipy` / `127.0.0.1` / `3307` / `spotipy` | MariaDB connection without compose |
| `PUBLIC_URL` | – | Address guests use, e.g. `https://musik.example.de`. Used for the QR code and the default redirect URI |
| `SPOTIPY_REDIRECT_URI` | `PUBLIC_URL/authorize` or `http://127.0.0.1:5000/authorize` | Must be registered in every Spotify app |
| `SPOTIPY_CLIENT_ID` / `SPOTIPY_CLIENT_SECRET` | – | Optional server-wide Spotify app, for connections without their own app |
| `SPOTIPY_PERMISSION_SCOPE` | `user-read-currently-playing user-read-playback-state user-modify-playback-state` | Spotify permissions, the minimum the app needs |
| `SPOTIFY_MARKET` | `DE` | Country for search, only tracks playable there are offered |
| `COOKIE_SECURE` | `false` | `true` behind HTTPS |
| `TRUSTED_PROXIES` | `0` | Number of reverse proxies in front (e.g. `1` for Caddy). Only set it if there is one. |
| `LIVE_POLL_SECONDS` | `4` | How often pages check for changes (min. 2) |
| `STATE_CACHE_SECONDS` | `3` | How long Spotify data is cached (min. 1). Spotify gets at most one request per party per period. |
| `AUTO_DJ_ENABLED` | `true` | Background thread for voting parties |
| `AUTO_DJ_INTERVAL` | `10` | Seconds between Auto-DJ checks |
| `AUTO_DJ_LEAD_TIME` | `30` | Queue the top wish this many seconds before the current song ends |
| `RATELIMIT_LOGIN` | `10 per minute;50 per hour` | Login attempts per IP |
| `RATELIMIT_PARTY_VIEW` | `600 per minute` | Page loads per IP and party |
| `RATELIMIT_PARTY_ENQUEUE` | `60 per minute` | Wishes per IP and party (the per guest cooldown is set per party) |
| `RATELIMIT_PARTY_LIVE` | `3000 per minute` | Live update checks per IP and party (~200 phones) |
| `RATELIMIT_UNKNOWN_PARTY` | `30 per minute` | Requests for party keys that don't exist, per IP |
| `RATELIMIT_STORAGE_URI` | `memory://` | Storage for rate limit counters |
| `PRIVACY_CONTACT` | *(empty)* | Who runs this instance, shown on `/datenschutz`. Use `\n` for line breaks, e.g. `Technik-AG Musterschule\nMusterstraße 1\ntechnik@schule.example` |
| `PRIVACY_URL` | *(empty)* | Link to an existing privacy policy (e.g. the school's). Replaces the built-in page. |
| `IMPRINT_URL` | *(empty)* | Link to an imprint, shown next to "Datenschutz" |
| `DATA_RETENTION_DAYS` | `30` | Wishes and votes are deleted after this many days, `0` keeps them |
| `COVER_CACHE_DIR` | *(temp dir)* | Where cover images fetched from Spotify are cached |
| `COVER_CACHE_MB` | `200` | Size limit of the cover cache |

Guests at a school usually share one public IP, which is why the per IP limits are generous and the
cooldown is tracked per browser.

## Running behind a reverse proxy

Example with Caddy on the same host:

```caddy
musik.example.de {
    reverse_proxy 127.0.0.1:5000
}
```

`.env`:

```env
PUBLIC_URL=https://musik.example.de
COOKIE_SECURE=true
TRUSTED_PROXIES=1
```

Then bind the app to localhost only (`"127.0.0.1:5000:5000"` in `compose.yml`), add
`https://musik.example.de/authorize` as redirect URI in every Spotify app, and restart.

The app sets its own security headers (CSP, frame and referrer policy, HSTS over HTTPS), the proxy doesn't
need to.

## Upgrading

```bash
git pull
docker compose up -d --build
```

New columns and tables are added automatically on startup. When upgrading from the original version
(single admin, `/init` route):

- Back up `db-data/` first.
- MariaDB goes from 10.5 to 11.4, `MARIADB_AUTO_UPGRADE` migrates the data on start.
- The database user keeps its old password in an existing database: set `DATABASE_PASSWORD=spotipy` or change
  it first with `ALTER USER 'spotipy'@'%' IDENTIFIED BY '<new password>';`
- The old Spotify login becomes a connection called "Spotify" using the server-wide app
  (`SPOTIPY_CLIENT_ID`/`SECRET`); keep those in `.env` until you've added your own app. The first user becomes admin.
- `/init` is gone.

## Backups

The database is all there is to back up (users, parties, Spotify connections, wishes):

```bash
docker compose exec mariadb sh -c 'mariadb-dump -uroot -p"$MARIADB_ROOT_PASSWORD" spotipy' > backup.sql
# restore
docker compose exec -T mariadb sh -c 'mariadb -uroot -p"$MARIADB_ROOT_PASSWORD" spotipy' < backup.sql
```

The dump contains Spotify tokens and client secrets, so store it like a password.

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
grep -v mariadb requirements.txt | pip install -r /dev/stdin   # mariadb driver not needed with SQLite
pip install python-dotenv                                       # optional: flask then reads .env
DATABASE_URL=sqlite:///dev.db SECRET_KEY=dev ADMIN_PASSWORD=devpasswort1 flask --app app run --debug
```

Tests (Spotify is mocked, temporary SQLite database):

```bash
python tests/test_features.py
python tests/test_security.py
```

Before merging bigger changes, also run the real stack with `docker compose up --build`: SQLite accepts some
queries MariaDB rejects.

Project layout:

| File | Content |
| --- | --- |
| `app.py` | Flask app, extensions, security headers, startup |
| `config.py` | all settings |
| `models.py` | database models, migrations, first user |
| `routes.py` | guest pages, login, live updates, beamer, privacy page |
| `host_routes.py` | dashboard, Spotify connections, party management, undo |
| `admin_routes.py` | user management |
| `spotify_service.py` | Spotify access, cache, queue logic |
| `auto_dj.py` | background thread for voting parties |
| `maintenance.py` | background cleanup: old wishes, deleted parties |
| `covers.py` | cover image proxy and cache |
| `idempotency.py` | idempotency keys for forms that create something |
| `templates/`, `static/` | pages, CSS, small JS (no build step) |

## Security

- Passwords hashed (PBKDF2), login rate limited, no username enumeration
- CSRF protection on every form, OAuth `state` check, no open redirects
- Strict Content-Security-Policy, no inline scripts or styles
- Party keys from a CSPRNG, guessing keys is rate limited per IP
- Explicit filter and track ids checked server side, nothing from the browser is trusted
- Container runs as non-root, `.env` and database never end up in the image
- Minimal Spotify scope

Spotify tokens and client secrets are stored unencrypted in the database. Encrypting them only helps if the
key lives somewhere else than the database, which isn't the case for a single host setup. Protect the
database and its backups instead.

Found a security problem? Please don't open a public issue with details; contact the maintainer directly.

## Privacy

Built so that a German school can run it without a cookie banner:

- No tracking, analytics or ads. Fonts are self-hosted.
- Cover images go through the server (`/cover/<id>`, cached on disk), so guests' browsers never
  contact Spotify. The CSP only allows images from the app itself.
- One session cookie that is strictly necessary (guest id for cooldown and votes, CSRF, host login).
- Guests are a random id, no names or e-mail addresses.
- Wishes and votes are deleted after `DATA_RETENTION_DAYS`.
- The access log has no IP addresses, referrers or user agents, and Docker logs are rotated
  (10 MB × 3). Rate limit counters keep the IP in memory for at most an hour.
- `/datenschutz` explains all of this in German. Set `PRIVACY_CONTACT` (and `IMPRINT_URL`), or point
  `PRIVACY_URL` at an existing policy. A reverse proxy in front may keep its own logs; mention them there.

This is a technical summary, not legal advice. If the app runs under a school's name, show the privacy
page to the school's data protection officer.

## Troubleshooting

| Symptom | Cause | Fix |
| --- | --- | --- |
| `403 Forbidden` on `127.0.0.1:5000`, empty page (macOS) | AirPlay receiver uses port 5000, the app isn't running | turn off AirPlay receiver, start the app; `lsof -nP -iTCP:5000 -sTCP:LISTEN` shows who listens |
| Spotify login shows `client_id: Invalid` | wrong or empty client id | copy it again from the app settings; check that *Web API* is ticked |
| Spotify login shows `INVALID_CLIENT: Invalid redirect URI` | redirect URI in the Spotify app differs | add exactly the URI from the dashboard guide |
| "Spotify Verbindung fehlgeschlagen" right after login | opened via `localhost` but redirect goes to `127.0.0.1` (different cookie) | always use the same address as in the redirect URI |
| "Song konnte nicht hinzugefügt werden" | no active Spotify device | play something on the device and try again |
| Search fails, log shows `403 Insufficient client scope` | a scope is missing for the request | don't override `SPOTIPY_PERMISSION_SCOPE`; reconnect after changing it |
| Search fails, log shows `429` | Spotify quota of the developer account exhausted | wait a bit; the app already caches Spotify data per party |
| Connecting with a second account fails | Spotify development mode: only the app owner and up to 5 listed users | use the app of that account, or add the account under *User Management* in the Spotify app |
| Wish stays under "Als Nächstes" | it was skipped in Spotify or nobody watched while it played | remove it with ✕ on the manage page; it also expires by itself |

Logs: `docker compose logs -f server` (with `flask run`: the terminal).

## Credits and license

**Musikwünsche was founded by Nick Strodthoff ([@Drohnix](https://github.com/Drohnix)).** He had the idea and
built the first version for the Technik-AG: party keys, Spotify login for the host, search and queue for
guests, running in Docker with MariaDB. Everything here grew out of that foundation. Thanks, Nick!
The original lives at [gitlab.com/Drohnix/technik-musik-queue](https://gitlab.com/Drohnix/technik-musik-queue).

Developed further by Jan Reichelt ([@janpreichelt](https://github.com/janpreichelt)).

Not affiliated with Spotify. Spotify is a trademark of Spotify AB.

**License:** none. The code is published for reference, all rights remain with its authors. You're welcome to
read it and to open issues or pull requests; for anything else, please ask first.
