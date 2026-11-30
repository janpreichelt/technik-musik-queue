# Architecture

How Musikwünsche works inside. For setup and operation see the [README](../README.md).

## Overview

```mermaid
flowchart LR
    guest["Guest phones<br/>(party page)"] -->|HTTPS| proxy
    beamer["Beamer<br/>(screen view)"] -->|HTTPS| proxy
    host["Host<br/>(dashboard, manage)"] -->|HTTPS| proxy
    proxy["Reverse proxy<br/>(optional, e.g. Caddy)"] --> app
    subgraph server["Docker Compose"]
        app["Flask app<br/>gunicorn, 1 worker, 8 threads<br/>+ Auto-DJ thread"] --> db[("MariaDB")]
    end
    app -->|Web API| spotify["Spotify"]
    spotify --> device["Spotify device<br/>(plays the music)"]
```

One process on purpose: rate limit counters, the Spotify cache and the Auto-DJ live in memory. Running more
workers or containers would split them.

## Data model

```mermaid
erDiagram
    USER ||--o{ SPOTIFY_CONNECTION : owns
    USER ||--o{ PARTY : owns
    SPOTIFY_CONNECTION |o--o{ PARTY : "plays (optional, else owner's default)"
    PARTY ||--|| PARTY_CONFIG : has
    PARTY ||--o{ SONG_REQUEST : has
    SONG_REQUEST ||--o{ VOTE : has
```

| Table | What it holds |
|---|---|
| `user` | login (PBKDF2 hash), admin flag |
| `spotify_connection` | name, optional own app (client id/secret), Spotify account name, OAuth tokens, default flag |
| `party` | key, name, active flag, owner, optional connection |
| `party_config` | cooldown, explicit filter, approval, voting |
| `song_request` | a wish: track info, duration, status, anonymous guest id, timestamps |
| `vote` | one row per guest and wish (unique) |
| `oauth_token` | legacy, migrated into `spotify_connection` on startup |

`song_request.status` goes through:

```mermaid
stateDiagram-v2
    [*] --> pending: guest wishes (approval/voting party)
    [*] --> queued: guest wishes (direct party)
    pending --> queued: host approves / Auto-DJ
    pending --> rejected: host rejects / wishlist switched off
    queued --> played: seen as current track, or a later wish played, or time is up, or host removes it
```

Schema changes are applied on startup: `db.create_all()` creates new tables, `_ADDED_COLUMNS` in `models.py`
adds new columns to existing tables with `ALTER TABLE`. Small enough that Alembic would be overkill.

## Spotify

Each `SpotifyConnection` is a pair of a Spotify developer app (client id + secret) and the account that logged
in with it. Spotify's development mode allows only the app owner and up to five listed users per app, so in
practice every host has their own app.

**OAuth** (Authorization Code flow, `host_routes.py`):

1. `/spotify/<id>/connect` stores a random `state` together with the connection id in the session and
   redirects to Spotify.
2. Spotify redirects to `/authorize?code=…&state=…`. The state must match (protects against login CSRF),
   the code is exchanged for tokens, the account name is read via `/me`.
3. Tokens live in the connection row. `cache.DbCacheHandler` lets spotipy read and refresh them in place.

**Scope** is the minimum: `user-read-currently-playing user-read-playback-state user-modify-playback-state`.
Search uses a fixed market (`SPOTIFY_MARKET`) instead of `from_token`, which would need `user-read-private`.

**Which connection plays:** `party.spotify_connection` if set, otherwise the owner's default connection.

## Queue tracking

Spotify's `GET /me/player/queue` is unreliable: depending on shuffle it returns 2 or 20 entries, and it doesn't
say which entries were queued by a user and which come from the playlist or autoplay. So the app keeps its own
list:

- every wish that goes into the Spotify queue is stored as `queued` (with the id that was actually queued
  and its duration)
- "Als Nächstes" shows our queued wishes first (badge "Wunsch"), then what Spotify reports, without duplicates
- when the current track matches a queued wish (by id, or by title + artist because Spotify sometimes plays
  another version with a different id), it and every wish queued before it become `played`
- if nobody had a page open while it played, a wish is dropped once all wishes up to it could have played
  completely, plus 10 minutes for the song that was running (`Party.upcoming_requests`)
- the host can remove an entry by hand

## Live updates

```mermaid
sequenceDiagram
    participant P as Page (main.js)
    participant A as App
    participant S as Spotify
    loop every LIVE_POLL_SECONDS (paused in background tabs)
        P->>A: GET /party/KEY/live
        A->>A: state from cache (STATE_CACHE_SECONDS)
        A-->>S: only if cache expired: GET /me/player/queue
        A->>P: {"v": fingerprint}
        alt fingerprint changed
            P->>A: GET page ?partial=1
            P->>P: swap [data-live] parts (now playing, wishlist, up next)
        end
    end
```

- The fingerprint is a hash over current track, upcoming ids, pending wishes with votes and the party flags.
- Only the `[data-live]` parts are replaced. Search results and form fields stay, so typing isn't interrupted.
- `?partial=1` requests don't consume flash messages.
- Spotify gets at most one request per party per cache period, no matter how many phones are watching.
- The beamer view polls `/party/KEY/state.json` and builds its lists with `textContent` (no `innerHTML`).

## Auto-DJ

A daemon thread (`auto_dj.py`) checks every `AUTO_DJ_INTERVAL` seconds all active parties with voting on and
approval off. If a party has pending wishes and the current song ends in less than `AUTO_DJ_LEAD_TIME`
seconds, the most voted wish (oldest first on a tie) is queued. One wish per song.

## Security measures

| Area | Measure |
|---|---|
| Login | PBKDF2 hashes, rate limit, same timing for unknown users, safe `next` redirects |
| Forms | CSRF token on every POST (Flask-WTF), `SameSite=Lax` cookies, `HttpOnly`, `Secure` via config |
| OAuth | `state` bound to session and connection, single use |
| Party keys | 6 characters from `secrets`, misses limited per IP (`RATELIMIT_UNKNOWN_PARTY`) |
| Guests | cooldown per browser, rate limits per IP and party, track ids and explicit flag checked with Spotify |
| Authorization | every host route checks ownership (404 otherwise), admin routes check the admin flag |
| Browser | strict CSP (`script-src 'self'`, `style-src 'self'`), `X-Frame-Options: DENY`, `Referrer-Policy: same-origin` (party keys don't leak to the Spotify CDN), `no-store` on host pages |
| Container | non-root user, `.dockerignore` keeps `.env` and data out of the image |

Rate limits are per IP and party because guests at a school share one public IP; the per guest cooldown
is bound to the session cookie for the same reason.
