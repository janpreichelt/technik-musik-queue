"""Cover images served through our own server.

Guests' browsers never talk to Spotify's image CDN directly, so Spotify does not see their IP
addresses (same idea as self-hosting fonts instead of loading them from Google). Only Spotify album
covers are fetched (fixed host, 40 hex digit ids), cached on disk and served with long cache headers.
"""
import hashlib
import os
import re
import tempfile
import threading

import requests
from flask import abort, Response, url_for

from app import app, limiter

COVER_HOST = 'https://i.scdn.co/image/'
_COVER_URL = re.compile(r'^https://i\.scdn\.co/image/([0-9a-f]{40})$')
_COVER_ID = re.compile(r'^[0-9a-f]{40}$')
MAX_COVER_BYTES = 3 * 1024 * 1024
FETCH_TIMEOUT = 5
_cleanup_lock = threading.Lock()


def cover_url(url):
    """Map a Spotify cover URL to our proxy URL. Anything else gives None (no image shown)."""
    if not url:
        return None
    match = _COVER_URL.match(url)
    return url_for('cover', image_id=match.group(1)) if match else None


def with_cover(track):
    """Copy of a track or wish dict with its cover pointing at the proxy (for JSON responses)."""
    if not isinstance(track, dict):
        return track
    return {**track, 'coverart': cover_url(track.get('coverart'))}


@app.template_filter('cover')
def cover_filter(url):
    return cover_url(url) or ''


def _cache_dir():
    path = app.config['COVER_CACHE_DIR'] or os.path.join(tempfile.gettempdir(), 'musikwuensche-covers')
    os.makedirs(path, mode=0o700, exist_ok=True)
    return path


def _sniff(data):
    if data.startswith(b'\xff\xd8\xff'):
        return 'image/jpeg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return 'image/png'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return 'image/webp'
    return None


def _fetch(image_id):
    try:
        with requests.get(COVER_HOST + image_id, timeout=FETCH_TIMEOUT, stream=True,
                          allow_redirects=False) as response:
            if response.status_code != 200:
                return None
            data = b''
            for chunk in response.iter_content(64 * 1024):
                data += chunk
                if len(data) > MAX_COVER_BYTES:
                    return None
    except requests.RequestException:
        return None
    return data if _sniff(data) else None


def _trim_cache(directory):
    """Keep the cache below COVER_CACHE_MB by removing the least recently used files."""
    limit = app.config['COVER_CACHE_MB'] * 1024 * 1024
    if not _cleanup_lock.acquire(blocking=False):
        return
    try:
        entries = []
        for name in os.listdir(directory):
            path = os.path.join(directory, name)
            try:
                stat = os.stat(path)
            except OSError:
                continue
            entries.append((stat.st_atime, stat.st_size, path))
        total = sum(size for _, size, _ in entries)
        for _, size, path in sorted(entries):
            if total <= limit:
                break
            try:
                os.remove(path)
                total -= size
            except OSError:
                pass
    finally:
        _cleanup_lock.release()


@app.route('/cover/<image_id>')
@limiter.exempt
def cover(image_id):
    if not _COVER_ID.match(image_id):
        abort(404)
    directory = _cache_dir()
    path = os.path.join(directory, hashlib.sha1(image_id.encode()).hexdigest())
    try:
        with open(path, 'rb') as cached:
            data = cached.read()
        os.utime(path)  # mark as recently used for the cache trimming
    except OSError:
        data = _fetch(image_id)
        if data is None:
            abort(404)
        temp = path + '.tmp' + str(threading.get_ident())
        try:
            with open(temp, 'wb') as out:
                out.write(data)
            os.replace(temp, path)
        except OSError:
            app.logger.warning('Could not write the cover cache in %s', directory)
        _trim_cache(directory)

    mimetype = _sniff(data)
    if mimetype is None:
        abort(404)
    response = Response(data, mimetype=mimetype)
    # Spotify image ids are content hashes, the picture behind an id never changes
    response.headers['Cache-Control'] = 'public, max-age=2592000, immutable'
    return response
