"""Local dashboard mode: the dev server reached from a phone over an SSH tunnel.

Used only by `./dashboard` (DJANGO_SETTINGS_MODULE=cmweb.settings.dashboard).
Both servers bind 127.0.0.1 and the tunnel is the only way in, so the browser
talks plain HTTP to http://localhost:5173 (UI) and http://localhost:8000 (API)
and the tunnel itself is the encryption. That makes HTTPS-only cookies and an
SSL redirect actively wrong here - the browser would drop the session cookie
and every login would silently fail - so this module turns them off by name.

This is a development mode built on dev.py. prod.py is untouched and keeps
its secure-by-default transport settings; nothing here is imported by it.
"""
import os

from .dev import *  # noqa: F401,F403

DEBUG = True

# The Host header a tunnelled browser sends is localhost:<port>.
ALLOWED_HOSTS = ['localhost', '127.0.0.1']

# The page is served from localhost:5173 (./dashboard passes the port) and calls the API on localhost:8000:
# a cross-origin, credentialed request that has to be named.
DASHBOARD_UI_PORT = os.environ.get('DASHBOARD_UI_PORT') or '5173'
DASHBOARD_UI_ORIGINS = [
    f'http://localhost:{DASHBOARD_UI_PORT}',
    f'http://127.0.0.1:{DASHBOARD_UI_PORT}',
]
CORS_ALLOWED_ORIGINS = DASHBOARD_UI_ORIGINS
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = DASHBOARD_UI_ORIGINS

# --- Plain HTTP through the tunnel -----------------------------------------
SECURE_SSL_REDIRECT = False
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_HSTS_SECONDS = 0
SECURE_PROXY_SSL_HEADER = None
# Same-site (localhost:5173 -> localhost:8000 differ only by port), so Lax
# still sends the cookie; the SPA reads the CSRF token, so it is not HttpOnly.
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
SESSION_COOKIE_HTTPONLY = True
