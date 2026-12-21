"""Production settings.

Postgres config is env-driven; Celery/Redis defaults already live in
base.py (same REDIS_URL env var applies here). This module exists so the
switch is a settings-module change (DJANGO_SETTINGS_MODULE=cmweb.settings.prod),
not a code change.

Everything here is secure by default and loosened only by an explicit
environment variable, because the failure modes are asymmetric: a cookie
sent in clear text cannot be un-sent, while a deployment that terminates
TLS somewhere else just sets one flag. A misconfiguration that would leave
the single owner's session on the wire refuses to boot rather than serving.
"""
import logging
import os

from django.core.exceptions import ImproperlyConfigured

from .base import *  # noqa: F401,F403

log = logging.getLogger("cmweb.settings")

INSECURE_DEV_KEY_PREFIX = "django-insecure-"


def _flag(name, default=True):
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


DEBUG = False

# Both spellings are accepted: ALLOWED_HOSTS is what the deploy notes used,
# DJANGO_ALLOWED_HOSTS is what every other Django setting here is prefixed
# with. An empty list makes Django reject every request with an opaque 400,
# so say so now instead.
ALLOWED_HOSTS = [h.strip() for h in (
    os.environ.get("ALLOWED_HOSTS")
    or os.environ.get("DJANGO_ALLOWED_HOSTS")
    or "").split(",") if h.strip()]
if not ALLOWED_HOSTS:
    raise ImproperlyConfigured(
        "ALLOWED_HOSTS is empty: set ALLOWED_HOSTS (or DJANGO_ALLOWED_HOSTS) "
        "to the comma-separated hostnames this deployment answers on.")

SECRET_KEY = os.environ["DJANGO_SECRET_KEY"]
if SECRET_KEY.startswith(INSECURE_DEV_KEY_PREFIX):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY is the insecure development key. Generate one: "
        "python -c \"import secrets; print(secrets.token_urlsafe(64))\"")
if len(SECRET_KEY) < 50:
    log.warning("DJANGO_SECRET_KEY is only %d characters; 50+ random "
                "characters is the documented minimum.", len(SECRET_KEY))

# --- Transport security ----------------------------------------------------
# HTTPS is assumed. A deployment that genuinely serves plain HTTP (a private
# tunnel, a localhost-only bind) sets the matching variable to 0 and owns
# that decision explicitly.
SECURE_SSL_REDIRECT = _flag("DJANGO_SECURE_SSL_REDIRECT")
SESSION_COOKIE_SECURE = _flag("DJANGO_SESSION_COOKIE_SECURE")
CSRF_COOKIE_SECURE = _flag("DJANGO_CSRF_COOKIE_SECURE")
SESSION_COOKIE_HTTPONLY = True
# The SPA reads the CSRF token out of the cookie, so that one cannot be
# HttpOnly; SameSite=Lax still keeps it off cross-site requests.
CSRF_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SAMESITE = "Lax"

# One year, the value HSTS preload lists expect. Set DJANGO_HSTS_SECONDS=0
# while a certificate is still being sorted out - a browser that has seen a
# long max-age will refuse plain HTTP for that long, and that is not
# reversible from the server side.
SECURE_HSTS_SECONDS = int(os.environ.get("DJANGO_HSTS_SECONDS") or 31536000)
SECURE_HSTS_INCLUDE_SUBDOMAINS = _flag("DJANGO_HSTS_INCLUDE_SUBDOMAINS")
SECURE_HSTS_PRELOAD = _flag("DJANGO_HSTS_PRELOAD", False)

# Behind nginx/Caddy terminating TLS, Django only learns the scheme from the
# forwarded header - and trusting it when nothing sets it would let a client
# claim its own request was secure. Off unless the deployment says so.
if _flag("DJANGO_BEHIND_TLS_PROXY", False):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# The SPA is served from this deployment's own origin in production; any
# cross-origin browser client has to be named. Never "allow all".
CORS_ALLOWED_ORIGINS = [o.strip() for o in (
    os.environ.get("DJANGO_CORS_ALLOWED_ORIGINS") or "").split(",") if o.strip()]
CORS_ALLOW_ALL_ORIGINS = False
CORS_ALLOW_CREDENTIALS = True
CSRF_TRUSTED_ORIGINS = [o.strip() for o in (
    os.environ.get("DJANGO_CSRF_TRUSTED_ORIGINS")
    or os.environ.get("DJANGO_CORS_ALLOWED_ORIGINS")
    or "").split(",") if o.strip()]

if os.environ.get("DB_ENGINE") == "postgres":
    DATABASES = {
        'default': {
            'ENGINE': 'django.db.backends.postgresql',
            'NAME': os.environ["DB_NAME"],
            'USER': os.environ["DB_USER"],
            'PASSWORD': os.environ["DB_PASSWORD"],
            'HOST': os.environ.get("DB_HOST", "127.0.0.1"),
            'PORT': os.environ.get("DB_PORT", "5432"),
        }
    }
