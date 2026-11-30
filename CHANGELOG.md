# Changelog

## Unreleased

- Selectable design: "Spotify-Grün", "Dark Dashboard" (near black, hairline borders, Geist fonts,
  raised cards and controls, small colour accents) or "Synthwave" (purple night, neon pink and cyan,
  square edges, grid floor), per party in the party settings and per user under "Konto"
- Geist, Geist Mono, Rajdhani and Monoton self-hosted (SIL Open Font License, see `static/fonts/LICENSE-*.txt`)
- Dashboard: more room between the design picker and the password form

### Privacy
- Cover images are fetched and cached by the server (`/cover/<id>`), guests' browsers no longer
  contact Spotify's image CDN; CSP `img-src` is now `'self' data:`
- New page `/datenschutz` (German), links to it and an optional imprint at the end of every page;
  settings `PRIVACY_CONTACT`, `PRIVACY_URL`, `IMPRINT_URL`
- Wishes and votes are deleted after `DATA_RETENTION_DAYS` (default 30)
- Access log without IP address, referrer and user agent; Docker logs rotated; rate limit breaches
  are no longer logged with the IP

### Fixed
- The first Spotify connection of a user is now marked as default right away

## v1.0.0 (2026-11-30)

First release of the fork. Built on the original version by Nick Strodthoff, who founded the project.
Compared to his version:

### New
- Own login per host; admins create users, reset passwords, grant admin rights
- Spotify connections: every host adds their own Spotify app (client id + secret, checked with Spotify)
  and account, with a step by step guide in the dashboard; one default, selectable per party
- Multiple parties per host with name, key, pause button and settings
- Modes: direct, approval, voting with Auto-DJ, voting + approval
- Explicit filter (checked server side), cooldown per guest
- Guests see what's playing and what's up next; songs already playing or queued can't be wished again
- Beamer view with QR code, covers, queue and wishlist
- Live updates on guest, host and beamer pages (every 4 s, paused in background tabs)
- Own tracking of queued wishes, because Spotify's queue endpoint doesn't show them reliably
- Mobile first design, favicon, Enter submits / Shift+Enter new line

### Security
- Dependencies updated (17 known vulnerabilities in Werkzeug, Flask, spotipy)
- `/init` route removed (was public and showed the admin password), database set up on startup
- Spotify tokens removed from the Git history
- CSRF protection, OAuth `state`, no open redirects, strict CSP and security headers
- Rate limits for login, party pages and guessing party keys
- gunicorn instead of the Flask dev server, non-root container, `.env` and data no longer copied into the image
- Minimal Spotify scope, secrets only from the environment

### Operations
- MariaDB 11.4 with healthcheck and automatic upgrade of existing data
- Automatic schema migration, old Spotify login migrated into a connection
- All settings via environment variables, see README

### Upgrading from the original version
See [README → Upgrading](README.md#upgrading).
