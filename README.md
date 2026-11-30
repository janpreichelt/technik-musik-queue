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

SPOTIPY_CLIENT_ID=client-id
SPOTIPY_CLIENT_SECRET=client-secret
SPOTIPY_REDIRECT_URI=http://127.0.0.1:5000/authorize

# when running behind HTTPS + a reverse proxy (Caddy, nginx, ...):
# COOKIE_SECURE=true
# TRUSTED_PROXIES=1
```
2. run compose.yml
```bash
docker compose up -d --build
```
3. The database is initialized automatically on the first start. Without `ADMIN_PASSWORD`, get the generated password with `docker compose logs server`
4. Login as initial user
5. Click on the username
6. Click on 'Verbinden' and follow the instructions to link spotify
7. Click on the created party

## Upgrading an existing installation

- Back up `db-data/` first.
- MariaDB is upgraded from 10.5 to 11.4, `MARIADB_AUTO_UPGRADE` takes care of the data on start.
- The database user keeps its old password (`spotipy`) in an existing database, so either set
  `DATABASE_PASSWORD=spotipy` or change it in MariaDB first:
  `ALTER USER 'spotipy'@'%' IDENTIFIED BY '<new password>';`
- The `/init` route is gone, initialization happens on startup.
- The Spotify permission scope was reduced to what the app needs. Remove `SPOTIPY_PERMISSION_SCOPE`
  from your `.env` and reconnect Spotify ('Verbinden') to get a token with the smaller scope.

## Local development

```bash
pip install -r requirements.txt
DATABASE_URL=sqlite:///dev.db SECRET_KEY=dev flask --app app run --debug
```
